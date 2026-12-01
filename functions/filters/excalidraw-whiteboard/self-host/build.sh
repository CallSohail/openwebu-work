#!/usr/bin/env bash
# Builds the whiteboard's editor (Excalidraw, React and the Mermaid converter) for the function to
# serve itself. Needs Node 18+ and access to the npm registry once.
#
#   ./build.sh [output folder]     # default: ./dist
#
# Then copy the folder to <DATA_DIR>/excalidraw-whiteboard on the Open WebUI server (or set the
# ASSETS_DIR valve to where you put it). See ../README.md.
set -euo pipefail
cd "$(dirname "$0")"
out="${1:-dist}"

if [ -f package-lock.json ]; then npm ci --no-audit --no-fund --silent; else npm install --no-audit --no-fund --silent; fi
rm -rf "$out"
npx esbuild react.js react-dom-client.js excalidraw.js --bundle --splitting --format=esm --minify \
  --target=es2020 --outdir="$out" --define:process.env.NODE_ENV='"production"' --log-level=warning
node localize.mjs "$out"
cp node_modules/@excalidraw/excalidraw/dist/prod/index.css "$out/index.css"
cp -r node_modules/@excalidraw/excalidraw/dist/prod/fonts "$out/fonts"
echo "built $out: $(du -sh "$out" | cut -f1), $(find "$out" -type f | wc -l) files"
