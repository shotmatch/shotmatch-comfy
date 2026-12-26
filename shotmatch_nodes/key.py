"""Where the API key comes from.

The key is never a node input: ComfyUI writes node inputs into the workflow file and
into the metadata of saved pictures.
"""

import os
import re
import tempfile
from pathlib import Path

from .errors import ShotMatchError

ENV_NAME = "SHOTMATCH_API_KEY"
KEY_PREFIXES = ("shotmatch_", "cm_")  # cm_: older keys
KEY_PAGE = "https://shotmatch.io/account/api-keys"


def settings_dir() -> Path:
    return Path.home() / ".shotmatch"


def key_file() -> Path:
    return settings_dir() / "api_key.txt"


def find_api_key() -> tuple[str, str | None]:
    """The key and where it is from: "environment", "file" or None. The key is not checked."""
    key = os.environ.get(ENV_NAME, "").strip()
    if key:
        return key, "environment"
    try:
        # utf-8-sig: Notepad and PowerShell may add a byte order mark.
        key = key_file().read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        key = ""
    except (OSError, UnicodeDecodeError):
        raise ShotMatchError(
            f"The ShotMatch key file {key_file()} cannot be read. Save your key again in Settings > ShotMatch."
        ) from None
    return key, "file" if key else None


def load_api_key() -> str:
    key, source = find_api_key()
    if not key:
        raise ShotMatchError(
            f"No ShotMatch API key found. Open Settings > ShotMatch in ComfyUI and paste your key. "
            f"Create one at {KEY_PAGE}. You can also set the {ENV_NAME} environment variable and restart "
            f"ComfyUI, or save the key alone in the text file {key_file()}. "
            "Nothing was sent and no credit was used."
        )
    if not key.isascii() or not key.isprintable() or " " in key:
        where = f"the {ENV_NAME} environment variable" if source == "environment" else str(key_file())
        raise ShotMatchError(
            f"The ShotMatch API key in {where} is not valid: it must be a single line with no spaces. "
            "You can paste it again in Settings > ShotMatch."
        )
    return key


def clean_pasted_key(text) -> str:
    """A key as people paste it: with spaces, line breaks, quotes or terminal paste marks."""
    if not isinstance(text, str) or not text.strip():
        raise ShotMatchError("The field is empty. Paste your key first.")
    text = re.sub(r"\x1b?\[20[01]~", "", text)
    text = re.sub(r"[\s\x00-\x1f\x7f\u200b-\u200f\u2060\ufeff\"'`]", "", text)
    text = re.sub(r"^(X-API-Key:|SHOTMATCH_API_KEY=)", "", text, flags=re.I)
    if not text.startswith(KEY_PREFIXES):
        raise ShotMatchError("This is not a ShotMatch key: a key starts with shotmatch_ . Copy it again.")
    if text.count("shotmatch_") > 1:
        raise ShotMatchError("The key seems to be pasted more than once. Empty the field and paste it once.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,200}", text):
        raise ShotMatchError(
            "This key is incomplete or has unexpected characters. The list on the API Keys page only shows "
            "the start of each key: the whole key can be copied once, when it is created."
        )
    return text


def save_api_key(key: str) -> None:
    """Written for this user only, and in one go: a failure leaves the former key in place."""
    settings_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    # mkstemp creates the file with permission 600.
    handle, name = tempfile.mkstemp(prefix="api_key_", suffix=".tmp", dir=settings_dir())
    try:
        with os.fdopen(handle, "w", encoding="ascii") as file:
            file.write(key)
        os.replace(name, key_file())
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
