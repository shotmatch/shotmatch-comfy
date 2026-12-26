"""Where the API key comes from.

The key is never a node input: ComfyUI writes node inputs into the workflow file and
into the metadata of saved pictures.
"""

import os
from pathlib import Path

from .errors import ShotMatchError

ENV_NAME = "SHOTMATCH_API_KEY"
KEY_PAGE = "https://shotmatch.io/account/api-keys"


def settings_dir() -> Path:
    return Path.home() / ".shotmatch"


def key_file() -> Path:
    return settings_dir() / "api_key.txt"


def load_api_key() -> str:
    key = os.environ.get(ENV_NAME, "").strip()
    source = f"the {ENV_NAME} environment variable"
    if not key:
        source = str(key_file())
        try:
            # utf-8-sig: Notepad and PowerShell may add a byte order mark.
            key = key_file().read_text(encoding="utf-8-sig").strip()
        except FileNotFoundError:
            key = ""
        except (OSError, UnicodeDecodeError):
            raise ShotMatchError(
                f"The ShotMatch key file {key_file()} cannot be read. Save it as plain UTF-8 text."
            ) from None
    if not key:
        raise ShotMatchError(
            f"No ShotMatch API key found. Create one at {KEY_PAGE}, then either set the "
            f"{ENV_NAME} environment variable and restart ComfyUI, or save the key alone in the "
            f"text file {key_file()}. Nothing was sent and no credit was used."
        )
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ShotMatchError(
            f"The ShotMatch API key in {source} is not valid: it must be a single line with no spaces."
        )
    return key
