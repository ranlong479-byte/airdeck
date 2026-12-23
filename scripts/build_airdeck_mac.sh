#!/usr/bin/env bash
# Build AirDeck.app for Apple Silicon macOS with bundled embedded Tailscale (`airdeck-tsnet`)
# and custom AirDeck app icon.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> [1/4] Building embedded Tailscale (tsnet) sidecar..."
if [[ ! -x "$ROOT/tsnet-bridge/airdeck-tsnet" ]]; then
  if ! command -v go >/dev/null 2>&1; then
    echo "error: Go is required to compile tsnet-bridge/airdeck-tsnet (brew install go)" >&2
    exit 1
  fi
  (cd "$ROOT/tsnet-bridge" && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o airdeck-tsnet .)
fi
mkdir -p "$HOME/.airdeck/bin"
cp "$ROOT/tsnet-bridge/airdeck-tsnet" "$HOME/.airdeck/bin/airdeck-tsnet"
chmod +x "$HOME/.airdeck/bin/airdeck-tsnet"

echo "==> [2/4] Building Python brain (.venv) + base macOS app..."
make app

echo "==> [3/4] Packaging AirDeck.app with custom icon and bundled Tailscale sidecar..."
SRC_APP="$ROOT/app/build/Freefall.app"
DST_APP="$ROOT/app/build/AirDeck.app"
rm -rf "$DST_APP"
cp -R "$SRC_APP" "$DST_APP"

cp "$ROOT/tsnet-bridge/airdeck-tsnet" "$DST_APP/Contents/MacOS/airdeck-tsnet"
chmod +x "$DST_APP/Contents/MacOS/airdeck-tsnet"

ICON_PNG="$ROOT/src/freefall/assets/airdeck-icon-macos-1024.png"
if [[ ! -f "$ICON_PNG" ]]; then
  ICON_PNG="$ROOT/src/freefall/assets/airdeck-icon-1024.png"
fi
if [[ -f "$ICON_PNG" ]] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICONSET="$(mktemp -d)/AirDeck.iconset"
  mkdir -p "$ICONSET"
  for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$ICON_PNG" --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
    sz2=$((sz * 2))
    sips -z "$sz2" "$sz2" "$ICON_PNG" --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$DST_APP/Contents/Resources/AppIcon.icns"
  /usr/libexec/PlistBuddy -c "Set :CFBundleIconFile AppIcon" "$DST_APP/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string AppIcon" "$DST_APP/Contents/Info.plist"
fi

/usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName AirDeck" "$DST_APP/Contents/Info.plist" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string AirDeck" "$DST_APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleName AirDeck" "$DST_APP/Contents/Info.plist" 2>/dev/null || true

# Re-sign ad-hoc so macOS accepts the modified bundle locally.
codesign --force --deep --sign - "$DST_APP" 2>/dev/null || true

echo "==> [4/4] Done!"
echo "  App bundle : $DST_APP"
echo "  Next step  : open \"$DST_APP\" && bash scripts/airdeck-up.sh"
