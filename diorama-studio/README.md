# Diorama Studio

Local 2.5D cardboard-standee explainer pipeline. FLUX.1 schnell (Apache-2.0) and `rembg` make die-cut standees. Blender 5.x Cycles OptiX extrudes them as 6 mm kraft cardboard in a miniature 3D set, with native 3D signs. `diorama_assemble.py` adds Kokoro-82M voiceover, synced procedural foley, and a music bed, then masters to `-14 LUFS`. Output is `9:16` (1080x1920) or `16:9` (1920x1080).

Nothing here calls a paid API. Weights and Blender are yours to install. See `KIT.md` and `THIRD_PARTY.md`.

## Quickstart

Run from the repo root. `ffmpeg` / `ffprobe` and Blender must be on `PATH`. ComfyUI, when you generate a standee from a prompt, listens on `127.0.0.1:8188` unless `COMFY_BASE` is set.

```bash
python diorama-studio/make_standee_cutout.py --prompt "friendly young maker in apron holding a coffee cup, smiling" --out diorama-studio/maker_standee.png --seed 101
python diorama-studio/make_standee_cutout.py --input path/to/character.png --out diorama-studio/giftbox_standee.png --border-px 20
blender --background --python diorama-studio/diorama_render.py -- --scene diorama-studio/example_scene.json --preview-frame 45 --out out/diorama-preview.png
blender --background --python diorama-studio/diorama_render.py -- --scene diorama-studio/example_scene.json --out out/diorama-silent.mp4
python diorama-studio/diorama_assemble.py --scene diorama-studio/example_scene.json --video out/diorama-silent.mp4 --out out/diorama-final.mp4
```

`--vo custom_vo.wav` skips Kokoro. `--music custom_track.mp3` replaces the built-in Rhodes/marimba bed. `--free-comfy-vram` on the last cutout call asks ComfyUI to unload models before Cycles starts.

`example_scene.json` is a 12-second `9:16` config. Relative `image_path` values resolve next to the scene file. This folder ships two standee PNGs plus `.contour.json` so the example can render once Blender is installed.

## Scene file

- `"format"`: `"9:16"` or `"16:9"`.
- `"standees"`: `image_path`, `height_m`, `pos`, `rot_z_deg`, `thickness_mm`, `edge_color`, `base_slot`, `enter_sec`, `anim` (`pop_up` | `drop_in` | `slide_in` | `static`).
- `"signs"`: `style` (`chalkboard` | `hanging_sign` | `table_card`), `title`, `text`, `pos`, `enter_sec`, `anim` (`swing_in` | `pop_up` | `drop_in` | `static`).
- `"shots"`: `start_sec`, `end_sec`, `cam_from`, `cam_to`, `target_from`, `target_to`, `lens_mm`, `fstop`. Cuts between shots are instant. Motion inside a shot is cubic-eased, with depth of field on the target.
- `"audio"`: `vo_text`, `vo_voice` (for example `af_heart`), `vo_speed`, optional `sfx_events`.

## Guards

- Lock file: `KSTUDIO_LOCK` if set, otherwise `./RENDERING.lock` and `./outputs/RENDERING.lock`. Same convention as `kstudio.py`.
- Thermal guard reads `nvidia-smi` every 20 frames and pauses if the GPU is at or above 78 C.
- Cycles seed is locked at 42 (`use_animated_seed = False`). The generate path uses `flux1-schnell-fp8.safetensors` only.
