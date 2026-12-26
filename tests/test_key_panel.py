"""The local routes behind Settings > ShotMatch."""

import asyncio
import json
import logging
import os
import re
import stat

import aiohttp
import pytest
from aiohttp import web
from conftest import ROOT

from shotmatch_nodes import client, key, key_routes

GOOD = "shotmatch_" + "0a1b2c3d" * 8
OTHER = "shotmatch_" + "f" * 64


class Account:
    status, calls = 200, 0

    async def answer(self, request):
        self.calls += 1
        if self.status != 200:
            return web.json_response({"error": "down " + request.headers["X-API-Key"]}, status=self.status)
        if request.headers["X-API-Key"] != GOOD:
            return web.json_response({"error": "Invalid API key"}, status=401)
        return web.json_response({"success": True, "plan": "pro", "credits_remaining": 142, "email": "me@example.com"})


@pytest.fixture
def panel(mock, monkeypatch, tmp_path, caplog):
    """visit(async function(post, get, base)) with a local ComfyUI-like server and a fake ShotMatch."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.delenv(key.ENV_NAME)
    account, seen = Account(), []

    def visit(story):
        async def main():
            comfy, shotmatch, routes = web.Application(client_max_size=10**8), web.Application(), web.RouteTableDef()
            key_routes.register(routes)
            comfy.add_routes(routes)
            shotmatch.router.add_get("/api/v1/account", account.answer)
            runners, ports = [], []
            for app in (comfy, shotmatch):
                runner = web.AppRunner(app)
                await runner.setup()
                site = web.TCPSite(runner, "127.0.0.1", 0)
                await site.start()
                runners.append(runner)
                ports.append(site._server.sockets[0].getsockname()[1])
            if account.status:
                monkeypatch.setattr(client, "BASE_URL", f"http://127.0.0.1:{ports[1]}/api/v1")
            base = f"http://127.0.0.1:{ports[0]}"
            async with aiohttp.ClientSession() as session:
                async def send(method, path="", headers=None, **body):
                    headers = {"Origin": base, **(headers or {})}
                    headers = {k: v for k, v in headers.items() if v is not None}
                    async with session.request(method, f"{base}/shotmatch/key{path}", headers=headers, **body) as r:
                        text = await r.text()
                        seen.append(text + str(r.headers))
                        return r.status, json.loads(text)

                try:
                    await story(send)
                finally:
                    for runner in runners:
                        await runner.cleanup()

        asyncio.run(main())

    visit.account = account
    yield visit
    everything = "".join(seen) + caplog.text
    for secret in (GOOD, OTHER, GOOD[10:40], "me@example.com"):
        assert secret not in everything
    assert not list(tmp_path.glob(".shotmatch/*.tmp"))


def test_save_check_remove(panel):
    async def story(send):
        assert (await send("GET"))[1]["source"] is None
        status, answer = await send("POST", json={"key": GOOD})
        assert status == 200 and answer["ends"] == GOOD[-4:] and answer["source"] == "file"
        assert answer["account"] == {"result": "ok", "plan": "pro", "credits": 142}
        assert key.key_file().read_bytes() == GOOD.encode() and key.load_api_key() == GOOD
        if os.name == "posix":
            assert stat.S_IMODE(key.key_file().stat().st_mode) == 0o600
        assert (await send("POST", "/check", json={}))[1]["account"]["result"] == "ok"
        status, answer = await send("POST", "/remove", json={})
        assert status == 200 and answer["source"] is None and not key.key_file().exists()
        assert (await send("POST", "/remove", json={}))[0] == 200

    panel(story)


@pytest.mark.parametrize("pasted", [
    f"  {GOOD}\r\n", f"\x1b[200~{GOOD}\x1b[201~", f"[200~{GOOD}[201~", f'"{GOOD}"', f"\ufeff{GOOD}\u200b",
    GOOD[:30] + "\n  " + GOOD[30:], f"X-API-Key: {GOOD}", f"SHOTMATCH_API_KEY={GOOD}",
])
def test_pasted_keys_are_cleaned(pasted):
    assert key.clean_pasted_key(pasted) == GOOD


@pytest.mark.parametrize("bad", ["", "  \n", None, 5, ["x"], "hello", "shotmatch_abc", GOOD + GOOD, "shotmatch_0a1b2c3d…",
                                 GOOD + "é", GOOD + "/../x", GOOD * 4])
def test_bad_text_is_refused_without_asking_shotmatch(panel, bad):
    async def story(send):
        status, answer = await send("POST", json={"key": bad})
        assert status == 400 and answer["error"] and not key.key_file().exists()

    panel(story)
    assert panel.account.calls == 0


def test_wrong_key_keeps_the_former_one(panel):
    async def story(send):
        await send("POST", json={"key": GOOD})
        status, answer = await send("POST", json={"key": OTHER})
        assert status == 400 and "not saved" in answer["error"]
        assert key.load_api_key() == GOOD

    panel(story)


def test_shotmatch_down(panel):
    panel.account.status = 503

    async def story(send):
        status, answer = await send("POST", json={"key": GOOD})
        assert status == 200 and answer["account"]["result"] == "unknown" and "503" in answer["account"]["reason"]
        assert key.load_api_key() == GOOD

    panel(story)


def test_no_connection(panel):
    panel.account.status = 0  # BASE_URL stays on a closed port

    async def story(send):
        assert (await send("POST", json={"key": GOOD}))[1]["account"]["result"] == "unknown"

    panel(story)


@pytest.mark.parametrize("headers", [
    {"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:1"},
    {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "none"},
])
def test_other_sites_are_refused(panel, headers):
    async def story(send):
        for method, path in (("GET", ""), ("POST", ""), ("POST", "/check"), ("POST", "/remove")):
            body = {} if method == "GET" else {"json": {"key": GOOD}}
            assert (await send(method, path, headers, **body))[0] == 403
        assert not key.key_file().exists()

    panel(story)
    assert panel.account.calls == 0


def test_behind_a_proxy(panel):
    async def story(send):
        proxy = {"Host": "pod.example", "Origin": "https://pod.example"}
        assert (await send("POST", "/check", proxy, json={}))[0] == 200
        assert (await send("POST", "/check", {**proxy, "Origin": "https://evil.example"}, json={}))[0] == 403
        assert (await send("POST", "/check", {"Host": "inside:8188", "Origin": "https://pod.example",
                                              "Sec-Fetch-Site": "same-origin"}, json={}))[0] == 200

    panel(story)


def test_only_small_json(panel):
    async def story(send):
        assert (await send("POST", data={"key": GOOD}))[0] == 415
        assert (await send("POST", data=json.dumps({"key": GOOD}), headers={"Content-Type": "text/plain"}))[0] == 415
        assert (await send("POST", json={"key": GOOD + " " * 5000}))[0] == 413
        for raw in (b"[]", b"{", b"\xff\xfe"):
            assert (await send("POST", data=raw, headers={"Content-Type": "application/json"}))[0] == 400
        assert not key.key_file().exists()

    panel(story)
    assert panel.account.calls == 0


def test_environment_variable_wins(panel, monkeypatch):
    monkeypatch.setenv(key.ENV_NAME, GOOD)

    async def story(send):
        key.save_api_key(OTHER)
        state = (await send("GET"))[1]
        assert state["source"] == "environment" and state["ends"] == GOOD[-4:]
        assert (await send("POST", "/check", json={}))[1]["account"]["result"] == "ok"

    panel(story)


def test_failed_write_keeps_the_former_key(panel, monkeypatch):
    async def story(send):
        await send("POST", json={"key": GOOD})

        def fail(*_):
            raise PermissionError("no " + GOOD)

        monkeypatch.setattr(os, "replace", fail)
        assert (await send("POST", json={"key": GOOD}))[0] == 500
        assert key.load_api_key() == GOOD

    panel(story)


def test_node_error_names_the_panel(mock, monkeypatch):
    monkeypatch.delenv(key.ENV_NAME)
    with pytest.raises(key.ShotMatchError, match="Settings > ShotMatch"):
        key.load_api_key()


def test_panel_script_keeps_the_key_to_itself():
    text = (ROOT / "web" / "shotmatch.js").read_text(encoding="utf-8")
    assert not re.search(r"localStorage|sessionStorage|indexedDB|cookie|console\.|innerHTML|eval\(|setting\.set|import\(", text)
    assert set(re.findall(r"https?://[^\"'\s]+", text)) == {key.KEY_PAGE}
