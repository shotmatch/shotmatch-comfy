"""Local routes behind the Settings > ShotMatch panel.

The browser can save, check or remove the key, but can never read it back: answers only
hold its last four characters. The key is never logged and never appears in an error.
"""

import asyncio
import ipaddress
import json
import re
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from . import client as api
from . import key as keys
from .errors import ShotMatchError

MAX_BODY = 4096
CHECK_TIMEOUT = 30


def _allowed(request: web.Request) -> bool:
    """Only pages of this ComfyUI. Stricter than ComfyUI's own check, which these routes also pass."""
    site = request.headers.get("Sec-Fetch-Site")
    if site is not None:
        return site == "same-origin"  # set by the browser itself, a page cannot change it
    # Browsers leave that header out on plain http network addresses, but a POST always has Origin.
    origin = request.headers.get("Origin")
    if origin is None:
        return True  # not a browser
    try:
        ours, theirs = urlsplit("//" + request.headers.get("Host", "").lower()), urlsplit(origin.lower())
        if not theirs.hostname or ours.hostname != theirs.hostname:
            return False
        # Some proxies drop the port from Host.
        return ours.port is None or ours.port == (theirs.port or {"http": 80, "https": 443}.get(theirs.scheme))
    except ValueError:
        return False


def _on_network() -> bool:
    """True when this ComfyUI has several users or listens beyond this machine."""
    try:
        from comfy.cli_args import args
    except ImportError:
        return False
    if getattr(args, "multi_user", False):
        return True
    for address in str(getattr(args, "listen", "") or "127.0.0.1").split(","):
        try:
            if not ipaddress.ip_address(address.strip()).is_loopback:
                return True
        except ValueError:
            if address.strip() != "localhost":
                return True
    return False


def _state() -> dict:
    state = {"source": None, "ends": None, "file": str(keys.key_file()), "shared": _on_network()}
    try:
        key, state["source"] = keys.find_api_key()
    except ShotMatchError as error:
        state["problem"] = str(error)
        return state
    state["ends"] = key[-4:] if len(key) >= 20 else None
    state["saved"] = keys.key_file().exists()
    return state


async def _account(key: str) -> dict:
    """The free account call. result: ok, refused or unknown."""
    try:
        async with asyncio.timeout(CHECK_TIMEOUT) if hasattr(asyncio, "timeout") else _no_limit():
            async with api.Client(key) as client:
                status, answer, _ = await client._call("GET", "/account")
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return {"result": "unknown", "reason": "ShotMatch cannot be reached. Check your connection."}
    if status == 401:
        return {"result": "refused"}
    if status != 200:
        return {"result": "unknown", "reason": f"ShotMatch answered HTTP {status}. Try again later."}
    plan, credits = answer.get("plan"), answer.get("credits_remaining")
    return {
        "result": "ok",
        "plan": plan if isinstance(plan, str) and re.fullmatch(r"[A-Za-z0-9 _-]{1,30}", plan) else None,
        "credits": credits if type(credits) is int else None,
    }


class _no_limit:
    """Python 3.10 has no asyncio.timeout; the client has its own network timeouts."""

    async def __aenter__(self):
        pass

    async def __aexit__(self, *_):
        return False


def _answer(body: dict, status: int = 200) -> web.Response:
    return web.json_response(body, status=status, headers={"Cache-Control": "no-store"})


def _error(text: str, status: int) -> web.Response:
    return _answer({"error": text}, status)


async def _body(request: web.Request) -> dict | web.Response:
    if not _allowed(request):
        return _error("Refused: this request does not come from this ComfyUI page.", 403)
    if request.content_type != "application/json":
        return _error("Refused: JSON only.", 415)
    raw = b""
    while len(raw) <= MAX_BODY and (block := await request.content.read(MAX_BODY + 1 - len(raw))):
        raw += block
    if len(raw) > MAX_BODY:
        return _error("This is far too long to be a ShotMatch key. Copy the key again.", 413)
    try:
        body = json.loads(raw)
    except ValueError:  # also covers bad UTF-8
        body = None
    return body if isinstance(body, dict) else _error("Refused: a JSON object is expected.", 400)


async def get_state(request: web.Request) -> web.Response:
    if not _allowed(request):
        return _error("Refused: this request does not come from this ComfyUI page.", 403)
    return _answer(_state())


async def save(request: web.Request) -> web.Response:
    body = await _body(request)
    if isinstance(body, web.Response):
        return body
    try:
        key = keys.clean_pasted_key(body.get("key"))
    except ShotMatchError as error:
        return _error(str(error), 400)
    account = await _account(key)
    if account["result"] == "refused":
        return _error(
            "ShotMatch does not recognise this key, so it was not saved. "
            "Create a new one on the API Keys page and copy it with its Copy button.", 400)
    try:
        keys.save_api_key(key)
    except OSError as error:
        return _error(f"The key could not be written to {keys.key_file()} ({type(error).__name__}).", 500)
    return _answer({**_state(), "account": account})


async def check(request: web.Request) -> web.Response:
    body = await _body(request)
    if isinstance(body, web.Response):
        return body
    try:
        key = keys.load_api_key()
    except ShotMatchError:
        return _answer(_state())
    return _answer({**_state(), "account": await _account(key)})


async def remove(request: web.Request) -> web.Response:
    body = await _body(request)
    if isinstance(body, web.Response):
        return body
    try:
        keys.key_file().unlink(missing_ok=True)
    except OSError as error:
        return _error(f"{keys.key_file()} could not be removed ({type(error).__name__}).", 500)
    return _answer(_state())


def register(routes: web.RouteTableDef) -> None:
    """ComfyUI also serves each of these under /api."""
    routes.get("/shotmatch/key")(get_state)
    routes.post("/shotmatch/key")(save)
    routes.post("/shotmatch/key/check")(check)
    routes.post("/shotmatch/key/remove")(remove)
