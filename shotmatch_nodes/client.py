"""Small client for the ShotMatch API (https://shotmatch.io/docs/api).

Rules:
- the request that spends credits is sent once and never repeated;
- only polling and downloads are retried;
- a job that was started but not collected (cancel, timeout, lost connection) is remembered
  while ComfyUI runs, so the same inputs collect it instead of paying again;
- the API key goes to shotmatch.io only, never to the storage links, and redirects are refused.
"""

import asyncio
import hashlib
import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

import aiohttp

from . import __version__
from .errors import ShotMatchError
from .key import KEY_PAGE

UNKNOWN = (
    "The job may have been accepted and charged, so it was not sent again. "
    "Check your credits on https://shotmatch.io/account before running it again."
)
BASE_URL = "https://shotmatch.io/api/v1"
PRICING_PAGE = "https://shotmatch.io/pricing"

REQUEST_GAP = 1.1  # seconds between API calls: the limit is 60 per minute
SUBMIT_GAP = 2.1  # seconds between paid calls: the limit is 30 per minute
POLL_EVERY = 2.0  # raised for long jobs
MAX_POLL_EVERY = 10.0
JOB_TIMEOUT = 600.0
MAX_RESULT = 250 * 1000 * 1000
MAX_CLIP_RESULT = 4000 * 1000 * 1000
# No total limit: a clip can take long on a slow connection. A silent connection still ends.
TRANSFER_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=120)
LINK_SCHEMES = ("https",)


@dataclass
class Job:
    task_id: str | None = None
    result_url: str | None = None  # some answers give the result at once
    result: bytes | None = None


class JobMemory:
    """Jobs already paid for but not yet delivered to ComfyUI."""

    def __init__(self, max_jobs: int = 500, max_bytes: int = 500 * 1000 * 1000):
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._max_jobs = max_jobs
        self._max_bytes = max_bytes

    def get(self, key: str) -> Job | None:
        return self._jobs.get(key)

    def put(self, key: str, job: Job) -> None:
        self._jobs[key] = job
        self._jobs.move_to_end(key)
        while len(self._jobs) > self._max_jobs:
            self._jobs.popitem(last=False)
        kept = sum(len(j.result) for j in self._jobs.values() if j.result)
        for old in self._jobs.values():
            if kept <= self._max_bytes:
                break
            if old.result and old is not job and (old.task_id or old.result_url):
                kept -= len(old.result)
                old.result = None  # can be downloaded again

    def drop_result(self, key: str) -> None:
        """Keep the job but download its file again next time."""
        if key in self._jobs:
            self._jobs[key].result = None

    def forget(self, key: str) -> None:
        self._jobs.pop(key, None)


JOBS = JobMemory()


