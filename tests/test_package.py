"""The pack as ComfyUI and the registry see it."""

import asyncio
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
SOCKETS = ("IMAGE", "VIDEO", "SHOTMATCH_STACK")
# Permanent once published: saved workflows refer to them.
NODE_IDS = [
    "ShotMatchAdjust", "ShotMatchLook", "ShotMatchPrintPaper", "ShotMatchGrain", "ShotMatchHalation",
    "ShotMatchBloom", "ShotMatchLens", "ShotMatchVignette", "ShotMatchChromaticAberration", "ShotMatchScratchesDust", "ShotMatchVHS",
    "ShotMatchFlicker", "ShotMatchRender", "ShotMatchOneClickLook", "ShotMatchRenderClip", "ShotMatchColorMatch",
    "ShotMatchExportLUT",
]


def load_like_comfyui():
    """ComfyUI loads a folder by path, under a module name made from that path."""
    name = str(ROOT).replace(".", "_x_")
    spec = importlib.util.spec_from_file_location(name, ROOT / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)

    async def nodes():
        extension = await module.comfy_entrypoint()
        await extension.on_load()
        return await extension.get_node_list()

    return {node.define_schema().node_id: node.define_schema() for node in asyncio.run(nodes())}


def test_loads_by_path():
    schemas = load_like_comfyui()
    assert list(schemas) == NODE_IDS
    assert all(s.category.startswith("ShotMatch/") and s.description for s in schemas.values())
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for schema in schemas.values():
        assert schema.display_name.removeprefix("ShotMatch ").split(" (")[0] in readme


def test_loading_adds_the_key_panel(monkeypatch):
    routes = web.RouteTableDef()
    monkeypatch.setattr(sys.modules["server"].PromptServer.instance, "routes", routes, raising=False)
    load_like_comfyui()
    assert {(r.method, r.path) for r in routes} == {
        ("GET", "/shotmatch/key"), ("POST", "/shotmatch/key"),
        ("POST", "/shotmatch/key/check"), ("POST", "/shotmatch/key/remove"),
    }
    module = sys.modules[str(ROOT).replace(".", "_x_")]
    assert (ROOT / module.WEB_DIRECTORY / "shotmatch.js").is_file()


def test_old_comfyui_gets_a_clear_message(monkeypatch):
    monkeypatch.setitem(sys.modules, "comfy_api.latest", None)
    with pytest.raises(ImportError, match="ComfyUI 0.4.0 or newer"):
        load_like_comfyui()


@pytest.mark.parametrize("file", sorted((ROOT / "example_workflows").glob("*.json")), ids=lambda f: f.stem)
def test_example_workflow(file):
    workflow = json.loads(file.read_text(encoding="utf-8"))
    schemas = load_like_comfyui()
    nodes = {node["id"]: node for node in workflow["nodes"]}
    for link, source, out, target, slot, kind in workflow["links"]:
        assert link in nodes[source]["outputs"][out]["links"] and nodes[source]["outputs"][out]["type"] == kind
        assert nodes[target]["inputs"][slot]["link"] == link and nodes[target]["inputs"][slot]["type"] == kind
    ours = [node for node in nodes.values() if node["type"] in schemas]
    assert ours
    for node in ours:
        inputs = schemas[node["type"]].inputs
        sockets = [i.id for i in inputs if i.kind in SOCKETS]
        assert [i["name"] for i in node["inputs"]] == sockets
        widgets = [i for i in inputs if i.kind not in SOCKETS]
        assert len(widgets) == len(node["widgets_values"])
        for widget, value in zip(widgets, node["widgets_values"]):
            options = widget.options
            if widget.kind == "COMBO":
                assert value in options["options"]
            elif widget.kind in ("INT", "FLOAT"):
                assert options["min"] <= value <= options["max"]


def test_registry_rules():
    """https://docs.comfy.org/registry/standards: no eval, exec, subprocess; nothing hidden."""
    for file in [ROOT / "__init__.py", *(ROOT / "shotmatch_nodes").glob("*.py")]:
        text = file.read_text(encoding="utf-8")
        assert not re.search(r"\b(eval|exec|__import__)\s*\(|subprocess|os\.system|base64|pickle", text), file


def test_versions_agree():
    project = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    version = re.search(r'^version = "(\d+\.\d+\.\d+)"', project, re.M).group(1)
    assert f'__version__ = "{version}"' in (ROOT / "shotmatch_nodes/__init__.py").read_text()
    assert f"## {version}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
