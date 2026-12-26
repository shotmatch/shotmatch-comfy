import logging

import torch
from comfy_api.latest import ComfyAPI, ComfyExtension, io

from . import catalog, client as api, images as pictures
from .catalog import NONE
from .errors import ShotMatchError
from .key import load_api_key

SEED_MAX = 0xFFFFFFFF


def _check_cancel() -> None:
    from comfy.model_management import throw_exception_if_processing_interrupted

    throw_exception_if_processing_interrupted()


def _credit_limit_input():
    return io.Int.Input(
        "credit_limit", default=8, min=1, max=1000,
        tooltip="Safety stop. If the batch would cost more ShotMatch credits than this, nothing is sent.",
    )


def film_look_request(
    color_preset, other_preset_id, preset_intensity, grain, film, film_format, grain_intensity, push, grain_seed,
    glow, glow_intensity, lens, lens_intensity,
) -> tuple[str, dict, int]:
    """Endpoint, payload without the picture, and credits, for one image."""
    preset = other_preset_id.strip() or color_preset
    if preset != NONE and not catalog.PRESET_ID.fullmatch(preset):
        raise ShotMatchError(
            f"'{preset[:64]}' is not a preset id. Ids use small letters, digits and _ , for example golden_hour."
        )
    if preset_intensity <= 0:
        preset = NONE

    optics, film_effects = {}, {}
    if lens != NONE and lens_intensity > 0:
        optics["lens"] = {"enabled": True, "preset": lens, "intensity": lens_intensity}
    if glow != NONE and glow_intensity > 0:
        film_effects["bloom"] = {"enabled": True, "intensity": glow_intensity}
        if glow == "halation":
            film_effects["bloom"]["color_tint"] = "#ff3c0a"
    if grain != NONE and grain_intensity > 0:
        film_effects["noise"] = {
            "enabled": True, "engine": "emulsion", "film": film, "gate": film_format,
            "intensity": grain_intensity, "push": push, "seed": grain_seed,
        }

    if preset == NONE:
        effects = {**optics, **film_effects}
        return ("/film-effects/apply", {"effects": effects, "intensity": 1.0}, 1) if effects else ("", {}, 0)
    if not optics and not film_effects:
        return f"/presets/{preset}/apply", {"intensity": preset_intensity}, 1

    # Light goes through the lens first, then the colour, then the film.
    steps = []
    if optics:
        steps.append({"type": "effect", "enabled": True, "intensity": 1.0, "params": {"effects": optics}})
    steps.append({"type": "preset", "enabled": True, "intensity": preset_intensity, "params": {"preset_name": preset}})
    if film_effects:
        steps.append({"type": "effect", "enabled": True, "intensity": 1.0, "params": {"effects": film_effects}})
    return "/stacks/apply", {"steps": steps}, 2


async def _process(images, reference, requests, credit_limit) -> torch.Tensor:
    """Send each image of the batch. `requests` holds one (path, payload, credits) per image."""
    rgb, alpha = pictures.split_alpha(images)
    count, height, width = rgb.shape[:3]
    cost = sum(credits for _, _, credits in requests)
    if cost > credit_limit:
        raise ShotMatchError(
            f"This run would use {cost} ShotMatch credits for {count} image(s), and credit_limit is {credit_limit}. "
            "Nothing was sent. Raise credit_limit if you want this. Each image of a batch is paid separately, "
            "so do not send the frames of a video."
        )
    api_key = load_api_key()
    if reference is not None:
        reference = pictures.split_alpha(reference)[0]
        if reference.shape[0] not in (1, count):
            raise ShotMatchError(
                f"The reference has {reference.shape[0]} images and the batch has {count}. "
                "Use one reference, or one per image. Nothing was sent."
            )

    results, keys, uploaded = [], [], {}
    progress = ComfyAPI()
    async with api.Client(api_key, _check_cancel) as client:

        async def upload_once(file):
            if file not in uploaded:
                uploaded[file] = await client.upload(*file)
            return uploaded[file]

        await catalog.refresh(client)
        reference_file = None
        for index, (path, payload, _) in enumerate(requests):
            file = pictures.encode(rgb[index])
            if reference is not None and (reference_file is None or reference.shape[0] > 1):
                reference_file = pictures.encode(reference[index if reference.shape[0] > 1 else 0])
            key = api.job_key(api_key, path, payload, [file[0]] + ([reference_file[0]] if reference_file else []))

            async def make_payload():
                if reference_file is None:
                    return {**payload, "image_key": await upload_once(file)}
                return {
                    **payload,
                    "reference_key": await upload_once(reference_file),
                    "target_key": await upload_once(file),
                }

            data = await client.run(key, path, make_payload)
            try:
                results.append(pictures.decode(data, height, width))
            except ShotMatchError:
                api.JOBS.drop_result(key)
                raise
            keys.append(key)
            await progress.execution.set_progress(value=index + 1, max_value=count)

        balance = "" if client.credits_remaining is None else f", {client.credits_remaining} credits left"
        logging.info("[ShotMatch] %d image(s) done, %d paid call(s)%s", count, client.paid_calls, balance)

    # Delivered: from here ComfyUI's own cache keeps the result.
    for key in keys:
        api.JOBS.forget(key)
    output = torch.stack(results)
    if alpha is not None:
        output = torch.cat([output, alpha.detach().to(output.device, output.dtype)], dim=-1)
    return output


