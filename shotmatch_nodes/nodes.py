from comfy_api.latest import ComfyExtension, io

from . import render_nodes, settings_nodes


class ShotMatchExtension(ComfyExtension):
    async def get_node_list(self) -> list[type[io.ComfyNode]]:
        return [*settings_nodes.NODES, *render_nodes.NODES]


async def comfy_entrypoint() -> ShotMatchExtension:
    return ShotMatchExtension()
