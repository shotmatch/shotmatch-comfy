"""Nodes that call the API and use credits."""

import asyncio
import logging
import math
import uuid
from dataclasses import dataclass
from pathlib import Path

import folder_paths
import torch
from comfy_api.latest import ComfyAPI, InputImpl, Types, io

from . import catalog, client as api, images as pictures, stack as stacks
from .errors import ShotMatchError
from .key import load_api_key
from .settings_nodes import StackType

RENDER = "render"
COST_ONLY = "show cost only"
MAX_CLIP_SECONDS = 90
MAX_CLIP_BYTES = 1000 * 1000 * 1000
CLIP_TIMEOUT = 3600.0
CLIP_RATES = {"pro": 1, "perfect": 2}  # credits per second, in HD
FRAMES_PER_CREDIT = 6  # in 4K, where "perfect" adds its extra credit per second
HD_LONG_EDGE = 2112  # above this long side, a clip is 4K
PLANS_IN_4K = ("business", "studio")  # the other plans render in 1080p, at the HD price


def _check_cancel() -> None:
    from comfy.model_management import throw_exception_if_processing_interrupted

    throw_exception_if_processing_interrupted()


def _show(cls, text: str) -> str:
    """Text on the node while the job runs, and in the console. Also given by the info output."""
    from server import PromptServer

    logging.info("[ShotMatch] %s", text)
    PromptServer.instance.send_progress_text(text, cls.hidden.unique_id)
    return text


def _credits(number: int) -> str:
    return f"{number} credit" + ("" if number == 1 else "s")


def _credit_limit(default: int):
    return io.Int.Input(
        "credit_limit", default=default, min=1, max=2000,
        tooltip="Safety stop. If the run would cost more ShotMatch credits than this, nothing is sent.",
    )


def _mode():
    return io.Combo.Input("mode", options=[RENDER, COST_ONLY], default=RENDER,
                          tooltip="Show cost only: writes the price on the node, sends nothing, changes nothing.")


def _image_input():
    return io.Image.Input("image", tooltip="Each image of a batch is processed and paid separately.")


def _info_output():
    return io.String.Output(display_name="info", tooltip="Price and result. Connect it to Preview as Text to keep it.")


def _check_limit(cost: int, credit_limit: int, what: str) -> None:
    if cost > credit_limit:
        raise ShotMatchError(
            f"This run would use {cost} ShotMatch credits for {what}, and credit_limit is {credit_limit}. "
            "Nothing was sent. Raise credit_limit if you want this."
        )


async def _process(cls, images, requests, credit_limit, references=()) -> tuple[torch.Tensor, str]:
    """Send each image of the batch. `requests` holds one (path, payload, credits) per image."""
    rgb, alpha = pictures.split_alpha(images)
    count, height, width = rgb.shape[:3]
    cost = sum(credits for _, _, credits in requests)
    _check_limit(cost, credit_limit, f"{count} image(s)")
    api_key = load_api_key()
    references = [pictures.split_alpha(reference)[0] for reference in references]
    for reference in references:
        if reference.shape[0] not in (1, count):
            raise ShotMatchError(
                f"A reference has {reference.shape[0]} images and the batch has {count}. "
                "Use one reference image, or one per image of the batch. Nothing was sent."
            )

    results, keys, uploaded = [], [], {}
    progress = ComfyAPI()
    _show(cls, f"{_credits(cost)} for {count} image(s)")
    async with api.Client(api_key, _check_cancel) as client:

        async def upload(file):
            if file not in uploaded:
                uploaded[file] = await client.upload(*file)
            return uploaded[file]

        await catalog.refresh(client)
        shared = [pictures.encode(r[0]) if r.shape[0] == 1 else None for r in references]
        for index, (path, payload, _) in enumerate(requests):
            file = pictures.encode(rgb[index])
            reference_files = [
                same or pictures.encode(reference[index]) for same, reference in zip(shared, references)
            ]
            key = api.job_key(api_key, path, payload, [file[0], *(r[0] for r in reference_files)])

            async def make_payload():
                if not reference_files:
                    return {**payload, "image_key": await upload(file)}
                reference_keys = [await upload(r) for r in reference_files]
                one = path == "/match"
                return {
                    **payload,
                    "reference_key" if one else "reference_keys": reference_keys[0] if one else reference_keys,
                    "target_key": await upload(file),
                }

            data = await client.run(key, path, make_payload)
            try:
                results.append(pictures.decode(data, height, width))
            except ShotMatchError:
                api.JOBS.drop_result(key)
                raise
            keys.append(key)
            await progress.execution.set_progress(value=index + 1, max_value=count)

        info = _show(cls, _summary(f"{count} image(s) done", cost, client))

    # Delivered: from here ComfyUI's own cache keeps the result.
    for key in keys:
        api.JOBS.forget(key)
    output = torch.stack(results)
    if alpha is not None:
        output = torch.cat([output, alpha.detach().to(output.device, output.dtype)], dim=-1)
    return output, info


