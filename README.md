# KoiKit

KoiKit is a set of one-command Python scripts for a small shop that engraves or prints custom gifts. You give it a blank product photo and a logo. It builds a placement preview, a contact sheet, a short promo clip, and a local QA report.

Studio folders add local video tools: a 2.5D cardboard-standee diorama pipeline, a drift-locked product callout tracker, a beat-drop detector, and a CPU glassmorphism card reel.

It is meant for a solo maker: an Etsy shop, a TikTok Shop seller, or a laser shop. It runs on your own machine. It does not call a cloud API, and it does not include model weights. Core mockup commands need Python, Pillow, NumPy, OpenCV, and ffmpeg. The diorama path also needs Blender Cycles (OptiX on an NVIDIA GPU such as an RTX 5080) and optional local weights listed in `KIT.md`.

The preview is a flat composite. It is there so you can check size and placement before you spend time on a photoreal render.

## 60-second start

You need Python 3.9 or newer, and `ffmpeg` / `ffprobe` on your `PATH` for video.

```bash
pip install -r requirements.txt
python scripts/make_demo_assets.py
python kstudio.py run sample-job.json
```

That writes `out/sample-job/`: one framed tile per item, `sheet.jpg`, and `REPORT.md`. Exit code 0 means there is no FAIL row. A WARN does not fail the run.

`scripts/make_demo_assets.py` draws the blanks and the fictional logos (a tumbler, a mug, a stemless glass, a rocks glass, "Koi & Co. Demo", "North Pier Coffee (fictional)", a thin wide wordmark, and a 122 px logo). The sample job and the tests use those files.

## What's New (Studio Video & Motion Upgrades)

Four local tools landed next to `kstudio.py`. Each line is the full command. `$0` after the packages are installed. No paid API.

| Tool | One-line usage |
|---|---|
| Diorama standee cutout | `python diorama-studio/make_standee_cutout.py --input path/to/character.png --out diorama-studio/maker_standee.png --skip-rembg` |
| Diorama Cycles render | `blender --background --python diorama-studio/diorama_render.py -- --scene diorama-studio/example_scene.json --out out/diorama-silent.mp4` |
| Diorama VO + foley + music | `python diorama-studio/diorama_assemble.py --scene diorama-studio/example_scene.json --video out/diorama-silent.mp4 --vo vo.wav --out out/diorama-final.mp4` |
| Optical-flow callout tracker | `python motion-studio/optical_flow_tracker.py clip.mov --anchor "11 OZ HEAVY BASE / LASER-ETCHED:0.42:0.47" --out-json out/tracks.json --render-overlay out/tracked-callout.mp4` |
| Beat-drop detector | `python motion-studio/beat_drop_detector.py track.mp3 --top-k 4 --min-gap 1.5 --target-cut 3.0 --json-out out/beats.json` |
| Glassmorphism card reel | `python motion-studio/sovyre_cards_reel.py motion-studio/sovyre_example.json --out out/cards-reel.mp4` |

- **Diorama studio** (`diorama-studio/`): FLUX.1 schnell (commercial-OK, Apache-2.0) plus `rembg` make die-cut standees. Blender 5.x Cycles OptiX extrudes 6 mm kraft cardboard, draws native 3D signs, and writes 9:16 or 16:9. Assemble adds Kokoro-82M VO (or `--vo`), synced procedural foley, and a music bed, mastered to `-14 LUFS`. Details: `diorama-studio/README.md`.
- **Callout tracker**: OpenCV Lucas-Kanade optical flow plus `TrackerMIL` drift lock. Writes `tracks.json`. `--render-overlay` draws a pill whose leader line meets the outer border.
- **Beat-drop detector**: ffmpeg decode, NumPy 0.1 s RMS loudness jumps, onset snap, optional `--target-cut` audio trim. No librosa.
- **Card reel**: NumPy, Pillow, OpenCV, ffmpeg. Dark glass cards, spring-pop, 0.25 s whip-pan, pop/whoosh SFX, summary grid, `--vo` with 9 dB ducking, `-14 LUFS`. 9:16 and 16:9. `sovyre_example.json` uses stills already in `docs/img/`.

Optional studio packages: `pip install -r requirements-studio.txt`. Tracker and card reel run on CPU. Diorama render wants a local NVIDIA GPU.

## Real Product Showcase (Kooltao Custom Laser-Engraved Glassware)

