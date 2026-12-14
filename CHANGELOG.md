# Changelog

## 0.1.0

- First public cut of KoiKit. The command-line tool is `kstudio.py`.
- Logoswap and framed PNGs use Pillow's default compression.
- `compress_level=1` was tested and rejected. On real hardware it was about 1.12x faster and the files were about 84% bigger.
- Sample blanks and logos are drawn by `scripts/make_demo_assets.py`. They are fictional. This repo does not ship client artwork, model weights, or third-party binaries.