def _summary(done: str, cost: int, client: api.Client) -> str:
    price = _credits(cost) if client.paid_calls else "collected, no new charge"
    left = "" if client.credits_remaining is None else f", {client.credits_remaining} left"
    return f"{done}: {price}{left}"


class ShotMatchRender(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchRender",
            display_name="ShotMatch Render (1-2 credits per image)",
            category="ShotMatch/Render",
            description=(
                "Applies the whole chain of settings in one ShotMatch call, always in the engine's order. "
                "Per image: 1 credit for effects alone (Grain, Halation or Bloom, Lens, Vignette, Chromatic "
                "Aberration, Scratches & Dust) or a Look alone, 2 credits for anything else. Empty chain: nothing is sent."
            ),
            inputs=[
                _image_input(),
                StackType.Input("stack", optional=True, tooltip="Chain of ShotMatch settings nodes."),
                _mode(),
                _credit_limit(8),
            ],
            outputs=[io.Image.Output(display_name="image"), _info_output()],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, image, mode, credit_limit, stack=None) -> io.NodeOutput:
        requests = [stacks.image_request(stack, index) for index in range(image.shape[0])]
        cost = sum(credits for _, _, credits in requests)
        if mode == COST_ONLY or cost == 0:
            return io.NodeOutput(
                image, _show(cls, f"{_credits(cost)} for {image.shape[0]} image(s): {stacks.describe(stack)}")
            )
        return io.NodeOutput(*await _process(cls, image, requests, credit_limit))


class ShotMatchOneClickLook(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchOneClickLook",
            display_name="ShotMatch One-Click Look (1 credit per image)",
            category="ShotMatch/Render",
            description=(
                "A complete ready-made look: colour, grain, glow and vignette together. "
                "The quickest way to start. For your own mix, chain settings nodes into ShotMatch Render."
            ),
            inputs=[
                _image_input(),
                io.Combo.Input("look", options=catalog.looks(), default="35mm"),
                io.Float.Input("color_strength", default=0.8, min=0.0, max=1.0, step=0.05),
                io.Float.Input("effects_strength", default=0.8, min=0.0, max=1.0, step=0.05,
                               tooltip="Grain, glow and vignette of the look."),
                _credit_limit(8),
            ],
            outputs=[io.Image.Output(display_name="image")],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, image, look, color_strength, effects_strength, credit_limit) -> io.NodeOutput:
        if color_strength <= 0 and effects_strength <= 0:
            return io.NodeOutput(image)
        payload = {"color_intensity": color_strength, "effects_intensity": effects_strength, "intensity": 1.0}
        requests = [(f"/looks/{look}/apply", payload, 1)] * image.shape[0]
        output, _ = await _process(cls, image, requests, credit_limit)
        return io.NodeOutput(output)