Physical 11 oz rocks glass, the same squat proportions in Blender, a drift-locked callout on handheld footage, and keyframes from the two local reel pipelines.

Real laser-etched glass vs. earlier composite vs. 1:1 millimeter-accurate Blender Cycles OptiX squat render:

![Real etched rocks glass, earlier composite, and 1:1 Blender Cycles squat render](docs/img/rocks-glass-before-after.jpg)

Drift-locked optical-flow callout pinned to handheld etched rocks glass footage:

![Pill callout locked onto a laser-etched dog on a handheld rocks glass](docs/img/tracked-callout-glass.jpg)

Four keyframes from the 2.5D cardboard-standee-in-3D-diorama Cycles OptiX explainer:

![Four keyframes from the 2.5D cardboard standee diorama reel](docs/img/diorama-25d-keyframes.jpg)

Six keyframes from the CPU glassmorphism spring-pop card reel, including the whip-pan and the summary grid:

![Six keyframes from the dark glassmorphism card reel](docs/img/glassmorphism-reel-keyframes.jpg)

## Commands

| Command | What it does |
|---|---|
| `lint` | Flags UK spellings and words on your banned list before you render |
| `calibrate` | Measures a blank once and stores the product box in a JSON registry |
| `logoswap` | Puts every logo on every blank for one preset. Writes `swap-manifest.json` |
| `frame` | Fits a photo on a canvas (default 1600x2000) with a label and a tag |
| `sheet` | Contact sheet of a folder |
| `promo` | Short mp4 from stills via ffmpeg (Ken Burns, fades, optional caption and music) |
| `check` | Local QA: size, blank or black frame, softness, logo placement, optional OCR, video black or freeze |
| `render` | Reads a manifest and writes one PowerShell file for a Windows GPU machine |
| `run` | Job file in, folder out: lint, logoswap, frame, check, sheet, `REPORT.md` |

```bash
python kstudio.py lint --text "Full colour print"
python kstudio.py calibrate --blank samples/blank-mug.png --body 360,240,900,1080 --registry blanks.json
python kstudio.py logoswap --blank samples/blank-mug.png --logo samples/logo-mug.webp --preset mug-print --out out/swap
python kstudio.py frame out/swap --out out/framed --size 1600x2000 --tag "Concept mockup"
python kstudio.py sheet out/framed --out out/sheet.jpg --cols 2
python kstudio.py promo out/swap/*.png --out out/promo.mp4 --ratio reel --seconds 4 --caption "Demo mockup"
python kstudio.py check out/swap --swap-manifest out/swap/swap-manifest.json --want-w-frac 0.60
python kstudio.py render sample-render.json --dry-run
python kstudio.py <cmd> --help
```

Exit code 0 is pass or warn only. Exit code 1 means at least one FAIL. `promo --ratio` is `reel` (720x1280), `wide` (1280x720), `square` (1080x1080), or `gig-video` (1280x720). `--fit pad` or `--fit none` keeps the whole still in frame. The default `--fit crop` fills the frame and zooms.

Presets live in `presets.json`: `tumbler-etch`, `mug-print`, `rocks-frost`, `stemless-frost`, `keyhanger-burn`, `keychain-frost`, `plate-print`. They are starting numbers. Set `logo_w` once per product and leave it there.

Pale products (a white mug on a white ground) often need a hand-set box: `--body x0,y0,x1,y1`, or the same `body` field in the job file. Black letterbox bars are trimmed before the product is measured.

## Before and after

These files were produced by the commands below on the synthetic assets. The mug uses the `mug-print` preset, so the logo keeps its color. Etch and frost presets paint a light mark instead. That is a preview of placement, not a photograph of engraved glass.

Blank:

![Synthetic blank mug](docs/img/blank-mug.png)

Logoswap:

![Same mug with the fictional Koi and Co. logo composited on it](docs/img/logoswap-mug.png)

Contact sheet from `run` (four items, framed):

![Contact sheet of the four demo mockups](docs/img/sheet.jpg)

Promo clip, 4 seconds, 720x1280, about 150 KB:

[docs/img/promo.mp4](docs/img/promo.mp4)

