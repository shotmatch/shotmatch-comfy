"""ShotMatch nodes for ComfyUI: film finish and colour match through the ShotMatch API."""

try:
    from comfy_api.latest import ComfyExtension as _ComfyExtension  # noqa: F401
except ImportError as error:
    raise ImportError(
        "The ShotMatch nodes need ComfyUI 0.4.0 or newer (V3 node schema). Please update ComfyUI."
    ) from error

from .shotmatch_nodes.nodes import comfy_entrypoint

WEB_DIRECTORY = "./web"  # the Settings > ShotMatch panel

try:
    from server import PromptServer as _PromptServer

    from .shotmatch_nodes import key_routes as _key_routes

    _key_routes.register(_PromptServer.instance.routes)
except (ImportError, AttributeError):
    pass  # no web server: the nodes still work with the key file or the environment variable

__all__ = ["comfy_entrypoint", "WEB_DIRECTORY"]
