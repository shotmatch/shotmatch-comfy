"""Test setup: a strict stand-in for the few ComfyUI names used, and a local mock server.

No test contacts shotmatch.io. The mock checks each request against tests/openapi_subset.json,
an extract of https://shotmatch.io/docs/openapi.json.
"""

import asyncio
import io as bytesio
import json
import sys
import types
from fractions import Fraction
from pathlib import Path

import pytest
from aiohttp import web
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SPEC = json.loads((ROOT / "tests" / "openapi_subset.json").read_text(encoding="utf-8"))
KEY = "test_key_for_the_mock_server"


class Interrupted(Exception):
    pass


STATE = types.SimpleNamespace(cancel=False, progress=[], shown=[], folder=None, result=())


def _install_comfy_stub():
    class Base:
        def __init__(self, id=None, **options):
            self.id, self.options = id, options

    def kind(name, input_names, output_names=("display_name", "tooltip")):
        def make(allowed):
            class Port(Base):
                def __init__(self, id=None, **options):
                    unknown = set(options) - set(allowed)
                    assert not unknown, f"{name}: unknown option {unknown}"
                    super().__init__(id, **options)
                    self.kind = name
            return Port
        return type(name, (), {"Input": make(input_names), "Output": make(output_names)})

    common = ("display_name", "optional", "tooltip", "lazy")
    number = (*common, "default", "min", "max", "step")

    def schema(**fields):
        known = {"node_id", "display_name", "category", "description", "inputs", "outputs", "hidden",
                 "is_output_node", "is_experimental"}
        assert not set(fields) - known, fields
        return types.SimpleNamespace(**fields)

    class ComfyNode:
        hidden = types.SimpleNamespace(unique_id="7")

    io = types.SimpleNamespace(
        Custom=lambda name: kind(name, common),
        Hidden=types.SimpleNamespace(unique_id="UNIQUE_ID"),
        Video=kind("VIDEO", common),
        Image=kind("IMAGE", common),
        Combo=kind("COMBO", (*common, "options", "default")),
        Float=kind("FLOAT", number),
        Int=kind("INT", number),
        String=kind("STRING", (*common, "default", "multiline")),
        ComfyNode=ComfyNode,
        Schema=schema,
        NodeOutput=lambda *args: types.SimpleNamespace(result=args),
    )

    class ComfyExtension:
        async def on_load(self):
            pass

    class ComfyAPI:
        class execution:
            @staticmethod
            async def set_progress(value, max_value, node_id=None, preview_image=None):
                STATE.progress.append((value, max_value))

    class VideoFromFile:
        def __init__(self, path):
            self.path = path

        def get_duration(self):
            return self._read(1)

        def get_dimensions(self):
            return 100, int(self._read(2))

        def get_frame_rate(self):
            return Fraction(self._read(3))

        def _read(self, index):
            return float(Path(self.path).read_bytes().split(b"|")[index])

    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_output_directory = lambda: str(STATE.folder / "output")
    folder_paths.get_temp_directory = lambda: str(STATE.folder / "temp")

    def get_save_image_path(prefix, output):
        folder = (Path(output) / prefix).parent
        if not folder.resolve().is_relative_to(Path(output).resolve()):
            raise Exception("outside the output folder")
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder), Path(prefix).name, 1, "", prefix

    folder_paths.get_save_image_path = get_save_image_path
    server = types.ModuleType("server")
    server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(
        send_progress_text=lambda text, node_id: STATE.shown.append(text)
    ))
    sys.modules.update({"folder_paths": folder_paths, "server": server})

    latest = types.ModuleType("comfy_api.latest")
    latest.InputImpl = types.SimpleNamespace(VideoFromFile=VideoFromFile)
    latest.Types = types.SimpleNamespace(VideoContainer=types.SimpleNamespace(MP4="mp4"))
    latest.ComfyExtension, latest.ComfyAPI, latest.io = ComfyExtension, ComfyAPI, io
    package = types.ModuleType("comfy_api")
    package.latest = latest

    management = types.ModuleType("comfy.model_management")

    def throw():
        if STATE.cancel:
            STATE.cancel = False
            raise Interrupted()

    management.throw_exception_if_processing_interrupted = throw
    comfy = types.ModuleType("comfy")
    comfy.model_management = management
    sys.modules.update({
        "comfy_api": package, "comfy_api.latest": latest, "comfy": comfy, "comfy.model_management": management,
    })


_install_comfy_stub()

from shotmatch_nodes import catalog, client  # noqa: E402


