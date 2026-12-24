#!/usr/bin/env python3
"""
make_standee_cutout.py — Generate (via ComfyUI FLUX.1 schnell) or ingest a 2D
character/prop image, remove its background with rembg (birefnet-general),
add a crisp die-cut white/cream sticker border, extract a smoothed 2D outer
contour polygon for true 2.5D Blender extrusion, and save clean RGBA PNG + JSON.

Commercial-safe: uses ONLY local ComfyUI flux1-schnell-fp8.safetensors.
"""

import argparse
import json
import os
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

COMFY_BASE = os.environ.get("COMFY_BASE", "http://127.0.0.1:8188")
# rembg reads U2NET_HOME when set. Leave the library default alone otherwise.
os.environ.setdefault("ORT_LOGGING_LEVEL", "3")

STYLE_SUFFIX = (
    ", clean 2D flat vector chibi cartoon illustration, bold dark ink outlines, "
    "warm studio colors, full body front view standing straight, centered on a "
    "plain solid pure white background, no drop shadow, no floor, no text, "
    "sticker die-cut character art style"
)


def comfy_post(path: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{COMFY_BASE}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="ignore").strip()
        return json.loads(raw) if raw else {}


def comfy_get(path: str) -> bytes:
    with urllib.request.urlopen(f"{COMFY_BASE}{path}", timeout=30) as resp:
        return resp.read()


def free_comfy_vram() -> None:
    try:
        comfy_post("/free", {"unload_models": True, "free_memory": True})
        print("[comfy] Requested VRAM unload (/free)", file=sys.stderr)
    except Exception as e:
        print(f"[comfy] Warning: /free failed ({e})", file=sys.stderr)


def generate_flux_schnell(prompt: str, width: int, height: int, seed: int, steps: int = 4) -> Image.Image:
    width = max(512, int(round(width / 16.0) * 16))
    height = max(512, int(round(height / 16.0) * 16))
    wf = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": "flux1-schnell-fp8.safetensors"},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["1", 1]},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "", "clip": ["1", 1]},
        },
        "4": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        },
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
                "seed": seed,
                "steps": steps,
                "cfg": 1.0,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
            },
        },
        "6": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
        },
        "7": {
            "class_type": "SaveImage",
            "inputs": {"images": ["6", 0], "filename_prefix": "diorama_standee"},
        },
    }
    resp = comfy_post("/prompt", {"prompt": wf})
    prompt_id = resp["prompt_id"]
    print(f"[comfy] Queued FLUX.1 schnell prompt_id={prompt_id} seed={seed}", file=sys.stderr)

    deadline = time.time() + 300
    while time.time() < deadline:
        hist = json.loads(comfy_get(f"/history/{prompt_id}").decode("utf-8"))
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                raise RuntimeError(f"ComfyUI error: {json.dumps(status)}")
            if status.get("completed"):
                for node_out in entry.get("outputs", {}).values():
                    for img_info in node_out.get("images", []):
                        if img_info.get("type") == "output":
                            qs = urllib.parse.urlencode({
                                "filename": img_info["filename"],
                                "subfolder": img_info.get("subfolder", ""),
                                "type": "output",
                            })
                            raw = comfy_get(f"/view?{qs}")
                            from io import BytesIO
                            return Image.open(BytesIO(raw)).convert("RGBA")
        time.sleep(0.5)
    raise TimeoutError("ComfyUI generation timed out")


