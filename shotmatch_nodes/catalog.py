"""Choices shown in the menus.

Colour presets and looks have public lists (GET /presets and /looks, no key). They are
refreshed at most once a day, and only when a node runs: loading ComfyUI never contacts ShotMatch.
Lenses, film types, film formats, eras and tapes have no list endpoint; they are the values published in
https://shotmatch.io/docs/openapi.json and https://shotmatch.io/api/v1/styles.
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

LENSES = [
    "vintage_prime", "mist_filter", "zoom_70s", "anamorphic", "camcorder_90s", "soviet_swirl",
    "studio_classic", "pastel_glow", "gold_flare", "yellowed_glass", "petzval_portrait", "eastern_scope",
]
FILMS = [
    "daylight_50", "tungsten_200", "daylight_250", "tungsten_500",
    "bw_negative_250", "reversal_100", "bw_reversal_200", "bw_fine_100",
]
FORMATS = [
    "super_8", "standard_16", "super_16", "academy_35", "super_35", "35mm_8perf", "65mm_5perf", "65mm_15perf",
]
# Menu name -> id in the API: the ids are product names.
PAPERS = {
    "photo_neutral": "endura_premier", "photo_soft": "portra_endura", "photo_vivid": "supra_endura",
    "photo_blue_green": "crystal_archive", "cinema_print": "vision_2383", "cinema_print_deep": "vision_2393",
}
METHODS = ["natural", "direct", "smooth", "balanced"]
BLENDS = ["uniform", "horizontal", "vertical", "diagonal", "radial"]
ERAS = ["silent_1920s", "home_movie_8mm", "print_70s", "film_16mm"]
TAPES = ["vhs_clean", "vhs_standard", "vhs_worn", "minidv_clean", "minidv_standard", "minidv_lowlight"]

# The menu shows only presets with a neutral name. Whole categories, or single names where a
# category also holds film titles or brands. Any other preset works through other_preset_id.
NEUTRAL_CATEGORIES = ("Mood", "Era", "Genre", "Film Format")
NEUTRAL_NAMES = ("teal_orange", "moonlight", "spaghetti_western")
NOT_NEUTRAL = ("era_instagram", "cinestill_800t")

FALLBACK_PRESETS = [
    "teal_orange", "moonlight", "spaghetti_western",
    "golden_hour", "blue_hour", "nordic", "vintage", "moody_dark", "dreamy", "black_and_white",
    "faded_film", "hazy_summer", "rainy_day", "neon_night", "autumn_warm", "cold_steel", "candlelight",
    "era_70s", "era_80s", "era_90s", "era_y2k",
    "genre_horror", "genre_romance", "genre_scifi", "genre_documentary", "genre_music_video",
]

FALLBACK_LOOKS = FALLBACK_PRESETS + ["super_8", "16mm", "35mm", "65mm", "vintage_35mm"]

PRESET_ID = re.compile(r"[a-z0-9][a-z0-9_]{0,63}")
MAX_AGE = 24 * 3600

_lists: dict[str, list[str]] | None = None
_last_attempt = 0.0


def _cache_file():
    return settings_dir() / "comfyui_presets.json"


def _clean(names) -> list[str]:
    if not isinstance(names, list):
        return []
    good = [n for n in names if isinstance(n, str) and PRESET_ID.fullmatch(n)]
    return list(dict.fromkeys(good))[:300]


def _neutral(items: list[tuple[str, str]]) -> list[str]:
    """Neutral names among (category, name) pairs."""
    return _clean([
        name for category, name in items
        if name not in NOT_NEUTRAL and (category in NEUTRAL_CATEGORIES or name in NEUTRAL_NAMES)
    ])


def _load() -> dict[str, list[str]]:
    global _lists
    if _lists is None:
        try:
            cached = json.loads(_cache_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = {}
        if not isinstance(cached, dict):
            cached = {}
        # Keep the built-in names too, so that a saved workflow stays valid.
        _lists = {
            "presets": list(dict.fromkeys(FALLBACK_PRESETS + _clean(cached.get("presets")))),
            "looks": list(dict.fromkeys(FALLBACK_LOOKS + _clean(cached.get("looks")))),
        }
    return _lists


def color_presets() -> list[str]:
    return _load()["presets"]


def looks() -> list[str]:
    return _load()["looks"]


async def refresh(client) -> None:
    """Update the lists if they are older than a day. A failure is never an error."""
    global _lists, _last_attempt
    now = time.time()
    try:
        age = now - _cache_file().stat().st_mtime
    except OSError:
        age = MAX_AGE
    if 0 <= age < MAX_AGE or now - _last_attempt < 3600:
        return
    _last_attempt = now
    try:
        presets = await asyncio.wait_for(client.public_get("/presets"), 10)
        looks = await asyncio.wait_for(client.public_get("/looks"), 10)
        lists = {
            "presets": _neutral([(c, item["name"]) for c, items in presets["presets"].items() for item in items]),
            "looks": _neutral([(item["category"], item["name"]) for item in looks["looks"]]),
        }
        _cache_file().parent.mkdir(parents=True, exist_ok=True)
        temporary = _cache_file().with_suffix(".tmp")
        temporary.write_text(json.dumps(lists), encoding="utf-8")
        os.replace(temporary, _cache_file())
        _lists = None
    except (
        ShotMatchError, aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, LookupError, TypeError,
        AttributeError,
    ) as error:  # the built-in lists still work
        logging.debug("[ShotMatch] lists not refreshed: %s", type(error).__name__)
