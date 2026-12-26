"""ComfyUI tensors to files and back. IMAGE is [B,H,W,C], float, 0..1."""

import io
import logging

import numpy as np
import torch
from PIL import Image

from .errors import ShotMatchError

MAX_UPLOAD = 25 * 1000 * 1000  # API limit: 25 MB per picture


def split_alpha(images: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor | None]:
    """RGB for the API, plus the alpha channel kept here if there is one."""
    if images.ndim != 4 or images.shape[0] == 0 or images.shape[-1] not in (1, 3, 4):
        raise ShotMatchError(
            f"ShotMatch expects a batch of RGB or RGBA images, got a tensor of shape {tuple(images.shape)}."
        )
    if images.shape[-1] == 1:
        return images.expand(-1, -1, -1, 3), None
    if images.shape[-1] == 4:
        return images[..., :3], images[..., 3:]
    return images, None


def encode(image: torch.Tensor) -> tuple[bytes, str]:
    """One [H,W,3] image as an 8-bit PNG (or, only above 25 MB, a high quality JPEG)."""
    values = torch.nan_to_num(image.detach().to("cpu", torch.float32), nan=0.0, posinf=1.0, neginf=0.0)
    pixels = values.clamp(0, 1).mul(255).round().to(torch.uint8).contiguous().numpy()
    picture = Image.fromarray(pixels)
    buffer = io.BytesIO()
    picture.save(buffer, "PNG", compress_level=4)
    if buffer.tell() <= MAX_UPLOAD:
        return buffer.getvalue(), "image/png"
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=97, subsampling=0)
    if buffer.tell() <= MAX_UPLOAD:
        logging.warning("[ShotMatch] the PNG is over 25 MB, so this picture is sent as a JPEG (quality 97).")
        return buffer.getvalue(), "image/jpeg"
    raise ShotMatchError(
        f"This {picture.width}x{picture.height} image is over the 25 MB upload limit. Make it smaller first. "
        "It was not sent."
    )


def decode(data: bytes, height: int, width: int) -> torch.Tensor:
    """A result file as [H,W,3]. The size must be the size that was sent."""
    try:
        with Image.open(io.BytesIO(data)) as picture:
            size = picture.size
            pixels = np.asarray(picture.convert("RGB")) if size == (width, height) else None
    except Exception:
        raise ShotMatchError("The result from ShotMatch is not a readable image.") from None
    if pixels is None:
        raise ShotMatchError(
            f"ShotMatch returned a {size[0]}x{size[1]} image for a {width}x{height} image. "
            "The result was not used, because it would no longer line up with your masks."
        )
    return torch.from_numpy(pixels.astype(np.float32) / 255.0)