class ShotMatchColorMatch(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchColorMatch",
            display_name="ShotMatch Color Match (1 credit per image)",
            category="ShotMatch/Color",
            description="Gives an image the colours of 1 to 4 reference images. The references cost nothing more.",
            inputs=[
                _image_input(),
                io.Image.Input("reference", tooltip="One image for the whole batch, or one per image."),
                io.Combo.Input("method", options=catalog.METHODS, default="natural"),
                io.Float.Input("strength", default=0.7, min=0.0, max=1.0, step=0.05),
                io.Combo.Input("blend", options=catalog.BLENDS, default="uniform",
                               tooltip="With several references: average them, or spread them across the picture."),
                _credit_limit(8),
                *(io.Image.Input(f"reference_{n}", optional=True) for n in (2, 3, 4)),
            ],
            outputs=[io.Image.Output(display_name="image")],
            hidden=[io.Hidden.unique_id],
        )

    @classmethod
    async def execute(
        cls, image, reference, method, strength, blend, credit_limit,
        reference_2=None, reference_3=None, reference_4=None,
    ) -> io.NodeOutput:
        if strength <= 0:
            return io.NodeOutput(image)
        references = [r for r in (reference, reference_2, reference_3, reference_4) if r is not None]
        # Fixed seed: the same inputs give the same result.
        if len(references) == 1:
            request = ("/match", {"method": method, "params": {"intensity": strength, "seed": 0}}, 1)
        else:
            request = ("/match/multi", {
                "method": method, "blend_mode": blend, "intensity": strength,
                "params": {"intensity": strength, "seed": 0},
            }, 1)
        output, _ = await _process(cls, image, [request] * image.shape[0], credit_limit, references)
        return io.NodeOutput(output)


class ShotMatchExportLUT(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchExportLUT",
            display_name="ShotMatch Export LUT (2 credits, paid plan)",
            category="ShotMatch/Color",
            description=(
                "Compares an image before and after a colour change and saves the difference as a .cube LUT in the "
                "ComfyUI output folder. Use a colour-only result: a LUT cannot hold grain, glow or lens effects."
            ),
            inputs=[
                io.Image.Input("before", tooltip="One image, before the colour change."),
                io.Image.Input("after", tooltip="The same image, after the colour change."),
                io.String.Input("filename_prefix", default="ShotMatch/look"),
            ],
            outputs=[io.String.Output(display_name="file")],
            hidden=[io.Hidden.unique_id],
            is_output_node=True,
        )

    @classmethod
    async def execute(cls, before, after, filename_prefix) -> io.NodeOutput:
        before, after = pictures.split_alpha(before)[0], pictures.split_alpha(after)[0]
        if before.shape[0] != 1 or before.shape != after.shape:
            raise ShotMatchError(
                "Export LUT needs one image before and the same image after, at the same size. Nothing was sent."
            )
        api_key = load_api_key()
        # Checked first: ComfyUI refuses a path outside its output folder.
        folder, name, counter, _, _ = folder_paths.get_save_image_path(
            filename_prefix, folder_paths.get_output_directory()
        )
        files = [pictures.encode(before[0]), pictures.encode(after[0])]
        path, payload = "/lut/export/before-after", {"title": "ShotMatch look"}
        key = api.job_key(api_key, path, payload, [data for data, _ in files])
        _show(cls, _credits(2))
        async with api.Client(api_key, _check_cancel) as client:

            async def make_payload():
                return {**payload, "before_key": await client.upload(*files[0]),
                        "after_key": await client.upload(*files[1])}

            lut = await client.run_text(key, path, make_payload, must_contain=b"LUT_3D_SIZE")
            target = Path(folder) / f"{name}_{counter:05}_.cube"
            target.write_bytes(lut)
            api.JOBS.forget(key)
            _show(cls, _summary(f"Saved {target.name}", 2, client))
        return io.NodeOutput(str(target))


