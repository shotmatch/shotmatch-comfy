# ShotMatch nodes for ComfyUI

Give your generated images a film finish: colour presets, film grain, halation, bloom, vintage lenses, and colour match to a reference image.

The nodes send your image to the [ShotMatch](https://shotmatch.io) API and return the processed image. Nothing runs on your GPU. The processing is image maths, not a generative model: the content of your picture is not redrawn.

**You need a ShotMatch account and API key, and each image uses credits.**

## Install

You need ComfyUI 0.4.0 or newer.

- **ComfyUI-Manager:** search for "ShotMatch" (once the pack is on the registry).
- **By hand:** put this folder in `ComfyUI/custom_nodes/` and restart ComfyUI. There is nothing else to install.

## API key

Create a key at https://shotmatch.io/account/api-keys, then choose one of these:

- Set the `SHOTMATCH_API_KEY` environment variable, then restart ComfyUI.
- Save the key, alone, in a text file named `api_key.txt` in a folder named `.shotmatch` in your home folder (`C:\Users\you\.shotmatch\api_key.txt` on Windows, `~/.shotmatch/api_key.txt` on macOS and Linux).

If both exist, the environment variable is used. There is no key field on the nodes, on purpose: ComfyUI saves node fields in workflows and inside the pictures it writes.

Anyone who can run workflows on your ComfyUI can spend your credits. Keep this in mind before opening it to a network.

## Nodes and costs

Both nodes are in the `image/ShotMatch` menu.

| Node | What it does | Cost per image |
|---|---|---|
| ShotMatch Film Look | A colour preset, or any mix of grain, glow and lens | 1 credit |
| ShotMatch Film Look | A colour preset **and** grain, glow or lens | 2 credits |
| ShotMatch Color Match | Gives an image the colours of a reference | 1 credit |

Costs come from the [API documentation](https://shotmatch.io/docs/api), read on 26 December 2026. Current prices: https://shotmatch.io/pricing

- **Each image of a batch is paid separately.** `credit_limit` (8 by default) stops a run before anything is sent if it would cost more.
- **Same inputs, no second charge:** ComfyUI keeps the result while it is in its cache. After a restart, or once it has left the cache, the image is processed and paid again.
- **A paid request is never repeated automatically.** Only status checks and downloads are retried.
- **Cancel** stops waiting, but a job already started still uses its credit. Run the same inputs again without restarting ComfyUI and the node collects that job instead of paying twice. This works as long as ShotMatch still has the job.

### ShotMatch Film Look

- `color_preset`, `preset_intensity`: the colour look. The menu lists presets with neutral names. For any other preset, type its id in `other_preset_id`.
- `grain`: Emulsion grain, modelled by `film` type and `film_format`. Smaller formats show larger grain. `push` makes it stronger.
- `grain_seed`: the grain pattern. In a batch, each image gets the next number.
- `glow`: `halation` (red-orange halo) or `bloom` (neutral glow). One at a time.
- `lens`: 12 vintage lenses and filters. Some bend the picture a little, so a mask made before may no longer fit exactly.

### ShotMatch Color Match

- `reference`: one image for the whole batch, or one per image.
- `method`: `natural`, `direct`, `smooth` or `balanced`.

## Good to know

- **8 bits:** images are sent as 8-bit PNG files, so the result has 256 levels per channel, even though ComfyUI works in floating point. Values outside 0 to 1 are clipped. Make these nodes the last step.
- **Limit:** 25 MB per file. A PNG above that is sent as a JPEG (quality 97), with a note in the console.
- **Size and transparency:** the output has the size of the input. An alpha channel stays on your computer and is put back. Masks are not sent.
- **No video.** Sending frames one by one would cost one credit per frame, and grain would not follow from frame to frame as it does in a real clip render. Use the website or the API for clips.
- Large batches are slowed down to respect the limit of 30 paid requests per minute.

## Examples

In `example_workflows`, also listed in ComfyUI under Workflow > Browse Templates:

- `film_look_1_credit`: grain and halation on one image.
- `color_match_then_film_look_2_credits`: match a reference, then add the film finish.

## Privacy

- Your images, and the reference image, are uploaded to ShotMatch servers to be processed. Nothing else from your workflow is sent.
- Uploads are not used to train AI models. See https://shotmatch.io/privacy for storage and deletion.
- No telemetry. Loading ComfyUI contacts nothing. When a node runs, it also refreshes the public preset list, at most once a day. That list is kept in the `.shotmatch` folder.

## Help

Write to hello@shotmatch.io. Never send your API key.

## Tests

`python -m pytest tests` runs against a local mock server. No credit is used and shotmatch.io is not contacted.

## Licence

MIT, for the files of this repository only. The ShotMatch service, its processing engine and its film data are not part of it and stay proprietary.
