"""Choices shown in the menus.

Colour presets have a public list (GET /presets, no key). It is refreshed at most once a
day, and only when a node runs: loading ComfyUI never contacts ShotMatch.
Lenses, film types and film formats have no list endpoint; they are the values published in
https://shotmatch.io/docs/openapi.json.
"""

import asyncio
import json
import logging
import os
import re
import time

import aiohttp

from .errors import ShotMatchError
from .key import settings_dir

NONE = "none"

LENSES = [
    "vintage_prime", "mist_filter", "zoom_70s", "anamorphic", "camcorder_90s", "soviet_swirl",
    "studio_classic", "pastel_glow", "gold_flare", "yellowed_glass", "petzval_portrait", "eastern_scope",
]
FILMS = [
    "daylight_50", "tungsten_200", "daylight_250", "tungsten_500",
    "bw_negative_250", "reversal_100", "bw_reversal_200",
]
FORMATS = [
    "super_8", "standard_16", "super_16", "academy_35", "super_35", "35mm_8perf", "65mm_5perf", "65mm_15perf",
]
METHODS = ["natural", "direct", "smooth", "balanced"]

# The menu shows only presets with a neutral name. Whole categories, or single names where a
# category also holds film titles or brands. Any other preset works through other_preset_id.
NEUTRAL_CATEGORIES = ("Mood", "Era", "Genre")
NEUTRAL_NAMES = ("teal_orange", "moonlight", "spaghetti_western")
NOT_NEUTRAL = ("era_instagram",)

FALLBACK_PRESETS = [
    "teal_orange", "moonlight", "spaghetti_western",
    "golden_hour", "blue_hour", "nordic", "vintage", "moody_dark", "dreamy", "black_and_white",
    "faded_film", "hazy_summer", "rainy_day", "neon_night", "autumn_warm", "cold_steel", "candlelight",
    "era_70s", "era_80s", "era_90s", "era_y2k",
    "genre_horror", "genre_romance", "genre_scifi", "genre_documentary", "genre_music_video",
]

PRESET_ID = re.compile(r"[a-z0-9][a-z0-9_]{0,63}")
MAX_AGE = 24 * 3600

_presets: list[str] | None = None
_last_attempt = 0.0


def _cache_file():
    return settings_dir() / "comfyui_presets.json"


def _clean(names) -> list[str]:
    if not isinstance(names, list):
        return []
    good = [n for n in names if isinstance(n, str) and PRESET_ID.fullmatch(n) and n != NONE]
    return list(dict.fromkeys(good))[:300]


def neutral_presets(answer) -> list[str]:
    """Neutral preset names from a GET /presets answer."""
    names = []
    for category, items in answer["presets"].items():
        for item in items:
            name = item["name"]
            if name in NOT_NEUTRAL:
                continue
            if category in NEUTRAL_CATEGORIES or name in NEUTRAL_NAMES:
                names.append(name)
    return _clean(names)


def color_presets() -> list[str]:
    global _presets
    if _presets is None:
        cached = []
        try:
            cached = _clean(json.loads(_cache_file().read_text(encoding="utf-8")).get("presets"))
        except (OSError, ValueError, AttributeError):
            pass
        # Keep the built-in names too, so that a saved workflow stays valid.
        _presets = list(dict.fromkeys(FALLBACK_PRESETS + cached))
    return _presets


async def refresh(client) -> None:
    """Update the preset list if it is older than a day. A failure is never an error."""
    global _presets, _last_attempt
    now = time.time()
    try:
        age = now - _cache_file().stat().st_mtime
    except OSError:
        age = MAX_AGE
    if 0 <= age < MAX_AGE or now - _last_attempt < 3600:
        return
    _last_attempt = now
    try:
        names = neutral_presets(await asyncio.wait_for(client.public_get("/presets"), 10))
        if not names:
            return
        _cache_file().parent.mkdir(parents=True, exist_ok=True)
        temporary = _cache_file().with_suffix(".tmp")
        temporary.write_text(json.dumps({"presets": names}), encoding="utf-8")
        os.replace(temporary, _cache_file())
        _presets = None
    except (
        ShotMatchError, aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, LookupError, TypeError,
        AttributeError,
    ) as error:  # the built-in list still works
        logging.debug("[ShotMatch] preset list not refreshed: %s", type(error).__name__)
