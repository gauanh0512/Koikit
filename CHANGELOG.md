# Changelog

## 0.1.0

- First public cut of KoiKit. The command-line tool is `kstudio.py`.
- Logoswap and framed PNGs use Pillow's default compression.
- `compress_level=1` was tested and rejected. On real hardware it was about 1.12x faster and the files were about 84% bigger.
- Promo captions wrap onto extra lines (and shrink if a single word still does not fit) so the text stays inside the frame with a margin. The reel sample caption was clipped on both sides.
- Sample blanks and logos are drawn by `scripts/make_demo_assets.py`. They are fictional. This repo does not ship client artwork, model weights, or third-party binaries.
