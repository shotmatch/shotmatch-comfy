"""The settings chain, and how it becomes one API call.

A stack is a tuple of (kind, settings) pairs. Settings nodes only add a pair; nothing is sent.
To support a new part of the API: add its kind to ORDER and its translation to `_steps`.
"""

import logging

from .errors import ShotMatchError

# The order the ShotMatch engine uses: light through the lens, colour, film, then tape.
# It does not depend on the order of the nodes.
ORDER = (
    "lens", "adjust", "look", "paper", "bloom", "halation", "chromatic_aberration", "vignette",
    "scratch_dust", "flicker", "grain", "vhs",
)
LABELS = {
    "lens": "Lens", "adjust": "Adjust", "look": "Look", "paper": "Print Paper", "bloom": "Bloom",
    "halation": "Halation",
    "chromatic_aberration": "Chromatic Aberration", "vignette": "Vignette", "scratch_dust": "Scratches & Dust",
    "flicker": "Flicker", "grain": "Grain", "vhs": "VHS",
}
# Name of each effect in the API. Bloom and halation share one block, so using both takes two steps.
EFFECT_BLOCKS = {
    "lens": "lens", "bloom": "bloom", "halation": "bloom", "chromatic_aberration": "chromatic_aberration",
    "vignette": "vignette", "scratch_dust": "scratch_dust", "flicker": "flicker", "grain": "noise",
}
SEED_MAX = 0xFFFFFFFF

Stack = tuple


def add(stack: Stack | None, kind: str, settings: dict) -> Stack:
    """A new stack with these settings. The same kind again replaces the earlier one."""
    stack = stack or ()
    if any(k == kind for k, _ in stack):
        logging.warning("[ShotMatch] %s is in the chain twice: the last one is used.", LABELS[kind])
    return (*((k, s) for k, s in stack if k != kind), (kind, settings))


def _is_active(kind: str, settings: dict, clip: bool) -> bool:
    if kind == "flicker" and not clip:
        return False  # a still has no flicker, only a change of exposure
    if kind == "adjust":
        return settings["strength"] > 0 and any(settings["settings"].values())
    if kind in ("look", "paper", "vhs"):
        return settings["strength"] > 0
    return settings["intensity"] > 0


def active(stack: Stack | None, clip: bool = False) -> list[tuple[str, dict]]:
    """The settings that change something, in processing order."""
    kept = [(k, s) for k, s in stack or () if _is_active(k, s, clip)]
    return sorted(kept, key=lambda item: ORDER.index(item[0]))


def describe(stack: Stack | None, clip: bool = False) -> str:
    return " > ".join(LABELS[kind] for kind, _ in active(stack, clip)) or "nothing to apply"


def _effect(kind: str, settings: dict, index: int, clip: bool) -> dict:
    block = {"enabled": True, **settings}
    if clip and kind == "grain":
        block.pop("seed")  # a clip has its own grain_seed, which changes on each frame
    elif not clip and "seed" in block:
        block["seed"] = (block["seed"] + index) & SEED_MAX
    return block


def _step(kind: str, params: dict, strength: float = 1.0) -> dict:
    return {"type": kind, "enabled": True, "intensity": strength, "params": params}


def _steps(items, index: int, clip: bool) -> list[dict]:
    steps = []
    for kind, settings in items:
        if kind == "adjust":
            steps.append(_step("adjust", {"settings": settings["settings"]}, settings["strength"]))
        elif kind == "look":
            steps.append(_step("preset", {"preset_name": settings["preset"]}, settings["strength"]))
        elif kind == "paper":
            steps.append(_step("paper", {"paper": settings["paper"]}, settings["strength"]))
        elif kind == "vhs":
            engine = "ntsc" if settings["preset"].startswith("vhs_") else "camera"
            steps.append(_step(engine, {"preset": settings["preset"]}, settings["strength"]))
        else:
            block = _effect(kind, settings, index, clip)
            last = steps[-1] if steps else None
            # Effects that follow each other go in one step. The lens stays alone and first.
            if last and last["type"] == "effect" and "lens" not in last["params"]["effects"] \
                    and EFFECT_BLOCKS[kind] not in last["params"]["effects"]:
                last["params"]["effects"][EFFECT_BLOCKS[kind]] = block
            else:
                steps.append(_step("effect", {"effects": {EFFECT_BLOCKS[kind]: block}}))
    return steps


def image_request(stack: Stack | None, index: int = 0) -> tuple[str, dict, int]:
    """Endpoint, payload without the picture, and credits: the cheapest single call for one image."""
    items = active(stack)
    kinds = [kind for kind, _ in items]
    if not items:
        return "", {}, 0
    if kinds == ["look"]:
        look = items[0][1]
        return f"/presets/{look['preset']}/apply", {"intensity": look["strength"]}, 1
    if set(kinds) <= set(EFFECT_BLOCKS) and not {"bloom", "halation"} <= set(kinds):
        effects = {EFFECT_BLOCKS[kind]: _effect(kind, settings, index, False) for kind, settings in items}
        return "/film-effects/apply", {"effects": effects, "intensity": 1.0}, 1
    return "/stacks/apply", {"steps": _steps(items, index, False)}, 2


def clip_request(stack: Stack | None) -> tuple[str, dict]:
    """Endpoint and payload without the clip. The price depends on the duration only."""
    items = active(stack, clip=True)
    if not items:
        raise ShotMatchError("The ShotMatch stack is empty, so there is nothing to apply. Nothing was sent.")
    payload = {"steps": _steps(items, 0, True)}
    grain = dict(items).get("grain")
    if grain:
        payload["grain_seed"] = grain["seed"]
    return "/stacks/apply-video", payload