def parse_hex_color(hex_str: str) -> tuple[int, int, int]:
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        raise ValueError(f"Invalid hex color: {hex_str}")
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def keep_main_components(alpha: np.ndarray, min_area_ratio: float = 0.015) -> np.ndarray:
    """Keep the main foreground silhouette and remove tiny floating alpha specks."""
    binary = (alpha > 128).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
    if num_labels <= 1:
        return alpha
    areas = stats[1:, cv2.CC_STAT_AREA]
    max_area = int(areas.max())
    keep = np.zeros_like(binary)
    for idx in range(1, num_labels):
        if stats[idx, cv2.CC_STAT_AREA] >= max_area * min_area_ratio:
            keep[labels == idx] = 1
    # Fill small internal holes in the silhouette so die-cut board is solid
    contours, _ = cv2.findContours(keep, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(keep)
    cv2.drawContours(filled, contours, -1, 1, thickness=cv2.FILLED)
    out = np.where(filled > 0, alpha, 0).astype(np.uint8)
    # Strengthen interior pixels inside the filled mask
    out = np.maximum(out, (filled * 255).astype(np.uint8))
    return out


def build_diecut_standee(
    src_rgba: Image.Image,
    border_px: int = 20,
    border_color: tuple[int, int, int] = (247, 244, 236),
    padding_px: int = 16,
) -> tuple[Image.Image, list[list[float]]]:
    """
    Add a crisp die-cut sticker border around the alpha silhouette, tight-crop,
    and extract a clean normalized [u, v] outer contour polygon (v=0 bottom, v=1 top)
    for true 2.5D Blender mesh extrusion.
    """
    arr = np.array(src_rgba.convert("RGBA"))
    rgb = arr[:, :, :3].copy()
    alpha = arr[:, :, 3].copy()

    # Clean up specks & fill internal holes for solid standee cardboard
    clean_mask = (alpha > 110).astype(np.uint8) * 255
    clean_mask = keep_main_components(clean_mask, min_area_ratio=0.015)

    # Pad canvas before dilation so border never clips at image edges
    pad = border_px + padding_px + 12
    h, w = clean_mask.shape
    rgb_pad = np.zeros((h + 2 * pad, w + 2 * pad, 3), dtype=np.uint8)
    alpha_pad = np.zeros((h + 2 * pad, w + 2 * pad), dtype=np.uint8)
    mask_pad = np.zeros((h + 2 * pad, w + 2 * pad), dtype=np.uint8)

    rgb_pad[pad : pad + h, pad : pad + w] = rgb
    alpha_pad[pad : pad + h, pad : pad + w] = alpha
    mask_pad[pad : pad + h, pad : pad + w] = clean_mask

    if border_px > 0:
        ksize = border_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
        dilated = cv2.dilate(mask_pad, kernel, iterations=1)
        # Smooth the outer die-cut silhouette gently
        smooth_k = max(3, (border_px // 3) * 2 + 1)
        dilated_blur = cv2.GaussianBlur(dilated, (smooth_k, smooth_k), 0)
        outer_alpha = np.clip((dilated_blur.astype(np.float32) - 105.0) * 6.0, 0, 255).astype(np.uint8)
        # Keep only the single largest outer die-cut silhouette
        bin_outer = (outer_alpha > 128).astype(np.uint8)
        n_lbl, lbls, st, _ = cv2.connectedComponentsWithStats(bin_outer, connectivity=8)
        if n_lbl > 1:
            biggest = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
            outer_mask = (lbls == biggest).astype(np.uint8)
            # Fill any remaining enclosed gaps
            cnts, _ = cv2.findContours(outer_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            filled_outer = np.zeros_like(outer_mask)
            cv2.drawContours(filled_outer, cnts, -1, 1, thickness=cv2.FILLED)
            outer_alpha = np.where(filled_outer > 0, np.maximum(outer_alpha, 255 * filled_outer), 0).astype(np.uint8)
    else:
        outer_alpha = mask_pad.copy()

    # Composite original art cleanly over the warm white die-cut cardstock backing
    card = np.zeros_like(rgb_pad, dtype=np.float32)
    card[:, :, 0] = border_color[0]
    card[:, :, 1] = border_color[1]
    card[:, :, 2] = border_color[2]

    # Soft alpha blend of original foreground onto white cardstock
    fg_a = (alpha_pad.astype(np.float32) / 255.0)[:, :, None]
    # Only use fg_a inside clean_mask region to avoid halo noise
    fg_a = fg_a * ((mask_pad > 0).astype(np.float32)[:, :, None])
    comp_rgb = (rgb_pad.astype(np.float32) * fg_a + card * (1.0 - fg_a)).clip(0, 255).astype(np.uint8)

    out_rgba = np.dstack([comp_rgb, outer_alpha])

    # Tight-crop to non-zero outer_alpha + uniform padding
    ys, xs = np.where(outer_alpha > 16)
    if len(xs) == 0 or len(ys) == 0:
        raise RuntimeError("Standee cutout produced an empty alpha mask")
    x0 = max(0, int(xs.min()) - padding_px)
    x1 = min(out_rgba.shape[1], int(xs.max()) + 1 + padding_px)
    y0 = max(0, int(ys.min()) - padding_px)
    y1 = min(out_rgba.shape[0], int(ys.max()) + 1 + padding_px)
    cropped = out_rgba[y0:y1, x0:x1]

    # Extract smoothed outer contour polygon in normalized UV coordinates (u: 0..1 left->right, v: 0..1 bottom->top)
    ch, cw = cropped.shape[:2]
    bin_crop = (cropped[:, :, 3] > 128).astype(np.uint8)
    contours, _ = cv2.findContours(bin_crop, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    largest = max(contours, key=cv2.contourArea)
    peri = cv2.arcLength(largest, True)
    approx = cv2.approxPolyDP(largest, 0.0022 * peri, True)
    # Ensure CCW winding in UV space (u right, v up)
    uv_poly = []
    for pt in approx[:, 0, :]:
        u = float(pt[0]) / float(cw)
        v = 1.0 - (float(pt[1]) / float(ch))
        uv_poly.append([round(u, 5), round(v, 5)])

    # Check signed area in UV space; flip if CW
    area = 0.0
    n = len(uv_poly)
    for i in range(n):
        x_a, y_a = uv_poly[i]
        x_b, y_b = uv_poly[(i + 1) % n]
        area += (x_a * y_b - x_b * y_a)
    if area < 0:
        uv_poly.reverse()

    return Image.fromarray(cropped, mode="RGBA"), uv_poly


def main() -> None:
    ap = argparse.ArgumentParser(description="Create a die-cut 2.5D cardboard standee PNG + contour JSON")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--prompt", help="FLUX.1 schnell prompt to generate a 2D cartoon character/prop")
    src.add_argument("--input", help="Path to an existing 2D PNG/JPG character or prop")
    ap.add_argument("--out", required=True, help="Output RGBA PNG path")
    ap.add_argument("--raw-prompt", action="store_true", help="Do not append standee cartoon style suffix")
    ap.add_argument("--width", type=int, default=1024, help="FLUX generation width (default 1024)")
    ap.add_argument("--height", type=int, default=1024, help="FLUX generation height (default 1024)")
    ap.add_argument("--seed", type=int, default=-1, help="Random seed (-1 for random)")
    ap.add_argument("--steps", type=int, default=4, help="FLUX schnell steps (default 4)")
    ap.add_argument("--rembg-model", default="birefnet-general", help="rembg model name")
    ap.add_argument("--border-px", type=int, default=22, help="White die-cut sticker border width in px (0 to disable)")
    ap.add_argument("--border-color", default="#F7F4EC", help="Hex color for die-cut border (default #F7F4EC)")
    ap.add_argument("--padding-px", type=int, default=12, help="Transparent padding around die-cut edge")
    ap.add_argument("--skip-rembg", action="store_true", help="Skip rembg if input already has clean alpha")
    ap.add_argument("--free-comfy-vram", action="store_true", help="Unload ComfyUI models after generating")
    args = ap.parse_args()

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seed = args.seed if args.seed >= 0 else random.randint(1, 2147483646)

    if args.prompt:
        full_prompt = args.prompt if args.raw_prompt else (args.prompt.strip() + STYLE_SUFFIX)
        print(f"[standee] Generating with FLUX.1 schnell: {full_prompt}", file=sys.stderr)
        img = generate_flux_schnell(full_prompt, args.width, args.height, seed, steps=args.steps)
        if args.free_comfy_vram:
            free_comfy_vram()
    else:
        img = Image.open(args.input).convert("RGBA")

    if not args.skip_rembg:
        try:
            from rembg import new_session, remove
        except ImportError as e:
            raise SystemExit("rembg is required unless you pass --skip-rembg. pip install -r requirements-studio.txt") from e
        print(f"[standee] Running rembg ({args.rembg_model})...", file=sys.stderr)
        sess = new_session(args.rembg_model)
        img = remove(img, session=sess).convert("RGBA")

    border_rgb = parse_hex_color(args.border_color)
    standee_img, uv_poly = build_diecut_standee(
        img,
        border_px=args.border_px,
        border_color=border_rgb,
        padding_px=args.padding_px,
    )
    standee_img.save(out_path, format="PNG")

    contour_path = out_path.with_suffix(".contour.json")
    meta = {
        "image": out_path.name,
        "width": standee_img.width,
        "height": standee_img.height,
        "aspect": round(standee_img.width / standee_img.height, 5),
        "border_px": args.border_px,
        "border_color": args.border_color,
        "seed": seed,
        "contour_uv": uv_poly,
    }
    contour_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[standee] Saved {out_path} ({standee_img.width}x{standee_img.height}, {len(uv_poly)} contour verts)", file=sys.stderr)
    print(str(out_path))


if __name__ == "__main__":
    main()
