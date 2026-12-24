# Third-party software

KoiKit does not bundle these. Install them yourself. Versions below are the licenses read on 2026-12-14, not a promise about a later release. Studio extras (soundfile, SciPy, rembg, Kokoro) were checked on 2026-12-24.

## Required to run the CLI

| Piece | What for | License read | Commercial use |
|---|---|---|---|
| [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE) | Read and write images | MIT-CMU (HPND-style grant) | Yes |
| [NumPy](https://github.com/numpy/numpy/blob/main/LICENSE.txt) | Array math | BSD-3-Clause | Yes |
| [OpenCV](https://github.com/opencv/opencv/blob/4.x/LICENSE) | Masks, warp, sharpness | Apache-2.0 | Yes |
| opencv-python-headless | The wheel `requirements.txt` installs. It packages OpenCV. | Upstream OpenCV is Apache-2.0, linked above. A separate wheel LICENSE file was not opened. | Yes, on the upstream terms |
| [FFmpeg](https://ffmpeg.org/legal.html) | `promo` and video `check` | LGPL-2.1-or-later, or GPL-2.0-or-later if the build enables GPL parts (a typical Linux package includes libx264 and is GPL) | Yes, for using the tool. If you ship an ffmpeg binary, follow the license of that build. Run `ffmpeg -license` or check how your package was configured. |

## Optional, only if you turn the feature on

| Piece | What for | License read | Commercial use |
|---|---|---|---|
| [ComfyUI](https://github.com/comfyanonymous/ComfyUI/blob/master/LICENSE) | Local image and video jobs via `kstudio_comfy.py` | GPL-3.0 | Yes. If you distribute a modified ComfyUI, the GPL-3.0 terms apply. |
| Tesseract, or rapidocr, or `ocr-windows.ps1` | Text check inside `check` | Not re-read for this file. Treat the license as unverified until you open the copy you install. | Unverified |
| Your own `generate.ps1`, `edit.ps1`, `upscale.ps1`, `generate_video.ps1` | What the PowerShell file from `render` calls | Yours | Yours |
| Model weights | Not in this repo | See `KIT.md` | See `KIT.md` |
| [soundfile](https://github.com/bastibe/python-soundfile/blob/master/LICENSE) | WAV I/O in `diorama_assemble.py` | BSD-3-Clause | Yes |
| [SciPy](https://github.com/scipy/scipy/blob/main/LICENSE.txt) | Foley filters and resampling in `diorama_assemble.py` | BSD-3-Clause | Yes |
| [rembg](https://github.com/danielgatis/rembg/blob/main/LICENSE.txt) | Background cut for standees | MIT | Yes. Model weights rembg downloads are separate. |
| [Kokoro](https://github.com/hexgrad/kokoro/blob/main/LICENSE) and [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) | Optional local VO in `diorama_assemble.py` | Apache-2.0 (GitHub LICENSE and the model card `license: apache-2.0`) | Yes, under Apache-2.0. Weights are not in this repo. |
| Blender | `diorama_render.py` | See `KIT.md` | Artwork you render is yours. |

`tests/fake_comfy.py` is part of KoiKit (MIT). It only pretends to be ComfyUI so the client can be tested offline.
