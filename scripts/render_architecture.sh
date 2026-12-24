#!/usr/bin/env bash
# Render docs/assets/architecture.gif from docs/architecture with Archify (https://github.com/tt-a1i/archify).
# Needs Node, Chrome and ffmpeg: scripts/render_architecture.sh <archify-checkout>
set -euo pipefail
archify=$(realpath "$1")/archify/bin/archify.mjs
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
for flow in catalogue updates alerts; do
  node "$archify" validate workflow "docs/architecture/$flow.workflow.json" --quality showcase
done
node "$archify" story video docs/architecture/architecture.story.json "$work/story.webm" --fps 30 --theme dark
# Light denoising removes video compression noise, which would otherwise bloat the GIF.
ffmpeg -y -loglevel error -i "$work/story.webm" -loop 0 -filter_complex \
  "fps=10,scale=1440:-1:flags=lanczos,hqdn3d=2:2:8:8,split[a][b];[a]palettegen=max_colors=96:stats_mode=full[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" \
  docs/assets/architecture.gif
