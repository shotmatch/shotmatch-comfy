# Development notes

Not included in the published archive (see `.comfyignore`).

## Release

Run the tests, change `version` in `pyproject.toml` and `CHANGELOG.md`, then `comfy node publish` (Comfy CLI).

## Choices

- V3 node schema (`comfy_api.latest`): the ComfyUI docs say new node features will only come to V3.
- No input is named `seed`: ComfyUI adds an automatic change after each run to that name, and each run would be charged.
- Lens, film and format names are fixed lists taken from the OpenAPI file, because no list endpoint exists. `tests/openapi_subset.json` is the extract the tests check against; update both together.
- Preset names that are film titles or brands are left out of the menus (`catalog.py`).
- `stack.py` turns the chain into the cheapest single call. To add a part of the API: add its kind to `ORDER` and `LABELS`, translate it (an effect only needs a line in `EFFECT_BLOCKS`), then add a settings node.
- Node ids, input names and their order are permanent once published: saved workflows depend on them. Add new inputs at the end.
- Bloom and halation share one block in the API. Using both needs two steps, so the stack endpoint and 2 credits.
- For clips, the grain seed goes in `grain_seed`, which the API changes on each frame, and not in the grain block.
- Left out: the features that call an outside AI provider.
- Print Paper follows the contract of the next API version (`paper` step). Until it is live the API answers 400 and the node says so. Do not publish the pack before that.

## Sources, read on 2026-12-26

- https://docs.comfy.org/registry/publishing
- https://docs.comfy.org/registry/specifications
- https://docs.comfy.org/registry/standards
- https://docs.comfy.org/custom-nodes/v3_migration
- https://docs.comfy.org/custom-nodes/workflow_templates
- https://docs.comfy.org/custom-nodes/backend/images_and_masks
- https://shotmatch.io/docs/api
- https://shotmatch.io/docs/openapi.json
- https://shotmatch.io/llms-full.txt
- https://shotmatch.io/api/v1/styles, /presets, /looks
