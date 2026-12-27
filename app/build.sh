#!/bin/bash
# Builds TuneLift.app into ../dist. Apple silicon, macOS 14 or later.
#   ./build.sh            build and sign with the best certificate on this Mac
#   ./build.sh notarise   also have Apple notarise it, ready to send to someone else. Needs a "Developer ID
#                         Application" certificate, and once: xcrun notarytool store-credentials tunelift
#                         or an App Store Connect key in NOTARY_KEY_FILE, NOTARY_KEY_ID and NOTARY_ISSUER.
set -euo pipefail
cd "$(dirname "$0")"
ROOT=$(cd .. && pwd); WORK="$ROOT/build"; DIST="$ROOT/dist"; APP="$DIST/TuneLift.app"; PY="$ROOT/.venv/bin"
mkdir -p "$WORK" "$DIST"

find_identity() { security find-identity -v -p codesigning | awk -F'"' -v k="$1" '$2 ~ "^"k {print $2; exit}'; }
IDENTITY=$(find_identity "Developer ID Application"); STAMP=--timestamp
if [ -z "$IDENTITY" ]; then
  [ "${1:-}" = notarise ] && { echo "No Developer ID Application certificate on this Mac."; exit 1; }
  IDENTITY=$(find_identity "Apple Development"); STAMP=--timestamp=none
fi
echo "Signing as: ${IDENTITY:=-}"

"$PY/pyinstaller" --noconfirm --log-level ERROR --name tunelift-helper --onedir --console \
  --paths "$ROOT/src" --collect-data tunelift --distpath "$WORK/helper" --workpath "$WORK/pyi" --specpath "$WORK" helper.py & J1=$!
swift build -c release --arch arm64 --quiet & J2=$!
(swift icon.swift "$WORK/TuneLift.iconset" && iconutil -c icns "$WORK/TuneLift.iconset" -o "$WORK/TuneLift.icns") & J3=$!
wait $J1; wait $J2; wait $J3

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/Licences"
cp Info.plist "$APP/Contents/"
cp "$(swift build -c release --arch arm64 --show-bin-path)/TuneLift" "$APP/Contents/MacOS/"
cp "$WORK/TuneLift.icns" "$APP/Contents/Resources/"
cp -R "$WORK/helper/tunelift-helper" "$APP/Contents/Resources/helper"

# The app bundles GPL libraries, so it carries their licences and its own complete source.
cp "$ROOT/LICENSE" "$APP/Contents/Resources/Licences/TuneLift - LICENSE.txt"
"$PY/python" - "$APP/Contents/Resources/Licences" <<'PY'
import sys
from importlib.metadata import distributions
from pathlib import Path
out = Path(sys.argv[1])
for d in distributions():
    for f in d.files or []:
        if f.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")) and Path(d.locate_file(f)).is_file():
            (out / f"{d.metadata['Name']} {d.version} - {f.name}.txt").write_bytes(Path(d.locate_file(f)).read_bytes())
PY
tar -czf "$APP/Contents/Resources/Licences/TuneLift source.tar.gz" -C "$ROOT" --exclude .build --exclude __pycache__ \
  src tests app pyproject.toml uv.lock README.md LICENSE

# Sign from the inside out. Every library needs the same signature, or the hardened runtime refuses to load it.
find "$APP/Contents/Resources/helper" -type f -print0 | while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q Mach-O; then printf '%s\0' "$f"; fi
done | xargs -0 -n 40 codesign --force $STAMP --options runtime --sign "$IDENTITY" 2>&1 | grep -v 'replacing existing' || true
find "$APP/Contents/Resources/helper" -type d -name '*.framework' -print0 | xargs -0 -I{} codesign --force $STAMP --options runtime --sign "$IDENTITY" {} 2>&1 | grep -v 'replacing existing' || true
codesign --force $STAMP --options runtime --entitlements TuneLift.entitlements --sign "$IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"
"$APP/Contents/Resources/helper/tunelift-helper" selftest

if [ "${1:-}" = notarise ]; then
  ditto -c -k --keepParent "$APP" "$WORK/upload.zip"
  NOTARY=(--keychain-profile tunelift)
  [ -z "${NOTARY_KEY_FILE:-}" ] || NOTARY=(--key "$NOTARY_KEY_FILE" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER")
  xcrun notarytool submit "$WORK/upload.zip" "${NOTARY[@]}" --wait --timeout 40m
  xcrun stapler staple "$APP"
  spctl --assess --type execute --verbose "$APP"
fi
ditto -c -k --keepParent "$APP" "$DIST/TuneLift.zip"
du -sh "$APP" "$DIST/TuneLift.zip"
