# Changelog

## 0.1.0

- First public cut of KoiKit. The command-line tool is `kstudio.py`.
- Logoswap and framed PNGs save with Pillow `compress_level=1`. The PNG is still lossless. In the author's test on synthetic images, logoswap was about 1.8x faster. The files are larger.
- Sample blanks and logos are drawn by `scripts/make_demo_assets.py`. They are fictional. This repo does not ship client artwork, model weights, or third-party binaries.
