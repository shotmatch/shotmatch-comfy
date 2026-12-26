# ShotMatch nodes for ComfyUI

Give your generated images and clips a film finish: looks, film grain, halation, vintage lenses, dust, VHS, and colour match to a reference image.

The nodes send your picture to the [ShotMatch](https://shotmatch.io) API and return the processed picture. Nothing runs on your GPU. The processing is image maths, not a generative model: the content of your picture is not redrawn.

**You need a ShotMatch account and API key, and each image uses credits.**

## Install

You need ComfyUI 0.4.0 or newer.

- **ComfyUI-Manager:** not listed yet. Install by hand for now.
- **By hand:** in `ComfyUI/custom_nodes/`, run `git clone https://github.com/shotmatch/shotmatch-comfy`, then restart ComfyUI. There is nothing else to install.

## API key

Create a key at https://shotmatch.io/account/api-keys, then choose one of these:

- Set the `SHOTMATCH_API_KEY` environment variable, then restart ComfyUI.
- Save the key, alone, in a text file named `api_key.txt` in a folder named `.shotmatch` in your home folder (`C:\Users\you\.shotmatch\api_key.txt` on Windows, `~/.shotmatch/api_key.txt` on macOS and Linux).

On a remote Linux machine, this command asks for the key without showing it, and saves it for your user only:

```
bash -c 'umask 077; mkdir -p ~/.shotmatch; read -rsp "ShotMatch API key: " k; echo; printf %s "$k" > ~/.shotmatch/api_key.txt; chmod 600 ~/.shotmatch/api_key.txt'
```

The file is read at each run, so no restart is needed. If both exist, the environment variable is used. There is no key field on the nodes, on purpose: ComfyUI saves node fields in workflows and inside the pictures it writes.

Anyone who can run workflows on your ComfyUI can spend your credits. Keep this in mind before opening it to a network.

## How it works

1. Add the settings you want, such as Grain and Halation, and chain them by their `stack` connection. They are free and send nothing.
2. Connect the last one to **ShotMatch Render**. The whole chain is sent in **one call**, so ten settings cost the same as two, and the picture is processed once.

The order of the nodes does not matter: ShotMatch always works in the order lens, adjust, look, print paper, bloom, halation, chromatic aberration, vignette, scratches and dust, grain, tape. If the same node is in the chain twice, the last one is used.

In a hurry? **One-Click Look** gives a complete look in a single node.

## Nodes and costs

All nodes are in the `ShotMatch` menu.

| Node | What it does | Credits |
|---|---|---|
| **Settings** | | |
| Adjust | Exposure, contrast, tone, colour | free |
| Look / Film Stock | Colour look or film stock emulation | free |
| Print Paper | Photo paper or cinema print, after the look | free |
| Grain | Emulsion grain by film type and format | free |
| Halation | Red-orange halo around bright areas | free |
| Bloom | Neutral glow around bright areas | free |
| Lens | 12 vintage lenses and filters | free |
| Vignette | Darker edges | free |
| Chromatic Aberration | Colour fringes | free |
| Scratches & Dust | Dust, hairs and scratches by era | free |
| VHS / MiniDV | Tape and camcorder look | free |
| Flicker | Old projector flicker, for clips only | free |
| **Render** | | |
| Render | Applies the chain to images | 1 or 2 per image, see below |
| One-Click Look | Colour, grain, glow and vignette, ready-made | 1 per image |
| Render Clip (experimental) | Applies the chain to a clip | 1 per second, 2 in `perfect` quality, paid plan |
| **Color** | | |
| Color Match | Colours of 1 to 4 reference images | 1 per image |
| Export LUT | Saves a colour change as a .cube file | 2 per file, paid plan |

**Render costs per image**

| Chain | Credits |
|---|---|
| Look alone | 1 |
| Any mix of Grain, Lens, Vignette, Chromatic Aberration, Scratches & Dust, and either Halation or Bloom | 1 |
| Anything else: Adjust, Print Paper, VHS / MiniDV, Halation with Bloom, or a Look with other settings | 2 |
| Nothing, or everything at zero | free |

Costs come from the [API documentation](https://shotmatch.io/docs/api), read on 26 December 2026. Current prices: https://shotmatch.io/pricing

- **See the price first:** set `mode` to `show cost only` on Render or Render Clip. Nothing is sent. The price shows on the node while it runs. To keep it on screen, connect the `info` output to a Preview as Text node.
- **Each image of a batch is paid separately.** `credit_limit` stops a run before anything is sent if it would cost more.
- **Same inputs, no second charge:** ComfyUI keeps the result while it is in its cache. After a restart, or once it has left the cache, the image is processed and paid again.
- **A paid request is never repeated automatically.** Only status checks and downloads are retried.
- **Cancel** stops waiting, but a job already started still uses its credits. Run the same inputs again without restarting ComfyUI and the node collects that job instead of paying twice. This works as long as ShotMatch still has the job.

### Notes on some nodes

- **Look / Film Stock:** the menu lists looks with neutral names. For any other preset, film stocks included, type its id in `other_preset_id`. The [public list](https://shotmatch.io/api/v1/presets) gives every id.
- **Print Paper:** `photo_neutral`, `photo_soft`, `photo_vivid` and `photo_blue_green` are photo papers. `cinema_print` and `cinema_print_deep` are cinema prints, with deeper blacks and more contrast.
- **Grain:** smaller formats show larger grain. In a batch, each image gets the next `grain_seed`.
- **Lens:** some lenses bend the picture a little, so a mask made before may no longer fit exactly.
- **Scratches & Dust:** `era` sets everything. Move `dust`, `hairs` or `scratches` above -1 to choose your own value.
- **Export LUT:** compare an image before and after a colour change (Adjust, Look, Print Paper or Color Match). A LUT cannot hold grain, glow or lens effects.
- **Render Clip:** up to 90 seconds and 1 GB. Every started second is counted in the estimate; ShotMatch charges from the duration it measures. A render can take many minutes. An MP4 is sent as it is, and other sources are first encoded by ComfyUI. Plans below Business return at most 1920 pixels on the long side.

## Good to know

- **8 bits:** images are sent as 8-bit PNG files, so the result has 256 levels per channel, even though ComfyUI works in floating point. Values outside 0 to 1 are clipped. Use as few paid nodes in a row as you can, and put them last.
- **Limit:** 25 MB per image. A PNG above that is sent as a JPEG (quality 97), with a note in the console.
- **Size and transparency:** the output has the size of the input. An alpha channel stays on your computer and is put back. Masks are not sent.
- **Clips:** use Render Clip, not a batch of frames in Render. Frames are paid one by one, and their grain does not move as it does in a clip.
- Large batches are slowed down to respect the limit of 30 paid requests per minute.

## Examples

In `example_workflows`, also listed in ComfyUI under Workflow > Browse Templates:

- `one_click_look_1_credit`: one node, one look.
- `full_chain_2_credits`: eight settings nodes, one call.
- `match_then_film_finish_2_credits`: match a reference, then add grain and halation.
- `demo_film_finish`: generate an image with Krea 2, add look, print paper, grain and halation, then compare before and after (2 credits). It needs a recent ComfyUI, the Krea 2 Turbo model files, and Nodes 2.0 turned on for the before and after slider.

## Privacy

- Your images, reference images and clips are uploaded to ShotMatch servers to be processed, with the settings of these nodes. Pictures are sent without metadata. In clips, the fields where ComfyUI stores the workflow are emptied first; other metadata of the file stays.
- Uploads are not used to train AI models. See https://shotmatch.io/privacy for storage and deletion.
- No telemetry. Loading ComfyUI contacts nothing. When a node runs, it also refreshes the public lists of presets and looks, at most once a day. They are kept in the `.shotmatch` folder.

## Help

Write to hello@shotmatch.io. Never send your API key.

## Tests

`python -m pytest tests` runs against a local mock server. No credit is used and shotmatch.io is not contacted.

## Licence

MIT, for the files of this repository only. The ShotMatch service, its processing engine and its film data are not part of it and stay proprietary.
