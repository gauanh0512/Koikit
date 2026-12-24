# Changelog

## 0.2.0

- Studio video tools: `diorama-studio/` (standee cutout, Blender Cycles diorama render, VO/foley/music assemble), `motion-studio/optical_flow_tracker.py`, `motion-studio/beat_drop_detector.py`, `motion-studio/sovyre_cards_reel.py`.
- Showcase stills in `docs/img/` for the laser-etched rocks glass, the tracked callout, the diorama reel, and the glassmorphism reel.
- Optional packages live in `requirements-studio.txt`. Core `requirements.txt` is unchanged.
- Machine-specific studio paths were replaced with `PATH`, relative defaults, and `KSTUDIO_LOCK`.

## 0.1.0

- First public cut of KoiKit. The command-line tool is `kstudio.py`.
- Logoswap and framed PNGs use Pillow's default compression.
- `compress_level=1` was tested and rejected. On real hardware it was about 1.12x faster and the files were about 84% bigger.
- Promo captions wrap onto extra lines (and shrink if a single word still does not fit) so the text stays inside the frame with a margin. The reel sample caption was clipped on both sides.
- Sample blanks and logos are drawn by `scripts/make_demo_assets.py`. They are fictional. This repo does not ship client artwork, model weights, or third-party binaries.
