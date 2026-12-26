"""Settings nodes: they only hold choices, nothing is sent. They chain through the `stack` connection."""

from comfy_api.latest import io

from . import catalog, stack as stacks
from .errors import ShotMatchError

StackType = io.Custom("SHOTMATCH_STACK")
CATEGORY = "ShotMatch/Settings"
WHO_PAYS = " This node only holds your choices. The credits are used by Render."


def _schema(node_id: str, name: str, description: str, inputs: list) -> io.Schema:
    return io.Schema(
        node_id=node_id,
        display_name=f"ShotMatch {name}",
        category=CATEGORY,
        description=description + WHO_PAYS,
        inputs=[
            StackType.Input("stack", optional=True, tooltip="Settings from another ShotMatch node, if any."),
            *inputs,
        ],
        outputs=[StackType.Output(display_name="stack")],
    )


def _unit(name: str, default: float, tooltip: str | None = None, high: float = 1.0, low: float = 0.0):
    return io.Float.Input(name, default=default, min=low, max=high, step=0.01, tooltip=tooltip)


def _seed(name: str, tooltip: str):
    # Never named "seed": ComfyUI would change it after each run, and each run would be charged.
    return io.Int.Input(name, default=0, min=0, max=stacks.SEED_MAX, tooltip=tooltip)


def _out(stack, kind: str, **settings) -> io.NodeOutput:
    return io.NodeOutput(stacks.add(stack, kind, settings))


ADJUST_DEFAULTS = {
    "temperature": 5.0, "tint": 0.0, "contrast": 12.0, "highlights": -12.0, "shadows": 8.0, "whites": 0.0,
    "blacks": 0.0, "texture": 0.0, "clarity": 0.0, "dehaze": 0.0, "vibrance": 8.0, "saturation": 0.0,
}
ADJUST_TIPS = {
    "temperature": "Cooler to warmer.", "tint": "Greener to more magenta.",
    "texture": "Fine detail.", "clarity": "Local contrast.", "vibrance": "Boosts muted colours first.",
}


class ShotMatchAdjust(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchAdjust", "Adjust", "Exposure, contrast, tone and colour.",
            [
                io.Float.Input("exposure", default=0.0, min=-5.0, max=5.0, step=0.05, tooltip="In stops."),
                *(
                    io.Float.Input(name, default=value, min=-100.0, max=100.0, step=1.0, tooltip=ADJUST_TIPS.get(name))
                    for name, value in ADJUST_DEFAULTS.items()
                ),
                _unit("strength", 1.0, "Blend with the original."),
            ],
        )

    @classmethod
    def execute(cls, strength, stack=None, **settings) -> io.NodeOutput:
        return _out(stack, "adjust", settings=settings, strength=strength)


class ShotMatchLook(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchLook", "Look / Film Stock", "A colour look or film stock emulation.",
            [
                io.Combo.Input("preset", options=catalog.color_presets(), default="teal_orange"),
                _unit("strength", 0.7),
                io.String.Input("other_preset_id", default="", optional=True,
                                tooltip="Id of any other ShotMatch preset, film stocks included. Replaces preset."),
            ],
        )

    @classmethod
    def execute(cls, preset, strength, other_preset_id="", stack=None) -> io.NodeOutput:
        preset = (other_preset_id or "").strip() or preset
        if not catalog.PRESET_ID.fullmatch(preset):
            raise ShotMatchError(
                f"'{preset[:64]}' is not a preset id. Ids use small letters, digits and _ , for example golden_hour."
            )
        return _out(stack, "look", preset=preset, strength=strength)


class ShotMatchPrintPaper(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchPrintPaper", "Print Paper", "The photo paper or cinema print the picture ends up on.",
            [
                io.Combo.Input("paper", options=list(catalog.PAPERS), default="cinema_print",
                               tooltip="Photo papers are softer, cinema prints have deeper blacks."),
                _unit("strength", 1.0, "1 = the whole print."),
            ],
        )

    @classmethod
    def execute(cls, paper, strength, stack=None) -> io.NodeOutput:
        return _out(stack, "paper", paper=catalog.PAPERS[paper], strength=strength)


class ShotMatchGrain(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchGrain", "Grain", "Emulsion film grain, modelled by film type and format.",
            [
                io.Combo.Input("film", options=catalog.FILMS, default="tungsten_500",
                               tooltip="Sensitivity and balance of the film."),
                io.Combo.Input("format", options=catalog.FORMATS, default="super_35",
                               tooltip="A smaller format shows larger grain."),
                _unit("amount", 0.24),
                io.Int.Input("push", default=0, min=0, max=3, tooltip="Push processing in stops. Affects grain only."),
                _unit("film_resolution", 0.8, "1 = the picture is not softened."),
                _seed("grain_seed", "Grain pattern. Image N of a batch uses this value + N."),
            ],
        )

    @classmethod
    def execute(cls, film, format, amount, push, film_resolution, grain_seed, stack=None) -> io.NodeOutput:
        return _out(stack, "grain", engine="emulsion", film=film, gate=format, intensity=amount, push=push,
                    resolution=film_resolution, seed=grain_seed)