class ShotMatchRenderClip(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="ShotMatchRenderClip",
            display_name="ShotMatch Render Clip (HD: 1-2 credits per second)",
            category="ShotMatch/Render",
            description=(
                "Applies the chain of settings to a clip, with grain, dust and flicker that move from frame to frame. "
                "Needs a paid ShotMatch plan. Up to 90 seconds. In HD, per started second: 1 credit in pro "
                "quality, 2 in perfect. In 4K: 1 credit for every 6 frames, plus 1 per second in perfect. A render can take many minutes."
            ),
            inputs=[
                io.Video.Input("video"),
                StackType.Input("stack", tooltip="Chain of ShotMatch settings nodes."),
                io.Combo.Input("quality", options=list(CLIP_RATES), default="pro"),
                _mode(),
                _credit_limit(15),
            ],
            outputs=[io.Video.Output(display_name="video"), _info_output()],
            hidden=[io.Hidden.unique_id],
            is_experimental=True,
        )

    @classmethod
    async def execute(cls, video, stack, quality, mode, credit_limit) -> io.NodeOutput:
        path, payload = stacks.clip_request(stack)
        payload["quality"] = quality
        price = await asyncio.to_thread(_clip_price, video, quality)
        if mode == COST_ONLY:
            return io.NodeOutput(video, _show(cls, f"{price}: {stacks.describe(stack, clip=True)}"))
        _check_limit(price.hd, credit_limit, price.length)
        api_key = load_api_key()

        folder = Path(folder_paths.get_temp_directory())
        folder.mkdir(parents=True, exist_ok=True)
        name = f"shotmatch_{uuid.uuid4().hex}"
        source, partial, result = folder / f"{name}_in.mp4", folder / f"{name}.part", folder / f"{name}.mp4"
        try:
            # ComfyUI copies the streams of an MP4 as they are, and encodes anything else.
            # Its files may hold the whole workflow: those fields are emptied before the upload.
            await asyncio.to_thread(
                video.save_to, str(source), format=Types.VideoContainer.MP4,
                metadata={"prompt": "", "workflow": "", "comment": ""},
            )
            size = source.stat().st_size
            if size > MAX_CLIP_BYTES:
                raise ShotMatchError(f"This clip is {size / 1e9:.1f} GB. The limit is 1 GB. Nothing was sent.")
            price = await asyncio.to_thread(_clip_price, InputImpl.VideoFromFile(str(source)), quality)
            _check_limit(price.hd, credit_limit, price.length)
            payload["duration"] = round(price.seconds, 3)
            _show(cls, str(price))

            digest = await asyncio.to_thread(api.file_digest, source)
            key = api.job_key(api_key, path, payload, [digest])
            async with api.Client(api_key, _check_cancel) as client:

                async def make_payload():
                    # Only a plan that renders in 4K pays the 4K price: ask before a long upload.
                    if price.four_k > credit_limit and await client.plan() in PLANS_IN_4K:
                        _check_limit(price.four_k, credit_limit, f"{price.length} in 4K")
                    # ShotMatch reads the file itself: above this price, it refuses and takes nothing.
                    # Not part of the job key: a new limit still finds a job already paid.
                    return {**payload, "video_key": await client.upload_clip(source), "max_credits": credit_limit}

                await client.run_to_file(key, path, make_payload, partial, CLIP_TIMEOUT)
                partial.replace(result)
                api.JOBS.forget(key)
                info = _show(cls, _summary("Clip done", client.credits_required or price.four_k or price.hd, client))
        finally:
            source.unlink(missing_ok=True)
            partial.unlink(missing_ok=True)
        return io.NodeOutput(InputImpl.VideoFromFile(str(result)), info)


@dataclass(frozen=True)
class ClipPrice:
    seconds: float
    hd: int
    four_k: int  # 0 when the clip is not 4K

    @property
    def length(self) -> str:
        return f"{self.seconds:.1f} seconds"

    def __str__(self) -> str:
        if self.four_k:
            return (f"About {_credits(self.four_k)} for {self.seconds:.1f} s in 4K "
                    f"({self.hd} if your plan renders in 1080p)")
        return f"About {_credits(self.hd)} for {self.seconds:.1f} s"


def _clip_price(video, quality: str) -> ClipPrice:
    """An estimate. ShotMatch decides the price on the file, and never takes more than credit_limit."""
    seconds = video.get_duration()
    if not 0.1 <= seconds <= MAX_CLIP_SECONDS:
        raise ShotMatchError(
            f"This clip lasts {seconds:.1f} seconds. ShotMatch takes clips up to {MAX_CLIP_SECONDS} seconds. "
            "Nothing was sent."
        )
    started = math.ceil(round(seconds, 3))
    four_k = 0
    if max(video.get_dimensions()) > HD_LONG_EDGE:
        frames = round(seconds * float(video.get_frame_rate()))
        four_k = math.ceil(max(frames, 1) / FRAMES_PER_CREDIT) + started * (CLIP_RATES[quality] - 1)
    return ClipPrice(seconds, started * CLIP_RATES[quality], four_k)


NODES = [ShotMatchRender, ShotMatchOneClickLook, ShotMatchRenderClip, ShotMatchColorMatch, ShotMatchExportLUT]
