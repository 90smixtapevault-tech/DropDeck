#!/bin/bash
# Installs DropDeck into your user folder and creates ~/Applications/DropDeck.app. No sudo.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
BASE="$HOME/Library/Application Support/DropDeck"
APP="$HOME/Applications/DropDeck.app"

[ "$(uname -m)" = "arm64" ] || { echo "This needs an Apple Silicon Mac."; exit 1; }
PY=""
for v in 3.12 3.13 3.11; do
  for c in "$(command -v python$v || true)" "/opt/homebrew/bin/python$v" "/Library/Frameworks/Python.framework/Versions/$v/bin/python$v"; do
    if [ -n "$c" ] && [ -x "$c" ]; then PY="$c"; break 2; fi
  done
done
[ -n "$PY" ] || { echo "Install Python 3.12 from https://www.python.org/downloads/macos/ then run this again."; exit 1; }
echo "Using $PY"

mkdir -p "$BASE" "$APP/Contents/MacOS"
rm -rf "$BASE/app"; mkdir -p "$BASE/app"
cp -R "$SRC/dropdeck" "$BASE/app/"
"$PY" -m venv "$BASE/venv"
"$BASE/venv/bin/pip" install --upgrade pip
"$BASE/venv/bin/pip" install -r "$SRC/requirements.txt"
if ! "$BASE/venv/bin/pip" install -r "$SRC/requirements-models.txt"; then
  echo; echo "WARNING: the AI model libraries failed to install. The app will run with basic mixing only."
  echo "Copy the error above and send it back to get it fixed."; echo
fi

cat > "$APP/Contents/MacOS/DropDeck" <<'RUN'
#!/bin/bash
BASE="$HOME/Library/Application Support/DropDeck"
cd "$BASE/app"
exec "$BASE/venv/bin/python" -m dropdeck >> "$BASE/dropdeck.log" 2>&1
RUN
chmod +x "$APP/Contents/MacOS/DropDeck"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>DropDeck</string>
<key>CFBundleIdentifier</key><string>local.dropdeck</string>
<key>CFBundleExecutable</key><string>DropDeck</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>LSArchitecturePriority</key><array><string>arm64</string></array>
</dict></plist>
PLIST
echo; echo "Done. Open $APP, then click 'Download models' once."
open -R "$APP"