def _glow_inputs(amount: float, radius: float, threshold: float) -> list:
    return [
        _unit("amount", amount),
        _unit("radius", radius, "Size of the glow.", high=0.2, low=0.01),
        _unit("threshold", threshold, "How bright an area must be to glow."),
    ]


class ShotMatchHalation(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema("ShotMatchHalation", "Halation", "Red-orange halo around bright areas, as on film.",
                       _glow_inputs(0.25, 0.04, 0.65))

    @classmethod
    def execute(cls, amount, radius, threshold, stack=None) -> io.NodeOutput:
        return _out(stack, "halation", intensity=amount, radius=radius, threshold=threshold, color_tint="#ff3c0a")


class ShotMatchBloom(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema("ShotMatchBloom", "Bloom", "Neutral glow around bright areas.", _glow_inputs(0.2, 0.05, 0.7))

    @classmethod
    def execute(cls, amount, radius, threshold, stack=None) -> io.NodeOutput:
        return _out(stack, "bloom", intensity=amount, radius=radius, threshold=threshold)


class ShotMatchLens(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchLens", "Lens", "Vintage lens or filter. Some bend the picture, so older masks may not fit.",
            [
                io.Combo.Input("lens", options=catalog.LENSES, default="vintage_prime"),
                _unit("strength", 0.8, "Above 1 goes past the natural look.", high=2.0),
            ],
        )

    @classmethod
    def execute(cls, lens, strength, stack=None) -> io.NodeOutput:
        return _out(stack, "lens", preset=lens, intensity=strength)


class ShotMatchVignette(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchVignette", "Vignette", "Darker edges.",
            [
                _unit("amount", 0.25),
                _unit("radius", 0.75, "Where the darkening starts.", low=0.3),
                _unit("softness", 0.5, low=0.1),
            ],
        )

    @classmethod
    def execute(cls, amount, radius, softness, stack=None) -> io.NodeOutput:
        return _out(stack, "vignette", intensity=amount, radius=radius, softness=softness)


class ShotMatchChromaticAberration(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchChromaticAberration", "Chromatic Aberration", "Colour fringes towards the edges.",
            [_unit("amount", 0.2), _unit("shift", 1.0, "Distance between red and blue.", high=3.0)],
        )

    @classmethod
    def execute(cls, amount, shift, stack=None) -> io.NodeOutput:
        return _out(stack, "chromatic_aberration", intensity=amount, red_shift=shift, blue_shift=-shift)


class ShotMatchScratchesDust(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        from_era = "-1 = the value of the era."
        return _schema(
            "ShotMatchScratchesDust", "Scratches & Dust", "Dust, hairs and scratches of an old print.",
            [
                io.Combo.Input("era", options=catalog.ERAS, default="film_16mm"),
                _unit("amount", 0.4),
                _unit("dust", -1.0, from_era, low=-1.0),
                _unit("hairs", -1.0, from_era, low=-1.0),
                _unit("scratches", -1.0, from_era, low=-1.0),
                _seed("damage_seed", "Pattern of the marks. Image N of a batch uses this value + N."),
            ],
        )

    @classmethod
    def execute(cls, era, amount, dust, hairs, scratches, damage_seed, stack=None) -> io.NodeOutput:
        chosen = {name: value for name, value in (("dust", dust), ("hairs", hairs), ("scratches", scratches))
                  if value >= 0}
        return _out(stack, "scratch_dust", preset=era, intensity=amount, hair_style="film", seed=damage_seed, **chosen)


class ShotMatchVHS(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchVHS", "VHS / MiniDV", "Tape and camcorder look, applied last.",
            [
                io.Combo.Input("preset", options=catalog.TAPES, default="vhs_clean"),
                _unit("strength", 0.8, "Blend with the picture before the tape."),
            ],
        )

    @classmethod
    def execute(cls, preset, strength, stack=None) -> io.NodeOutput:
        return _out(stack, "vhs", preset=preset, strength=strength)


class ShotMatchFlicker(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return _schema(
            "ShotMatchFlicker", "Flicker (clips only)",
            "Exposure flicker and gate weave of an old projector. Used by Render Clip, ignored on images.",
            [
                io.Combo.Input("era", options=catalog.ERAS, default="film_16mm"),
                _unit("amount", 0.5),
                _seed("flicker_seed", "Pattern of the flicker."),
            ],
        )

    @classmethod
    def execute(cls, era, amount, flicker_seed, stack=None) -> io.NodeOutput:
        return _out(stack, "flicker", preset=era, intensity=amount, seed=flicker_seed)


NODES = [
    ShotMatchAdjust, ShotMatchLook, ShotMatchPrintPaper, ShotMatchGrain, ShotMatchHalation, ShotMatchBloom,
    ShotMatchLens, ShotMatchVignette, ShotMatchChromaticAberration, ShotMatchScratchesDust, ShotMatchVHS,
    ShotMatchFlicker,
]