```bash
python kstudio.py logoswap --blank samples/blank-mug.png --logo samples/logo-mug.webp --preset mug-print --body 360,240,900,1080 --out out/readme-swap
python kstudio.py run sample-job.json --out out/readme-run
python kstudio.py promo out/readme-run/raw/demo-mug.png out/readme-run/raw/wide-tumbler.png out/readme-run/raw/pier-stemless.png --out out/promo.mp4 --ratio reel --seconds 4 --caption "Demo mockup. Flat composite, not a photo."
```

## Limits

- `logoswap` is a flat composite for previews, contact sheets, and draft galleries. It is not a photoreal engraving or a wrap on real glass.
- GPU rendering is yours to set up. `render` only writes a PowerShell file. It expects helper scripts you already have (`generate.ps1`, `edit.ps1`, `upscale.ps1`, `generate_video.ps1`) and, for newer models, a local ComfyUI. This repo does not include those scripts, ComfyUI, or any weights.
- The PowerShell file was exercised in the tests with PowerShell 7 and stub scripts. That is not a claim that it has been run on your machine.
- Text QA uses tesseract, rapidocr, or `ocr-windows.ps1` if one of them is installed. If none is, the check says the text was not verified. It does not invent a pass.
- Presets were chosen by eye. Re-tune `logo_w` when the product changes.
- A 122 px logo is flagged because it would be scaled up. Run an upscaler you trust before you use it at print size.
- PNG output uses Pillow's default compression. `compress_level=1` was tested and rejected (small speed gain, much bigger files). See `CHANGELOG.md`.

## Windows paths

Nothing is pinned to a particular PC. Defaults are relative. A flag wins over the manifest, which wins over the environment variable.

| What | Flag | Manifest key | Environment | Default |
|---|---|---|---|---|
| Helper scripts | `--scripts-dir` | `scripts_dir` | `KSTUDIO_SCRIPTS` | `.\scripts` |
| Lock file | `--lock` | `lock` | `KSTUDIO_LOCK` | `.\outputs\RENDERING.lock` |
| Python for ComfyUI jobs | `--python` | `python` | `KSTUDIO_PYTHON` | `python` |
| ComfyUI folder | `--comfy-dir` | `comfy_dir` | `KSTUDIO_COMFY` | `.\ComfyUI` |
| ComfyUI start script | `--start-bat` on `kstudio_comfy.py` |  | `KSTUDIO_START_COMFY` | `.\scripts\start_comfyui.bat` |

`render` refuses a `generate` model other than `flux`, `sdxl`, `qwen`, or `juggernaut`. Those names are passed through to your `generate.ps1`. This repo does not vouch for the license of every checkpoint that might sit behind those names. See `KIT.md`. New models go in the manifest's `comfy` block and through `kstudio_comfy.py`.

## Tests

```bash
bash tests/run_tests.sh          # 18
bash tests/run_tests_extra.sh    # 21
bash tests/run_tests_stderr.sh   # 18
bash tests/run_tests_fit.sh      # 22
bash tests/run_tests_studio.sh   # studio CLIs, compile, beat drop, tracker, card reel
```

The lock tests and the stderr tests need PowerShell 7 available as `/tmp/pwsh/pwsh`. GitHub Actions installs that, plus ffmpeg. `tests/fake_comfy.py` is a local stub for the ComfyUI client. It is not a real server.

## How it was built

KoiKit was built by a small team of AI agents running in Grok Bot, working for one person who runs a custom engraving and gift shop. One agent scouted free tools and checked licenses, one did the design work on a local Windows GPU machine, and a cloud coding agent wrote and tested this repo. A human approved each step.

What that looked like in practice:

- Every command is covered by shell tests that run in GitHub Actions on each push. The original four suites are 79 checks. `tests/run_tests_studio.sh` covers the studio CLIs.
- Speed changes are measured on the real machine before they ship. A PNG speedup that looked good on a test box gave only 1.12x on the real PC and made files 84% bigger, so it was rolled back (see `CHANGELOG.md`).
- Nothing calls a paid API. Models, weights and third-party tools are linked, never bundled, and their licenses are listed in `THIRD_PARTY.md` and `KIT.md`.
- Core sample art is synthetic and generated by `scripts/make_demo_assets.py`. Showcase photos in `docs/img/` are Kooltao shop pieces and local studio renders of those pieces. No customer order files are in this repo.

## License

MIT. Copyright (c) 2026 KoiKit contributors. See `LICENSE`.

Other programs and models you might install are not part of this repo. Their licenses are listed in `THIRD_PARTY.md` and `KIT.md`. Read those before you use a model on work you sell.