def check(value, schema, where="body"):
    """Small JSON schema check: enough for the parts of the API used here."""
    if "$ref" in schema:
        schema = SPEC["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    if "anyOf" in schema:
        problems = []
        for option in schema["anyOf"]:
            try:
                return check(value, option, where)
            except AssertionError as error:
                problems.append(str(error))
        raise AssertionError(f"{where}: {problems}")
    expected = {
        "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
        "integer": int, "number": (int, float),
    }[schema["type"]] if "type" in schema else object
    assert isinstance(value, expected), f"{where}: {value!r} is not {schema.get('type')}"
    assert not (isinstance(value, bool) and schema.get("type") in ("integer", "number")), where
    if "enum" in schema:
        assert value in schema["enum"], f"{where}: {value!r} not in {schema['enum']}"
    if "minimum" in schema:
        assert value >= schema["minimum"], where
    if "maximum" in schema:
        assert value <= schema["maximum"], where
    for name in schema.get("required", []):
        assert name in value, f"{where}: {name} missing"
    if isinstance(value, list):
        assert len(value) >= schema.get("minItems", 0), where
        for index, item in enumerate(value):
            check(item, schema.get("items", {}), f"{where}[{index}]")
    if isinstance(value, dict) and "properties" in schema:
        for name, item in value.items():
            assert name in schema["properties"], f"{where}: unknown field {name}"
            check(item, schema["properties"][name], f"{where}.{name}")


class Mock:
    """Behaviour is set by each test through the attributes."""

    def __init__(self):
        self.submits, self.uploads, self.polls, self.downloads, self.events = [], {}, 0, 0, []
        self.problems = []
        self.submit_answers = []  # (status, body, headers), used before normal answers
        self.poll_answers = []  # same, or a string: a task status
        self.download_statuses = []
        self.put_status = 200
        self.direct_result = False
        self.drop_submit = False
        self.on_submit = lambda: None
        self.result = lambda sent: Image.eval(sent, lambda v: 255 - v)
        self.balance = 100
        self.plan = "pro"

    def app(self):
        app = web.Application(client_max_size=64_000_000)
        api = "/api/v1"
        app.router.add_get(api + "/presets", self.presets)
        app.router.add_post(api + "/storage/presign", self.presign)
        app.router.add_put("/bucket/{key:.+}", self.put)
        app.router.add_get("/results/{task}", self.download)
        app.router.add_get(api + "/tasks/{task}", self.task)
        for path in ("/match", "/film-effects/apply", "/stacks/apply", "/presets/{preset_name}/apply",
                     "/match/multi", "/looks/{look_name}/apply"):
            app.router.add_post(api + path, self.submit)
        app.router.add_post(api + "/stacks/apply-video", self.submit_clip)
        app.router.add_post(api + "/lut/export/before-after", self.lut)
        app.router.add_get(api + "/looks", self.looks)
        app.router.add_get(api + "/account", self.account)
        return app

    def base(self, request):
        return f"http://127.0.0.1:{request.url.port}"

    def authorised(self, request):
        return request.headers.get("X-API-Key") == KEY

    unauthorised = {"success": False, "error": "Invalid API key", "code": "invalid_api_key"}

    async def presets(self, request):
        self.events.append("presets")
        if "X-API-Key" in request.headers:
            self.problems.append("key sent to a public list")
        return web.json_response({"success": True, "presets": {
            "Mood": [{"name": "golden_hour"}, {"name": "new_mood"}, {"name": "../bad"}],
            "Cinematic": [{"name": "teal_orange"}, {"name": "some_film_title"}],
            "Era": [{"name": "era_instagram"}],
        }})

    async def looks(self, request):
        self.events.append("looks")
        return web.json_response({"success": True, "looks": [
            {"category": "Film Format", "name": "new_format"}, {"category": "Film Format", "name": "cinestill_800t"},
            {"category": "Cinematic", "name": "some_film_title"},
        ]})

    async def account(self, request):
        self.events.append("account")
        return web.json_response({"success": True, "plan": self.plan})

    async def presign(self, request):
        self.events.append("presign")
        if not self.authorised(request):
            return web.json_response(self.unauthorised, status=401)
        body = await request.json()
        self.validate(body, "PresignRequest")
        key = f"{body['folder']}/usr_test/{len(self.uploads)}"
        self.uploads[key] = None
        return web.json_response({
            "success": True, "key": key, "method": "PUT", "headers": {"Content-Type": body["content_type"]},
            "upload_url": f"{self.base(request)}/bucket/{key}",
        })

    async def put(self, request):
        self.events.append("put")
        if "X-API-Key" in request.headers:
            self.problems.append("key sent to storage")
        if "Content-Length" not in request.headers:
            self.problems.append("upload without a length")
        self.uploads[request.match_info["key"]] = await request.read()
        return web.Response(status=self.put_status)

    def validate(self, body, schema):
        try:
            check(body, {"$ref": schema})
        except AssertionError as error:
            self.problems.append(str(error))

    def validate_steps(self, body):
        if "effects" in body:
            self.validate(body["effects"], "FilmEffectsParams")
        for step in body.get("steps", []):
            params = step["params"]
            if step["type"] == "effect":
                self.validate(params["effects"], "FilmEffectsParams")
            elif step["type"] == "adjust":
                self.validate(params["settings"], "AdjustSettings")
            elif list(params) != [{"preset": "preset_name", "paper": "paper", "ntsc": "preset", "camera": "preset"}[step["type"]]]:
                self.problems.append(f"wrong step {step}")

    async def submit_clip(self, request):
        self.events.append("submit")
        body = await request.json()
        self.validate(body, "StackApplyVideoRequest")
        self.validate_steps(body)
        self.submits.append(("/stacks/apply-video", body))
        self.on_submit()
        if self.submit_answers:
            status, answer, headers = self.submit_answers.pop(0)
            return web.json_response(answer, status=status, headers=headers)
        task = f"video_{len(self.submits)}"
        setattr(self, task, b"graded " + self.uploads[body["video_key"]])
        return web.json_response({"success": True, "task_id": task}, status=202)

    async def lut(self, request):
        self.events.append("submit")
        body = await request.json()
        self.validate(body, "LutBeforeAfter")
        self.submits.append(("/lut/export/before-after", body))
        if self.submit_answers:
            status, answer, headers = self.submit_answers.pop(0)
            return web.json_response(answer, status=status, headers=headers)
        return web.Response(text='TITLE "ShotMatch look"\nLUT_3D_SIZE 33\n0 0 0\n')

    async def submit(self, request):
        self.events.append("submit")
        if not self.authorised(request):
            return web.json_response(self.unauthorised, status=401)
        path = request.path.removeprefix("/api/v1")
        body = await request.json()
        template = path
        if path.startswith("/presets/"):
            template = "/presets/{preset_name}/apply"
        if path.startswith("/looks/"):
            template = "/looks/{look_name}/apply"
        self.validate(body, SPEC["paths"][template]["request"])
        self.validate_steps(body)
        image_key = body.get("image_key") or body.get("target_key")
        self.submits.append((path, body))
        self.on_submit()
        if self.drop_submit:
            request.transport.close()
            return web.Response()
        if self.submit_answers:
            status, answer, headers = self.submit_answers.pop(0)
            return web.json_response(answer, status=status, headers=headers)
        cost = SPEC["paths"][template]["credits"]
        self.balance -= cost
        task = f"img_{len(self.submits)}"
        sent = Image.open(bytesio.BytesIO(self.uploads[image_key])).convert("RGB")
        setattr(self, task, self.result(sent))
        answer = {"success": True, "credits_remaining": self.balance}
        if self.direct_result:
            return web.json_response({**answer, "result_url": f"{self.base(request)}/results/{task}"})
        return web.json_response(
            {**answer, "task_id": task, "poll_url": f"/api/v1/tasks/{task}"}, status=202
        )

    async def task(self, request):
        self.polls += 1
        task = request.match_info["task"]
        state = self.poll_answers.pop(0) if self.poll_answers else "completed"
        if not isinstance(state, str):
            status, answer, headers = state
            return web.json_response(answer, status=status, headers=headers)
        answer = {"success": state != "failed", "status": state, "task_id": task}
        if state == "completed":
            answer["result_url"] = f"{self.base(request)}/results/{task}"
        if state == "failed":
            answer["error"] = "Processing failed"
        return web.json_response(answer)

    async def download(self, request):
        self.downloads += 1
        if "X-API-Key" in request.headers:
            self.problems.append("key sent to the result link")
        status = self.download_statuses.pop(0) if self.download_statuses else 200
        if status != 200:
            return web.Response(status=status)
        result = getattr(self, request.match_info["task"])
        if isinstance(result, bytes):
            return web.Response(body=result)
        buffer = bytesio.BytesIO()
        result.save(buffer, "PNG")
        return web.Response(body=buffer.getvalue())


@pytest.fixture
def mock(monkeypatch, tmp_path):
    from pathlib import Path as P

    monkeypatch.setattr(P, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("SHOTMATCH_API_KEY", KEY)
    monkeypatch.setattr(client, "LINK_SCHEMES", ("https", "http"))
    monkeypatch.setattr(client, "BASE_URL", "http://127.0.0.1:9/api/v1")
    for name in ("REQUEST_GAP", "SUBMIT_GAP"):
        monkeypatch.setattr(client, name, 0.0)
    monkeypatch.setattr(client, "POLL_EVERY", 0.01)
    monkeypatch.setattr(client, "JOBS", client.JobMemory())
    monkeypatch.setattr(catalog, "_lists", None)
    monkeypatch.setattr(catalog, "_last_attempt", 0.0)
    STATE.cancel, STATE.progress, STATE.shown, STATE.folder = False, [], [], tmp_path
    server = Mock()
    yield server
    assert server.problems == []


@pytest.fixture
def run(mock, monkeypatch):
    """Run a node against the mock, in a fresh event loop as ComfyUI does."""

    def runner(node, **inputs):
        async def main():
            running = web.AppRunner(mock.app())
            await running.setup()
            site = web.TCPSite(running, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            monkeypatch.setattr(client, "BASE_URL", f"http://127.0.0.1:{port}/api/v1")
            try:
                STATE.result = (await node.execute(**inputs)).result
                return STATE.result[0]
            finally:
                await running.cleanup()

        return asyncio.run(main())

    return runner
