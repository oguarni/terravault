#!/usr/bin/env bash
# Build the three TerraVault plates in Portuguese and English, then copy the PNG
# and SVG of each into the portfolio repository.

set -euo pipefail

export LC_ALL=C
export TZ=UTC
export SOURCE_DATE_EPOCH=1704067200
umask 022

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT_DIR="${DIAGRAM_OUTPUT_DIR:-${SCRIPT_DIR}/../../../oguarni.github.io/assets/img}"
# Published name and source of each plate.
declare -A PLATES=(
    [terravault-layered-architecture]=terravault-layered-architecture.tex
    [terravault-hybrid-data-flow]=terravault-hybrid-data-flow.tex
    [terravault-runtime-architecture]=terravault-runtime-architecture-v7.tex
)

for command_name in pdflatex pdftoppm convert dvisvgm inkscape; do
    if ! command -v "${command_name}" >/dev/null 2>&1; then
        printf 'Required command not found: %s\n' "${command_name}" >&2
        exit 1
    fi
done

if [[ ! -d "${OUTPUT_DIR}" ]]; then
    printf 'Output directory not found: %s\n' "${OUTPUT_DIR}" >&2
    exit 1
fi
OUTPUT_DIR="$(cd "${OUTPUT_DIR}" && pwd)"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf -- "${WORK_DIR:?}"' EXIT

build_plate() {
    local stem="$1" lang="$2"
    local job="${stem}-${lang}"
    local base="${WORK_DIR}/${job}"
    local peak

    if ! pdflatex -interaction=nonstopmode -halt-on-error \
        -output-directory="${WORK_DIR}" -jobname="${job}" \
        "\def\diaglang{${lang}}\input{${PLATES[${stem}]}}" >"${base}.out" 2>&1; then
        printf 'pdflatex failed for %s:\n' "${job}" >&2
        grep -A 6 '^!' "${base}.out" >&2 || tail -n 20 "${base}.out" >&2
        return 1
    fi

    # An overfull box is a clipped label, so any warning fails the build.
    if grep -E 'Warning:|Overfull|Underfull|Missing character' "${base}.log" >&2; then
        printf 'LaTeX emitted warnings for %s\n' "${job}" >&2
        return 1
    elif [[ $? -ne 1 ]]; then
        printf 'Cannot read the LaTeX log of %s\n' "${job}" >&2
        return 1
    fi

    pdftoppm -png -singlefile -scale-to-x 3121 -scale-to-y -1 "${base}.pdf" "${base}" || return 1

    # dvisvgm rather than Inkscape, whose PDF import drops ligature glyphs and
    # still exits 0. --no-fonts writes the glyphs as paths.
    dvisvgm --pdf --page=1 --no-fonts --verbosity=3 --output="${base}.svg" "${base}.pdf" || return 1

    # Compare the SVG with the raster of the same PDF. The first blur removes the
    # antialiasing difference between the two rasterisers. The score is the worst
    # spot rather than the average, which hides a lost glyph on a plate this size.
    inkscape "${base}.svg" --export-type=png --export-width=1200 \
        --export-filename="${base}-svgcheck.png" >/dev/null 2>&1 || return 1
    peak="$(convert \
        \( "${base}-svgcheck.png" -background white -alpha remove -alpha off \) \
        \( "${base}.png" -resize 1200x -alpha off \) \
        -blur 0x1.2 -compose difference -composite -colorspace Gray -blur 0x2 \
        -format '%[fx:maxima]' info:)" || return 1
    if ! awk -v value="${peak}" \
        'BEGIN { exit !(value ~ /^[0-9.]+(e-?[0-9]+)?$/ && value + 0 <= 0.12) }'; then
        printf 'SVG does not match the rendered page for %s (peak difference %s)\n' \
            "${job}" "${peak}" >&2
        return 1
    fi
    printf '%s: SVG matches the page (peak difference %s)\n' "${job}" "${peak}"
}

# The sources load style.tex by name.
cd "${SCRIPT_DIR}"

failed=0
for lang in pt en; do
    pids=()
    for stem in "${!PLATES[@]}"; do
        build_plate "${stem}" "${lang}" &
        pids+=("$!")
    done
    for pid in "${pids[@]}"; do
        wait "${pid}" || failed=1
    done
done
if ((failed)); then
    exit 1
fi

# Copy only after every build succeeds.
for stem in "${!PLATES[@]}"; do
    for lang in pt en; do
        cp "${WORK_DIR}/${stem}-${lang}.png" "${WORK_DIR}/${stem}-${lang}.svg" "${OUTPUT_DIR}/"
    done
done
printf 'Wrote %s plates in pt and en to %s\n' "${#PLATES[@]}" "${OUTPUT_DIR}"
printf 'Next, in the portfolio: python3 scripts/optimize_images.py --only terravault\n'
