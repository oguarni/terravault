#!/usr/bin/env bash
# Build the runtime architecture plate in Portuguese and English, then copy the
# PNG and SVG of each into the portfolio repository.

set -euo pipefail

export LC_ALL=C
export TZ=UTC
export SOURCE_DATE_EPOCH=1704067200
umask 022

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="${SCRIPT_DIR}/terravault-runtime-architecture-v7.tex"
OUTPUT_DIR="${DIAGRAM_OUTPUT_DIR:-${SCRIPT_DIR}/../../../oguarni.github.io/assets/img}"
STEM="terravault-runtime-architecture"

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

WORK_DIR="$(mktemp -d)"
trap 'rm -rf -- "${WORK_DIR:?}"' EXIT

build_language() {
    local lang="$1"
    local job="${STEM}-${lang}"
    local base="${WORK_DIR}/${job}"
    local peak

    if ! pdflatex -interaction=nonstopmode -halt-on-error \
        -output-directory="${WORK_DIR}" -jobname="${job}" \
        "\def\diaglang{${lang}}\input{${SOURCE}}" >"${base}.out" 2>&1; then
        printf 'pdflatex failed for %s:\n' "${job}" >&2
        grep -A 6 '^!' "${base}.out" >&2 || tail -n 20 "${base}.out" >&2
        return 1
    fi

    # An overfull box is a clipped label, so any warning fails the build.
    if grep -E 'Warning:|Overfull|Underfull|Missing character' "${base}.log" >&2; then
        printf 'LaTeX emitted warnings for %s\n' "${job}" >&2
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

build_language pt & pt_pid=$!
build_language en & en_pid=$!
failed=0
wait "${pt_pid}" || failed=1
wait "${en_pid}" || failed=1
if ((failed)); then
    exit 1
fi

# Copy only after both languages succeed, so they cannot drift apart.
for lang in pt en; do
    cp "${WORK_DIR}/${STEM}-${lang}.png" "${WORK_DIR}/${STEM}-${lang}.svg" "${OUTPUT_DIR}/"
done
printf 'Wrote %s-{pt,en}.{png,svg} to %s\n' "${STEM}" "${OUTPUT_DIR}"
printf 'Next, in the portfolio: python3 scripts/optimize_images.py --only runtime\n'