class ShotMatchFilmLook(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchFilmLook",
            display_name="ShotMatch Film Look (1-2 credits per image)",
            category="image/ShotMatch",
            description=(
                "Colour preset, film grain, halation or bloom, and vintage lens. The image is sent to the ShotMatch "
                "API. Cost per image: 1 credit for a colour preset alone, 1 credit for effects alone, "
                "2 credits for both. Everything off = free, the image is returned as is."
            ),
            inputs=[
                io.Image.Input("image", tooltip="Each image of the batch is processed and paid separately."),
                io.Combo.Input("color_preset", options=[NONE] + catalog.color_presets(), default=NONE,
                               tooltip="Colour look. Costs 1 credit, added to the effects credit if effects are on."),
                io.Float.Input("preset_intensity", default=0.8, min=0.0, max=1.0, step=0.05),
                io.Combo.Input("grain", options=[NONE, "emulsion"], default="emulsion",
                               tooltip="Emulsion: grain modelled per film type and film format."),
                io.Combo.Input("film", options=catalog.FILMS, default="tungsten_500",
                               tooltip="Film type used for the grain (sensitivity and balance)."),
                io.Combo.Input("film_format", options=catalog.FORMATS, default="super_35",
                               tooltip="A smaller format shows larger grain."),
                io.Float.Input("grain_intensity", default=0.15, min=0.0, max=1.0, step=0.01),
                io.Int.Input("push", default=0, min=0, max=3, tooltip="Push processing, in stops. Affects grain only."),
                # Not called "seed": ComfyUI would change it after every run, and every run would be charged.
                io.Int.Input("grain_seed", default=0, min=0, max=SEED_MAX,
                             tooltip="Grain pattern. Image N of a batch uses this value + N."),
                io.Combo.Input("glow", options=[NONE, "halation", "bloom"], default="halation",
                               tooltip="Halation: red-orange halo around bright areas. Bloom: neutral glow."),
                io.Float.Input("glow_intensity", default=0.3, min=0.0, max=1.0, step=0.05),
                io.Combo.Input("lens", options=[NONE] + catalog.LENSES, default=NONE,
                               tooltip="Vintage lens or filter. Some lenses bend the picture: masks may no longer fit."),
                io.Float.Input("lens_intensity", default=1.0, min=0.0, max=2.0, step=0.05),
                _credit_limit_input(),
                io.String.Input("other_preset_id", default="", optional=True,
                                tooltip="Optional id of any other ShotMatch preset. Replaces color_preset."),
            ],
            outputs=[io.Image.Output(display_name="image")],
        )

    @classmethod
    async def execute(
        cls, image, color_preset, preset_intensity, grain, film, film_format, grain_intensity, push, grain_seed,
        glow, glow_intensity, lens, lens_intensity, credit_limit, other_preset_id="",
    ) -> io.NodeOutput:
        requests = [
            film_look_request(
                color_preset, other_preset_id or "", preset_intensity, grain, film, film_format, grain_intensity, push,
                (grain_seed + index) & SEED_MAX, glow, glow_intensity, lens, lens_intensity,
            )
            for index in range(image.shape[0])
        ]
        if all(credits == 0 for _, _, credits in requests):
            return io.NodeOutput(image)
        return io.NodeOutput(await _process(image, None, requests, credit_limit))


class ShotMatchColorMatch(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchColorMatch",
            display_name="ShotMatch Color Match (1 credit per image)",
            category="image/ShotMatch",
            description=(
                "Give an image the colours of a reference image. Both are sent to the ShotMatch API. "
                "Cost: 1 credit per image of the batch; the reference is free."
            ),
            inputs=[
                io.Image.Input("image", tooltip="Each image of the batch is processed and paid separately."),
                io.Image.Input("reference", tooltip="One reference for the whole batch, or one per image."),
                io.Combo.Input("method", options=catalog.METHODS, default="natural"),
                io.Float.Input("intensity", default=0.8, min=0.0, max=1.0, step=0.05),
                _credit_limit_input(),
            ],
            outputs=[io.Image.Output(display_name="image")],
        )

    @classmethod
    async def execute(cls, image, reference, method, intensity, credit_limit) -> io.NodeOutput:
        if intensity <= 0:
            return io.NodeOutput(image)
        # Fixed seed: the same inputs give the same result.
        request = ("/match", {"method": method, "params": {"intensity": intensity, "seed": 0}}, 1)
        return io.NodeOutput(await _process(image, reference, [request] * image.shape[0], credit_limit))


class ShotMatchExtension(ComfyExtension):
    async def get_node_list(self) -> list[type[io.ComfyNode]]:
        return [ShotMatchFilmLook, ShotMatchColorMatch]


async def comfy_entrypoint() -> ShotMatchExtension:
    return ShotMatchExtension()
