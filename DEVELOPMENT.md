# Development notes

Not included in the published archive (see `.comfyignore`).

## Before publishing

1. Confirm the licence, and remove the "proposal" note in `README.md`.
2. Fill `PublisherId` and `Repository` in `pyproject.toml`. The publisher ID and the pack name `shotmatch` are permanent.
3. Try the pack in a real ComfyUI, with one real image per node. The tests use a mock server.
4. `comfy node publish` (Comfy CLI) asks for the registry key and publishes.

## Choices

- V3 node schema (`comfy_api.latest`): the ComfyUI docs say new node features will only come to V3.
- No input is named `seed`: ComfyUI adds an automatic change after each run to that name, and each run would be charged.
- Lens, film and format names are fixed lists taken from the OpenAPI file, because no list endpoint exists. `tests/openapi_subset.json` is the extract the tests check against; update both together.
- Preset names that are film titles or brands are left out of the menu (`catalog.py`).
- No video: clip endpoints need a paid plan, a long wait and a re-encode, which could not be tested without spending credits.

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