class _Pace:
    """Spaces out calls, for all nodes together (they may run at the same time)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._next = {"request": 0.0, "submit": 0.0}

    def reserve(self, submit: bool) -> float:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next["request"], self._next["submit"] if submit else 0.0)
            self._next["request"] = start + REQUEST_GAP
            if submit:
                self._next["submit"] = start + SUBMIT_GAP
            return start - now


_pace = _Pace()


def job_key(api_key: str, path: str, payload: dict, files: list[bytes]) -> str:
    digest = hashlib.sha256()
    for part in (api_key.encode(), path.encode(), json.dumps(payload, sort_keys=True).encode(), *files):
        digest.update(hashlib.sha256(part).digest())
    return digest.hexdigest()


def file_digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.digest()


class Client:
    def __init__(self, api_key: str, check_cancel: Callable[[], None] = lambda: None):
        self._key = api_key
        self._check_cancel = check_cancel
        self._session: aiohttp.ClientSession | None = None
        self.credits_remaining: int | None = None
        self.credits_required: int | None = None  # price of the last paid call, when it is given
        self.paid_calls = 0

    async def __aenter__(self):
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=300, sock_connect=20, sock_read=60),
            headers={"User-Agent": f"shotmatch-comfyui/{__version__}"},
        )
        return self

    async def __aexit__(self, *_):
        await self._session.close()

    # --- cancel ---------------------------------------------------------------------------

    async def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while True:
            self._check_cancel()
            left = end - time.monotonic()
            if left <= 0:
                return
            await asyncio.sleep(min(left, 0.25))

    async def _cancellable(self, work):
        """Wait for a coroutine, but stop within a moment when the user presses Cancel."""
        task = asyncio.ensure_future(work)
        try:
            while True:
                self._check_cancel()
                done, _ = await asyncio.wait({task}, timeout=0.25)
                if done:
                    return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    # --- requests -------------------------------------------------------------------------

    async def _call(self, method: str, path: str, body: dict | None = None, with_key: bool = True):
        """One API call. Returns (status, parsed JSON or {}, retry-after seconds or None)."""
        return (await self._call_raw(method, path, body, with_key))[:3]

    async def _call_raw(self, method: str, path: str, body: dict | None = None, with_key: bool = True):
        headers = {"X-API-Key": self._key} if with_key else {}
        async with self._session.request(
            method, BASE_URL + path, json=body, headers=headers, allow_redirects=False
        ) as response:
            raw = await response.read()
            try:
                answer = json.loads(raw)
            except ValueError:
                answer = {}
            if not isinstance(answer, dict):
                answer = {}
            try:
                retry_after = min(max(float(response.headers.get("Retry-After", "")), 0.0), 60.0)
            except ValueError:
                retry_after = None
            if type(answer.get("credits_remaining")) is int:
                self.credits_remaining = answer["credits_remaining"]
            return response.status, answer, retry_after, raw

    async def public_get(self, path: str) -> dict:
        """A free, public list. No key is sent."""
        await self._sleep(_pace.reserve(submit=False))
        status, answer, _ = await self._cancellable(self._call("GET", path, with_key=False))
        if status != 200:
            raise ShotMatchError(f"HTTP {status}")
        return answer

    async def plan(self) -> str | None:
        """The plan of the account (free), or None when it cannot be read."""
        await self._sleep(_pace.reserve(submit=False))
        try:
            status, answer, _ = await self._cancellable(self._call("GET", "/account"))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None
        plan = answer.get("plan")
        return plan.lower() if status == 200 and isinstance(plan, str) else None

    async def upload(self, data: bytes, content_type: str) -> str:
        """Upload a picture (free) and return its storage key."""
        name = "image.png" if content_type == "image/png" else "image.jpg"
        return await self._upload(data, content_type, name, "images")

    async def upload_clip(self, path: Path) -> str:
        """Upload an MP4 from disk (free) and return its storage key."""
        return await self._upload(path, "video/mp4", "clip.mp4", "videos")

    async def _upload(self, data: bytes | Path, content_type: str, name: str, folder: str) -> str:
        no_charge = "Nothing was processed or charged for it."
        await self._sleep(_pace.reserve(submit=False))
        try:
            status, answer, retry_after = await self._cancellable(
                self._call(
                    "POST", "/storage/presign",
                    {"filename": name, "content_type": content_type, "folder": folder},
                )
            )
            if status != 200:
                raise _api_error(status, answer, retry_after, no_charge)
            key, url = answer.get("key"), answer.get("upload_url")
            if not isinstance(key, str) or not _is_web_link(url):
                raise ShotMatchError(f"ShotMatch gave no upload address. {no_charge}")
            status = await self._cancellable(self._put(url, data, content_type))
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise ShotMatchError(
                f"The upload to ShotMatch failed (network problem or timeout). {no_charge} "
                "Check your connection and run again."
            ) from None
        if status not in (200, 201, 204):
            raise ShotMatchError(
                f"The upload was refused (HTTP {status}). {no_charge}"
            )
        return key

    async def _put(self, url: str, data: bytes | Path, content_type: str) -> int:
        if isinstance(data, Path):
            with open(data, "rb") as file:
                return await self._put(url, file, content_type)
        async with self._session.put(
            url, data=data, headers={"Content-Type": content_type}, allow_redirects=False,
            timeout=TRANSFER_TIMEOUT,
        ) as response:
            return response.status

    async def _pay(self, path: str, payload: dict) -> tuple[dict, bytes]:
        """The paid call. Sent once: no retry, and Cancel waits until the answer is known."""
        await self._sleep(_pace.reserve(submit=True))
        try:
            status, answer, retry_after, raw = await self._call_raw("POST", path, payload)
        except aiohttp.ClientConnectorError:
            raise ShotMatchError(
                "ShotMatch cannot be reached. The job was not sent. Check your connection."
            ) from None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise ShotMatchError(f"The connection was lost while the job was being sent. {UNKNOWN}") from None
        if status >= 500:
            raise _api_error(status, answer, retry_after, UNKNOWN)
        if status not in (200, 202):
            raise _api_error(status, answer, retry_after, "Nothing was processed.")
        self.paid_calls += 1
        price = answer.get("credits_required")
        self.credits_required = price if type(price) is int else None
        return answer, raw

    async def _submit(self, path: str, payload: dict) -> Job:
        answer, _ = await self._pay(path, payload)
        task_id, url = answer.get("task_id"), answer.get("result_url")
        if not (isinstance(task_id, str) and task_id) and not _is_web_link(url):
            raise ShotMatchError(f"ShotMatch answered without a job number. {UNKNOWN}")
        if isinstance(task_id, str) and task_id:
            return Job(task_id=task_id)
        return Job(result_url=url)

    async def _wait(self, task_id: str, timeout: float) -> str:
        """Poll a job until it ends. Free, so temporary problems are retried."""
        start = time.monotonic()
        end = start + timeout
        problems = 0
        while time.monotonic() < end:
            pause = min(max(POLL_EVERY, (time.monotonic() - start) / 20), MAX_POLL_EVERY)
            await self._sleep(max(pause, _pace.reserve(submit=False)))
            retry_after = None
            try:
                status, answer, retry_after = await self._cancellable(
                    self._call("GET", "/tasks/" + quote(task_id, safe=""))
                )
            except (aiohttp.ClientError, asyncio.TimeoutError):
                status, answer = 0, {}
            if status == 200:
                problems = 0
                state = answer.get("status")
                if state == "completed":
                    if not _is_web_link(answer.get("result_url")):
                        raise ShotMatchError(f"ShotMatch job {task_id} has ended but gives no result link.")
                    return answer["result_url"]
                if state in ("failed", "error", "cancelled"):
                    raise JobFailed(
                        f"ShotMatch could not process this: {_text(answer.get('error')) or 'no reason given'} "
                        f"(job {task_id}). If a credit was used for a failure on the ShotMatch side, "
                        "ask support to restore it."
                    )
            elif status == 404:
                raise JobFailed(
                    f"ShotMatch no longer knows job {task_id} (it may have expired). "
                    "Running again starts a new job, with a new charge."
                )
            elif status in (0, 429) or status >= 500:
                problems += 1
                await self._sleep(retry_after if retry_after is not None else min(2.0 * problems, 20.0))
            else:
                raise _api_error(status, answer, retry_after, f"Job {task_id} was already started.")
        raise ShotMatchError(
            f"ShotMatch job {task_id} was not ready after {int(timeout / 60)} minutes. Run again with the same "
            "inputs, without restarting ComfyUI, to collect it at no extra cost."
        )

    async def _get_file(self, url: str, target: Path | None) -> tuple[int, bytes]:
        async with self._session.get(url, timeout=TRANSFER_TIMEOUT) as response:
            if response.status != 200:
                return response.status, b""
            if target is not None:
                size = 0
                with open(target, "wb") as file:
                    async for chunk in response.content.iter_chunked(1 << 20):
                        size += len(chunk)
                        if size > MAX_CLIP_RESULT:
                            raise ShotMatchError("The result file from ShotMatch is larger than expected.")
                        file.write(chunk)
                return (200 if size else 502), b""
            data = bytearray()
            async for chunk in response.content.iter_chunked(1 << 18):
                data += chunk
                if len(data) > MAX_RESULT:
                    raise ShotMatchError("The result file from ShotMatch is larger than expected.")
            return 200, bytes(data)

    async def _download(self, url: str, target: Path | None = None) -> bytes:
        for attempt in range(4):
            await self._sleep(2.0 * attempt)
            try:
                status, data = await self._cancellable(self._get_file(url, target))
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
            if status == 200:
                return data
            if status < 500 and status != 429:
                break
        raise ShotMatchError(
            "The result could not be downloaded. Run again with the same inputs, without restarting "
            "ComfyUI, to collect it at no extra cost."
        )

    async def _collect(self, key: str, path: str, make_payload, timeout: float, target: Path | None = None) -> Job:
        """Start the job, or find it again, and get its result. `make_payload` uploads: new jobs only."""
        job = JOBS.get(key)
        if job is None:
            job = await self._submit(path, await make_payload())
            JOBS.put(key, job)
        if job.result is None:
            try:
                data = await self._download(job.result_url or await self._wait(job.task_id, timeout), target)
            except JobFailed:
                JOBS.forget(key)
                raise
            if target is None:
                job.result = data
                JOBS.put(key, job)
        return job

    async def run(self, key: str, path: str, make_payload) -> bytes:
        """Result bytes for one image."""
        return (await self._collect(key, path, make_payload, JOB_TIMEOUT)).result

    async def run_to_file(self, key: str, path: str, make_payload, target: Path, timeout: float) -> None:
        """Result of a long job, written to disk."""
        await self._collect(key, path, make_payload, timeout, target)

    async def run_text(self, key: str, path: str, make_payload, must_contain: bytes) -> bytes:
        """A paid call that answers directly with a text file."""
        job = JOBS.get(key)
        if job is None:
            _, raw = await self._pay(path, await make_payload())
            if must_contain not in raw:
                raise ShotMatchError(f"ShotMatch did not return the expected file. {UNKNOWN}")
            job = Job(result=raw)
            JOBS.put(key, job)
        return job.result


class JobFailed(ShotMatchError):
    pass


def _is_web_link(url) -> bool:
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    return parts.scheme in LINK_SCHEMES and bool(parts.hostname)


def _text(value) -> str:
    """Server text, on one line and short enough for an error box."""
    return " ".join(value.split())[:300] if isinstance(value, str) else ""


def _api_error(status: int, answer: dict, retry_after: float | None, after: str) -> ShotMatchError:
    reason = _text(answer.get("error"))
    if status == 401:
        text = f"ShotMatch refused the API key (401). Check it, or create a new one at {KEY_PAGE}."
    elif status == 402:
        need, left = answer.get("credits_required"), answer.get("credits_remaining")
        detail = f" This call needs {need}, you have {left}." if type(need) is int and type(left) is int else ""
        text = f"Not enough ShotMatch credits (402).{detail} See {PRICING_PAGE}."
    elif status == 403:
        text = f"ShotMatch refused this call (403): {reason or 'your plan does not include it'}."
    elif status == 409 and answer.get("code") == "price_changed":
        need = answer.get("credits_required")
        price = f"This run costs {need} ShotMatch credits" if type(need) is int else "This run costs more"
        text = (f"{price}, above your credit_limit. No credit was used. "
                "Raise credit_limit if you agree with the price, or resize the clip to 1080p.")
    elif status == 429:
        wait = f"{int(retry_after)} seconds" if retry_after else "a minute"
        text = f"Too many ShotMatch requests (429). Wait {wait}, then run again."
    elif status in (400, 404, 422):
        details = answer.get("details")
        first = details[0] if isinstance(details, list) and details and isinstance(details[0], dict) else {}
        extra = _text(first.get("msg"))
        text = f"ShotMatch did not accept the request ({status}): {reason or 'no reason given'}."
        text += f" {extra}." if extra else ""
    else:
        text = f"ShotMatch has a problem (HTTP {status}): {reason or 'no reason given'}."
    return ShotMatchError(f"{text} {after}")
