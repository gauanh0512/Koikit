# Free local tools for a small shop

A short list for design, stills, video, and simple 3D. Each row was checked on 2026-12-14 by reading the official LICENSE file or the model card linked below. This is a reading of those texts, not legal advice. Licenses change. Open the file again before you rely on it for paid work.

Nothing here is bundled with KoiKit. "Commercial use: yes" means the license grants use that can be commercial, sometimes with extra rules (copyleft, or a list of banned uses). It does not mean a particular checkpoint will look good, and it does not quote anyone's speed numbers.

Hardware is whatever that same page actually says. If it does not say, the cell says unverified.

## Tools

| Tool | What it's for | Official link | License | Commercial use | Hardware |
|---|---|---|---|---|---|
| ComfyUI | Local graph runner for image and video models. `kstudio_comfy.py` talks to it on 127.0.0.1:8188. | https://github.com/comfyanonymous/ComfyUI | GPL-3.0 (`LICENSE` at the repo root) | Yes. Distributing a modified ComfyUI means following GPL-3.0. | Python and PyTorch, per its README. VRAM is the checkpoint's, not ComfyUI's. |
| Z-Image-Turbo | Local text-to-image. The ComfyUI client in this repo knows this graph. | https://github.com/Tongyi-MAI/Z-Image (`LICENSE` is Apache-2.0). Weights: https://huggingface.co/Tongyi-MAI/Z-Image-Turbo | Apache-2.0, from the GitHub LICENSE of the project that publishes Z-Image-Turbo. The Hugging Face card itself returned HTTP 401 to an anonymous fetch, so the card metadata was not re-read. | Yes, under Apache-2.0. | The project README says the Turbo build fits in 16 GB of VRAM on a consumer GPU. |
| FLUX.2 [klein] 4B | Local text-to-image and image edit. The ComfyUI client knows this graph. | https://huggingface.co/black-forest-labs/FLUX.2-klein-4B | Apache-2.0, stated on that model card, which also links the Apache-2.0 text. | Yes. The card also lists out-of-scope uses (unlawful content and the other items in that section). | The model card says about 13 GB of VRAM, and names RTX 3090 / 4070 class cards. |
| FLUX.1 [schnell] | Local text-to-image. The `flux` name in a render manifest is whatever your `generate.ps1` points at. Schnell is the Apache-2.0 FLUX.1 checkpoint. | https://github.com/black-forest-labs/flux/blob/main/model_licenses/LICENSE-FLUX1-schnell and https://huggingface.co/black-forest-labs/FLUX.1-schnell | Apache-2.0 (the license file above). The Hugging Face card returned HTTP 401 anonymously. | Yes, under Apache-2.0. | A VRAM figure was not in the license file. Hardware: unverified. |
| SDXL base 1.0 | Local text-to-image. The `sdxl` manifest name is passed through to your script. | https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0 (`LICENSE.md`) | CreativeML Open RAIL++-M, dated 26 July 2023 | Yes, with the use restrictions in Attachment A (unlawful content, harm, and the other listed cases). Not a standard OSI license. Downstream models have to keep those restrictions. | A VRAM figure is not in the LICENSE file, and an anonymous fetch of the rest of the card was refused. Hardware: unverified. |
| Wan 2.2 TI2V-5B | Local text-to-video and image-to-video. The render manifest's `wan` block calls your `generate_video.ps1`. | https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B and https://github.com/Wan-Video/Wan2.2 | Apache-2.0. The model card says so, and `LICENSE.txt` in the GitHub repo is the Apache-2.0 text. | Yes, under Apache-2.0. The card also says your use must not break the law or harm people. | The README says the single-GPU 720p command needs a GPU with at least 24 GB of VRAM. It names an RTX 4090 as an example. |
| Wan 2.2 Fun 5B Control | Control video (canny, depth, pose, and similar) on the 5B Wan line. | https://huggingface.co/alibaba-pai/Wan2.2-Fun-5B-Control | Apache-2.0. The model card front matter says `license: apache-2.0`, and the card text says the project is under the Apache License 2.0. | Yes, under Apache-2.0. | The card lists about 23 GB of weights on disk. It does not state runtime VRAM. Runtime hardware: unverified. |
| rembg | Cut a subject out of a photo. | https://github.com/danielgatis/rembg (`LICENSE.txt`) | MIT | Yes | A CPU install is the usual path (ONNX Runtime). A GPU build is optional. A memory figure was not in the LICENSE. |
| Real-ESRGAN | Upscale a still. The render manifest's `upscale` block calls your `upscale.ps1`. | https://github.com/xinntao/Real-ESRGAN (`LICENSE`) | BSD-3-Clause | Yes. Don't use the author's name to endorse a product (clause 3). | The PyTorch instructions expect an NVIDIA GPU. VRAM depends on the image. No single number is in the LICENSE. |
| faster-whisper | Captions from audio or video. | https://github.com/SYSTRAN/faster-whisper (`LICENSE`) | MIT | Yes | CPU or CUDA, via CTranslate2. Memory depends on which Whisper weights you download. Those weights are separate and are not in this repo. |
| FFmpeg | Ken Burns promos, assembly, and the video QA in `check`. | https://ffmpeg.org/legal.html | LGPL-2.1-or-later, or GPL-2.0-or-later when GPL parts are compiled in | Yes, for using it. Shipping a binary follows that build's license. | No GPU is required for the `promo` command in KoiKit (libx264). |
| Blender | 3D mockups and files for a shop. | https://www.blender.org/about/license/ | Source defaults to GPL-2.0-or-later. The same page says a binary distribution of Blender is GPL-3.0-or-later. | Yes. The page says you may use Blender for any purpose, and artwork you create is yours. Shipping a modified Blender follows the GPL. | A normal desktop. A GPU helps the viewport. A specific card size was not copied here. |
| Inkscape | Vector logos and paths you can send to a laser. | https://inkscape.org/about/license/ and the 1.4.4 `COPYING` file: https://gitlab.com/inkscape/inkscape/-/raw/INKSCAPE_1_4_4/COPYING | Most source is GPL-2.0-or-later. The 1.4.4 COPYING file says the complete binaries are GPL-3.0-or-later. | Yes. The license page says files you export belong to you. Shipping a modified Inkscape follows the GPL. | CPU. No GPU required. A RAM figure was not stated on the page that was read. |
| InstantMesh | Image to a 3D mesh, if you want a rough product mockup. | https://github.com/TencentARC/InstantMesh (`LICENSE` and `README.md`) | Apache-2.0 | Yes, under Apache-2.0. | README asks for Python >= 3.10, PyTorch >= 2.1, CUDA >= 12.1. The demo can split across two GPUs. A single VRAM number is not stated. Treat a specific card size as unverified. |

