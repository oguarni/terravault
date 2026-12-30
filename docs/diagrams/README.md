# Runtime architecture diagram

`terravault-runtime-architecture-v7.tex` is the TikZ source for the runtime plate
in my portfolio. Panel A is the Docker Compose deployment. Panel B is the scan
pipeline, which the API and the CLI share. The comment at the top of the drawing
lists the file behind each claim, and what I left out because the code does not
back it at runtime. If one of those files changes, check the plate and rebuild it.

## Build

```bash
./build.sh
cd ../../../oguarni.github.io && python3 scripts/optimize_images.py --only runtime
```

`build.sh` compiles Portuguese and English, then copies a 3121px PNG and an SVG of
each into `../../../oguarni.github.io/assets/img/`. Nothing is copied unless both
languages pass. `optimize_images.py` compresses the PNGs, cuts the WebP widths and
makes the SVGs fit the window. To try a build without touching the portfolio, set
`DIAGRAM_OUTPUT_DIR` to another existing directory.

On Debian, Ubuntu and Mint:

```bash
sudo apt install texlive-latex-extra texlive-pictures texlive-fonts-extra \
    dvisvgm poppler-utils imagemagick inkscape
```

## Checks

The build fails on either of these:

- **Any LaTeX warning.** An overfull box is a label too long for its node.
- **An SVG that differs from the PNG.** Inkscape's PDF import once dropped
  ligature glyphs from this plate and still exited 0. `dvisvgm` now makes the SVG,
  and Inkscape only rasterises it for the comparison. The score is the largest
  local difference: about 0.07 for a correct SVG, 0.19 or more in every trial with
  one element removed. The limit is 0.12.

## Editing

- Nothing warns when two boxes overlap, so look at both languages after a change.
- The PNG has a fixed width. A wider canvas shrinks the text, extra height does not.
- There is no legend. A line that is not solid needs a label that says what it is.
