#!/bin/sh
# Render the public docs' system diagrams from docs/DIAGRAMS.md.
#
# docs/DIAGRAMS.md is the source of truth: each `## `<id>`` heading owns one
# mermaid block, and this renders each to frontend/public/diagrams/<id>.svg.
# Output is committed, so the website ships no runtime mermaid dependency.
#
#   ./tools/render_diagrams.sh              # all of them
#   ./tools/render_diagrams.sh orch svc      # just these, leaving the rest alone
#   ./tools/render_diagrams.sh --stamp-only  # re-stamp sizes, render nothing
#
# --stamp-only is for SVGs exported by hand from the Mermaid live editor and
# dropped into frontend/public/diagrams/. Those come out with width="100%" and no
# height, which leaves the file with no intrinsic size — the <img> then cannot
# reserve its box and the diagram fills its container instead of holding its own
# size. Stamping fixes that, and lets a long label show whole, without redrawing.
#
# Runs in the official mermaid-cli image, pinned by version.
#
# `overview` and `svc` come out with slightly different curves on every run, at the same size and with
# nothing visibly different. Render only what you changed, and `git checkout --` those two otherwise.
set -eu

IMAGE="ghcr.io/mermaid-js/mermaid-cli/mermaid-cli:12.0.0"

if [ -z "${IN_RENDERER:-}" ]; then
  ROOT="$(cd "$(dirname "$0")/.." && pwd)"
  exec docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -e IN_RENDERER=1 -v "$ROOT:/repo" --entrypoint sh "$IMAGE" \
    /repo/tools/render_diagrams.sh "$@"
fi

ROOT=/repo
OUT="$ROOT/frontend/public/diagrams"
CFG="$ROOT/mermaid.config.json"

STAMP_ONLY=0
if [ "${1:-}" = "--stamp-only" ]; then STAMP_ONLY=1; shift; fi
WANTED="$*"   # empty means all

mkdir -p "$OUT" /tmp/render /tmp/.config/fontconfig
# The image has no Arial, and its default font is wider, which makes every box too big. FreeSans has Arial's widths.
cat > /tmp/.config/fontconfig/fonts.conf <<'XML'
<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig><match target="pattern"><test name="family"><string>arial</string></test>
<edit name="family" mode="assign" binding="strong"><string>FreeSans</string></edit></match></fontconfig>
XML
cd /tmp/render

# Split docs/DIAGRAMS.md into one .mmd per diagram id.
node -e '
const fs = require("fs");
const md = fs.readFileSync(process.argv[1], "utf8");
const ids = [];
for (const m of md.matchAll(/^## `([a-z]+)`[^\n]*\n([\s\S]*?)(?=^## |$(?![\s\S]))/gm)) {
  const block = /```mermaid\n([\s\S]*?)\n```/.exec(m[2]);
  if (!block) continue;
  fs.writeFileSync(m[1] + ".mmd", block[1] + "\n");
  ids.push(m[1]);
}
if (!ids.length) { console.error("no mermaid blocks found"); process.exit(1); }
fs.writeFileSync("ids.txt", ids.join("\n") + "\n");  // trailing newline: `read` drops a final unterminated line
' "$ROOT/docs/DIAGRAMS.md"

while read -r id; do
  if [ -n "$WANTED" ] && ! printf '%s\n' $WANTED | grep -qx "$id"; then continue; fi
  [ "$STAMP_ONLY" = "1" ] && continue
  # -b white is load-bearing: without it mermaid emits a transparent SVG and the
  # parts classDef does not reach (clusters, edge labels, arrowheads) resolve
  # against the wrong ground. The panel that shows these is white.
  /home/mermaidcli/node_modules/.bin/mmdc -p /puppeteer-config.json -i "$id.mmd" -o "$OUT/$id.svg" -c "$CFG" -b white >/dev/null
  echo "rendered $id"
done < ids.txt

# mermaid-cli emits width="100%", which leaves the file with no intrinsic size —
# an <img> then cannot reserve its box before the SVG loads, and `max-w-full`
# reads as "fill the container", upscaling the small diagrams. Stamp the
# viewBox's own pixel size back on so each diagram renders at its natural size.
node -e '
const fs = require("fs");
const wanted = process.argv[2] ? process.argv[2].split(/\s+/) : null;
for (const id of fs.readFileSync("ids.txt", "utf8").trim().split("\n")) {
  if (wanted && !wanted.includes(id)) continue;
  const path = process.argv[1] + "/" + id + ".svg";
  if (!fs.existsSync(path)) { console.log(`${id}  (no svg, skipped)`); continue; }
  let s = fs.readFileSync(path, "utf8");
  const vb = /viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"/.exec(s);
  const w = Math.round(+vb[1]), h = Math.round(+vb[2]);
  // Matches whatever svg id the exporter used ("my-svg" from mermaid-cli,
  // "export-svg" from the live editor), and is a no-op once already stamped.
  s = s.replace(/^<svg id="([^"]*)" width="100%"( height="[^"]*")?/, `<svg id="$1" width="${w}" height="${h}"`)
       .replace(/style="max-width: *[\d.]+px; *background(-color)?: *[^;"]*;?"/, `style="background-color:#ffffff"`);
  // FreeSans is a hair narrower than the Arial a reader has, and a label wider than its box is cut off.
  const fit = "<style>foreignObject{overflow:visible}</style>";
  if (!s.includes(fit)) s = s.replace(/^<svg [^>]*>/, (tag) => tag + fit);
  fs.writeFileSync(path, s);
  console.log(`${id}  ${w}x${h}`);
}
' "$OUT" "$WANTED"

