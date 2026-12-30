# ShotMatch nodes for ComfyUI

Make your ComfyUI images look like they were shot on film: colour looks, film grain, glow around lights, vintage lenses, print paper. You can also copy the colours of a reference image.

[![Film of the demo graph: choose the look, the paper, the grain and the halation, click Run, then slide between before and after](docs/demo.gif)](docs/demo.mp4)

*38 seconds, waiting time cut. Click the picture for the sharper video.*

![The same image before and after ShotMatch: warmer colours, a soft glow around the lamps, light film grain](docs/before_after.jpg)

You choose the settings in ComfyUI. Your image is then sent to the [ShotMatch](https://shotmatch.io) service, which returns the finished image. Your graphics card does nothing, and no AI redraws your picture: only its colour and texture change, and some lenses bend it slightly.

**You need a ShotMatch account.** Each image costs 1 or 2 credits. See [plans and prices](https://shotmatch.io/pricing).

![The demo graph in ComfyUI: generate an image, choose the film finish, render and compare](docs/graph.jpg)

## 1. Install

You need ComfyUI 0.4.0 or newer. The pack is not in ComfyUI-Manager yet, so install it by hand:

1. Open a terminal in the `custom_nodes` folder of your ComfyUI.
2. Run `git clone https://github.com/shotmatch/shotmatch-comfy`
3. Restart ComfyUI, then reload its page in your browser.

There is nothing else to install.

**To update later:** run `git pull` in the `shotmatch-comfy` folder, then restart ComfyUI.

## 2. Create your account and your key

An API key is a long password that lets ComfyUI use your ShotMatch account.

1. Go to [shotmatch.io](https://shotmatch.io) and click **Sign In**. Choose **Continue with Google**, or type your email and click **Email me a sign-in link**. There is no password to create.
2. Open the [API Keys page](https://shotmatch.io/account/api-keys).
3. Type a name in the **Name your key** field, for example `ComfyUI`, and click **Create**.
4. Click **Copy** right away. The whole key is shown only once. If you lose it, create another one.

A new account has 15 credits, given once. After that, you need a plan or a credit pack: see [plans and prices](https://shotmatch.io/pricing).

## 3. Paste the key in ComfyUI

This pack adds its own page to the ComfyUI settings. There is nothing to set up: once the pack is installed and ComfyUI has restarted, the page is there.

1. In ComfyUI, click the gear (**Settings**) at the bottom left.
2. In the list on the left, click **ShotMatch**. It is near the bottom, under **Other**.
3. Paste your key in the **Paste your key here** field and click **Save**.
4. Read the line above the field. **Key saved … It works.** means you are ready. It also shows your plan and the credits you have left.
5. Close the settings. No restart is needed, and you never have to type the key in a node.

![The ShotMatch page in the ComfyUI settings, after a key was saved](docs/settings_panel.png)

*The last characters of the key, the plan and the credits are masked in this picture.*

| Button | What it does |
|---|---|
| **Save** | Checks the key with ShotMatch, then saves it. A key that ShotMatch does not know is not saved. |
| **Check again** | Checks the saved key and shows your credits again. |
| **Remove** | Deletes the key from this computer. Click it twice to confirm. |
| **Create a key** | Opens the API Keys page of your ShotMatch account. |

- You do this once per computer. The key is still there after a restart or an update of the pack.
- Checking a key uses no credits.
- The key is kept in a small file in your home folder (`.shotmatch/api_key.txt`), never in your workflows or your images. You can share both safely.
- On a rented or shared ComfyUI, everyone who can open it can spend your credits. Click **Remove** when you are done.

## 4. Your first image

1. Open **Templates** in the left bar of ComfyUI, find this pack in the list, and open `full_chain_2_credits`.
2. In the **Load Image** node, choose one of your pictures.
3. In **ShotMatch Render**, set `mode` to `show cost only` and click **Run**. The price appears on the node while it runs. Nothing is sent or paid.
4. Set `mode` back to `render` and click **Run** again. This image costs 2 credits.
5. Change a setting, for example the `preset` of **Look / Film Stock**, and run again. Each new result is paid.

`demo_film_finish` is the graph in the picture above. It first generates an image with Krea 2, so it needs those model files.

## 5. How the chain works

- **Settings nodes** (Look, Grain, Halation…) only hold your choices. The credits are used by Render. Connect them one after the other by their `stack` dots.
- **ShotMatch Render** processes the image and uses the credits. Connect your image and the last settings node to it. The whole chain goes in one call, so ten settings cost the same as two.
- **The order does not matter.** ShotMatch always works in this order: lens, adjust, look, print paper, bloom, halation, chromatic aberration, vignette, scratches and dust, grain, tape. If the same node is there twice, the last one is used.

In a hurry? **One-Click Look** gives a complete look in one node, for 1 credit.

## Nodes and costs

To add one, double-click an empty spot of the graph and type `ShotMatch`.

| Node | What it does | Credits |
|---|---|---|
| **Settings: no image is processed here, you pay when you run Render** | | |
| Adjust | Exposure, contrast, tone, colour | — |
| Look / Film Stock | Colour look or film stock emulation | — |
| Print Paper | Photo paper or cinema print, after the look | — |
| Grain | Emulsion grain by film type and format | — |
| Halation | Red-orange halo around bright areas | — |
| Bloom | Neutral glow around bright areas | — |
| Lens | 12 vintage lenses and filters | — |
| Vignette | Darker edges | — |
| Chromatic Aberration | Colour fringes | — |
| Scratches & Dust | Dust, hairs and scratches by era | — |
| VHS / MiniDV | Tape and camcorder look | — |
| Flicker | Old projector flicker, for clips only | — |
| **Render** | | |
| Render | Applies the chain to images | 1 or 2 per image, see below |
| One-Click Look | Colour, grain, glow and vignette, ready-made | 1 per image |
| Render Clip (experimental) | Applies the chain to a clip | HD: 1 per second, 2 in `perfect` quality. 4K: 1 for every 6 frames, plus 1 per second in `perfect`. Paid plan |
| **Color** | | |
| Color Match | Colours of 1 to 4 reference images | 1 per image |
| Export LUT | Saves a colour change as a .cube file | 2 per file, paid plan |

**Render costs per image**

| Chain | Credits |
|---|---|
| Look alone | 1 |
| Any mix of Grain, Lens, Vignette, Chromatic Aberration, Scratches & Dust, and either Halation or Bloom | 1 |
| Anything else: Adjust, Print Paper, VHS / MiniDV, Halation with Bloom, or a Look with other settings | 2 |
| Nothing, or everything at zero | 0, nothing is sent |

Costs come from the [API documentation](https://shotmatch.io/docs/api), read on 30 December 2026. Current prices: https://shotmatch.io/pricing

- **See the price first:** set `mode` to `show cost only` on Render or Render Clip. Nothing is sent. The price shows on the node while it runs. To keep it on screen, connect the `info` output to a Preview as Text node.
- **Each image of a batch is paid separately.** `credit_limit` stops a run before anything is sent if it would cost more.
- **Same inputs, no second charge:** ComfyUI keeps the result while it is in its cache. After a restart, or once it has left the cache, the image is processed and paid again.
- **A paid request is never repeated automatically.** Only status checks and downloads are retried.
- **Cancel** stops waiting, but a job already started still uses its credits. Run the same inputs again without restarting ComfyUI and the node collects that job instead of paying twice. This works as long as ShotMatch still has the job.

## If something goes wrong

| Message or problem | What to do |
|---|---|
| No ShotMatch API key found | Open Settings > ShotMatch and paste your key (step 3). |
| ShotMatch does not recognise this key | Create a new key and use its **Copy** button. |
| This key is incomplete | The list on the API Keys page shows only the start of each key. Create a new key and copy it whole. |
| ShotMatch refused the API key (401) | The key was revoked or mistyped. Save a new one. |
| Not enough ShotMatch credits (402) | See [plans and credit packs](https://shotmatch.io/pricing). |
| ShotMatch refused this call (403) | Your plan does not include this: clips and Export LUT need a paid plan. |
| Too many ShotMatch requests (429) | Wait for the time shown, then run again. |
| This run would use … credits, and credit_limit is … | Your safety limit stopped the run and nothing was paid. Raise `credit_limit` if you agree with the price. |
| This run costs … ShotMatch credits, above your credit_limit | ShotMatch read the clip and its price is above your limit. No credit was used. Raise `credit_limit`, or resize the clip to 1080p. |
| The job may have been accepted and charged | The connection was lost at a bad moment. Check your credits on your account page before running again. |
| No ShotMatch in Settings, or no ShotMatch nodes | Restart ComfyUI and reload the page. Check that ComfyUI is 0.4.0 or newer. |
| The before/after slider does not show | Turn on **Nodes 2.0** in ComfyUI. |

## Privacy

- Your images, reference images and clips are uploaded to ShotMatch servers to be processed, with the settings of these nodes. Pictures are sent without metadata. In clips, the fields where ComfyUI stores the workflow are emptied first; other metadata of the file stays.
- Uploads are not used to train AI models. See https://shotmatch.io/privacy for storage and deletion.
- No telemetry. Loading ComfyUI contacts nothing. When a node runs, it also refreshes the public lists of presets and looks, at most once a day. They are kept in the `.shotmatch` folder. Opening Settings > ShotMatch with a saved key asks ShotMatch for your plan and credits.
- **Your key** is kept in one private file in your home folder and sent to shotmatch.io only. It is never written in workflows, pictures or ComfyUI's settings, and the panel can never show it again: only its last four characters.
- **Shared ComfyUI:** there is one key for the whole ComfyUI. Anyone who can use it can spend your credits. Keep this in mind before opening it to a network.

## Help

Write to hello@shotmatch.io. Never send your API key.

---

## Technical details

### What has been tested

Render on images and the key panel have been run with the real service, in ComfyUI 0.50.0 on Linux. The other paid nodes have only been run against a simulated service so far. **Render Clip is experimental:** try it on a short clip first.

### Other ways to give the key

- The `SHOTMATCH_API_KEY` environment variable, then a restart of ComfyUI. It wins over a saved key, and the panel says so.
- A text file with the key alone: `C:\Users\you\.shotmatch\api_key.txt` on Windows, `~/.shotmatch/api_key.txt` on macOS and Linux. This is the file the panel writes. It is read at each run, so no restart is needed.

On a remote Linux machine, this command asks for the key without showing it:

```
bash -c 'umask 077; mkdir -p ~/.shotmatch; read -rsp "ShotMatch API key: " k; echo; printf %s "$k" > ~/.shotmatch/api_key.txt; chmod 600 ~/.shotmatch/api_key.txt'
```

There is no key field on the nodes, on purpose: ComfyUI saves node fields in workflows and inside the pictures it writes.

### Notes on some nodes

- **Look / Film Stock:** the menu lists looks with neutral names. For any other preset, film stocks included, type its id in `other_preset_id`. The [public list](https://shotmatch.io/api/v1/presets) gives every id.
- **Print Paper:** `photo_neutral`, `photo_soft`, `photo_vivid` and `photo_blue_green` are photo papers. `cinema_print` and `cinema_print_deep` are cinema prints, with deeper blacks and more contrast.
- **Grain:** smaller formats show larger grain. In a batch, each image gets the next `grain_seed`.
- **Lens:** some lenses bend the picture a little, so a mask made before may no longer fit exactly.
- **Scratches & Dust:** `era` sets everything. Move `dust`, `hairs` or `scratches` above -1 to choose your own value.
- **Export LUT:** compare an image before and after a colour change (Adjust, Look, Print Paper or Color Match). A LUT cannot hold grain, glow or lens effects.
- **Render Clip:** up to 90 seconds and 1 GB. Above 2112 pixels on the long side, a clip is 4K and is paid by the frame: 10 seconds at 30 frames per second cost 50 credits, and twice as much at 60. The node shows an estimate; ShotMatch reads the file, and refuses the job without using a credit if it costs more than `credit_limit`. A render can take many minutes. An MP4 is sent as it is, and other sources are first encoded by ComfyUI. Plans below Business return at most 1920 pixels on the long side, at the HD price. To pay the HD price on any plan, resize the clip to 1080p first.

### Limits

- **8 bits:** images are sent as 8-bit PNG files, so the result has 256 levels per channel, even though ComfyUI works in floating point. Values outside 0 to 1 are clipped. Use as few paid nodes in a row as you can, and put them last.
- **Limit:** 25 MB per image. A PNG above that is sent as a JPEG (quality 97), with a note in the console.
- **Size and transparency:** the output has the size of the input. An alpha channel stays on your computer and is put back. Masks are not sent.
- **Clips:** use Render Clip, not a batch of frames in Render. Frames are paid one by one, and their grain does not move as it does in a clip.
- Large batches are slowed down to respect the limit of 30 paid requests per minute.

### Example workflows

In ComfyUI, open **Templates** in the left bar, or take the files in `example_workflows`:

- `one_click_look_1_credit`: one node, one look.
- `full_chain_2_credits`: eight settings nodes, one call.
- `match_then_film_finish_2_credits`: match a reference, then add grain and halation.
- `demo_film_finish`: generate an image with Krea 2, add look, print paper, grain and halation, then compare before and after (2 credits). It needs a recent ComfyUI, the Krea 2 Turbo model files, and Nodes 2.0 turned on for the before and after slider.

### Tests

`python -m pytest tests` runs against a local mock server. No credit is used and shotmatch.io is not contacted.

## Licence

MIT, for the files of this repository only. The ShotMatch service, its processing engine and its film data are not part of it and stay proprietary.
