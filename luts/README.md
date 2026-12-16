# ./luts — your own LUTs (not committed)

Drop `.cube` or HaldCLUT `.png` files here. A preset whose `lut.file` matches a
file name here uses it before the bundled `assets/luts` copy (`pink_fade.cube`
and `pink_fade.png` are interchangeable).

The G'MIC "Others" presets RetroCam knows about have no clear redistribution
licence, so they are fetched by you, for personal use, and never committed:

    python3 tools/gmic_presets.py           # what to fetch and where from
    python3 tools/gmic_presets.py --fetch   # download them here

Everything in this folder except this README is gitignored.
