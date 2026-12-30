# Changelog

## 1.1.2

- Render Clip: 4K clips are priced by the frame, as on ShotMatch since 30 December 2026 (1 credit for every 6 frames). HD prices do not change.
- Render Clip: `credit_limit` is also checked by ShotMatch on the file itself. Above it, the job is refused and no credit is used.

## 1.1.1

- Grain: new black and white film `bw_fine_100`.

## 1.1.0

- Settings > ShotMatch: paste, check and remove your API key inside ComfyUI, and see your plan and remaining credits. The key is saved in the same private file as before.
- Beginner guide in the README.

## 1.0.0

- Settings nodes, chained: Adjust, Look / Film Stock, Print Paper, Grain, Halation, Bloom, Lens, Vignette, Chromatic Aberration, Scratches & Dust, VHS / MiniDV, Flicker.
- Render: the whole chain in one call. Render Clip does the same for a clip (experimental).
- One-Click Look, Color Match with 1 to 4 references, Export LUT.
