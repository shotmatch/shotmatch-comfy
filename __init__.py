"""ShotMatch nodes for ComfyUI: film finish and colour match through the ShotMatch API."""

try:
    from comfy_api.latest import ComfyExtension as _ComfyExtension  # noqa: F401
except ImportError as error:
    raise ImportError(
        "The ShotMatch nodes need ComfyUI 0.4.0 or newer (V3 node schema). Please update ComfyUI."
    ) from error

from .shotmatch_nodes.nodes import comfy_entrypoint

__all__ = ["comfy_entrypoint"]