## Watch the license

These showed up while the list above was being checked. They are not recommended for shop work you sell, because the license that was read restricts that use. Confirm the current file before you decide otherwise.

| Model | What was read | Restriction |
|---|---|---|
| FLUX.1 [dev] | https://github.com/black-forest-labs/flux/blob/main/model_licenses/LICENSE-FLUX1-dev | FLUX.1 [dev] Non-Commercial License. Non-commercial and non-production use only. A commercial license is a separate deal with Black Forest Labs. |
| FLUX.2 [klein] 9B | The FLUX.2 [klein] 4B model card (it states that 9B shipped under a non-commercial license) and https://github.com/black-forest-labs/flux2 (README table: "FLUX Non-Commercial License"). The license text starts at https://github.com/black-forest-labs/flux2/blob/main/model_licenses/LICENSE-FLUX-NON-COMMERICAL | Non-commercial, non-production. The 4B klein model is the Apache-2.0 one. Do not swap in the 9B weights and assume the same terms. |
| FLUX.2 [dev] | Same flux2 README table | FLUX Non-Commercial License, same family as klein 9B. |
| HunyuanVideo | https://github.com/Tencent-Hunyuan/HunyuanVideo/blob/main/LICENSE.txt | Tencent Hunyuan Community License. Territory is worldwide except the European Union, the United Kingdom, and South Korea. Use outside that territory is described as unlicensed. |
| HunyuanVideo 1.5 | https://github.com/Tencent-Hunyuan/HunyuanVideo-1.5/blob/main/LICENSE | Same territory limit: excludes the EU, the UK, and South Korea. |
| Hunyuan3D-2 | https://github.com/Tencent/Hunyuan3D-2/blob/main/LICENSE | Tencent Hunyuan 3D 2.0 Community License. Same territory limit: excludes the EU, the UK, and South Korea. The license also says you must not use the works or their outputs outside that territory. |

## Not re-checked

These names came up around the same shop notes and were **not** opened against a LICENSE file for this page. Treat every one of them as **unverified**. Do not assume commercial use is allowed: Qwen-Image, Qwen-Image-Edit, Qwen-Image-2.1, Juggernaut, BiRefNet, IC-Light, Kokoro, ACE-Step, Ollama, MusicGen weights, MiniMax-H3, Hailuo.

The `qwen` and `juggernaut` strings that `render` accepts are labels for your own `generate.ps1`. They are not an approval of a checkpoint.
