#!/usr/bin/env bash
# Build a single self-contained executable: build/jdh-<version>
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

APP=jdh
PKG=src/jaba_da_hat
command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/" >&2; exit 1; }

# 1. version: pyproject.toml and the package must agree
VERSION=$(sed -n 's/^version *= *"\(.*\)"/\1/p' pyproject.toml | head -1)
PKG_VERSION=$(sed -n 's/^__version__ *= *"\(.*\)"/\1/p' "$PKG/__init__.py")
[[ -n "$VERSION" ]] || { echo "cannot read version from pyproject.toml" >&2; exit 1; }
if [[ "$VERSION" != "$PKG_VERSION" ]]; then
    echo "version mismatch: pyproject.toml=$VERSION, $PKG/__init__.py=$PKG_VERSION" >&2
    exit 1
fi
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-+].*)?$ ]] || { echo "not a SemVer version: $VERSION" >&2; exit 1; }

# 2. inputs the binary depends on
[[ -f assets/app-icon.png ]] || { echo "missing assets/app-icon.png" >&2; exit 1; }
ls "$PKG"/qml/*.qml >/dev/null

# 3. build-only dependencies live in their own group, inside the project venv
uv sync --quiet --group build

# 3b. never ship a binary with a dependency that has a known vulnerability
tools/audit.sh || { echo "known vulnerabilities in dependencies — update them (uv lock --upgrade-package …)" >&2; exit 1; }

# 4. regenerate the scaled icons bundled with the package
QT_QPA_PLATFORM=offscreen uv run --quiet python tools/gen_icons.py >/dev/null

# 5. clean leftovers of an interrupted build
WORK=build/.nuitka
rm -rf "$WORK"
mkdir -p build

# slixmpp loads its plugins by name at runtime: ask a client which ones it uses — see docs/comments-details.md [19].
XMPP_MODULES=$(uv run --quiet python - <<'PY' 2>/dev/null
import asyncio, sys
asyncio.set_event_loop(asyncio.new_event_loop())
from jaba_da_hat.backend import xmpp
from jaba_da_hat.config import Settings
xmpp._Client(None, Settings(jid="a@b", password="-"), None).init_plugins()
names = {".".join(m.split(".")[:3]) for m in sys.modules
         if m.startswith(("slixmpp.plugins.", "slixmpp.features.")) and m.count(".") >= 2}
print(" ".join(f"--include-package={n}" for n in sorted(names)))
PY
)
[[ $XMPP_MODULES == *xep_0030* ]] || { echo "could not list the slixmpp plugins" >&2; exit 1; }

OUT="build/$APP-$VERSION"
echo "building $OUT …"
# QML and icons are loaded by path at runtime, so they're bundled explicitly — see docs/comments-details.md [6].
# xmlschema (OMEMO stanza validation) reads its XSD files at runtime, so its data goes in too.
uv run --quiet python -m nuitka \
    --mode=app \
    --python-flag=-m \
    --enable-plugin=pyside6 \
    --include-qt-plugins=qml,platformthemes,wayland-shell-integration,wayland-decoration-client,wayland-graphics-integration-client,platforminputcontexts \
    --include-package=jaba_da_hat \
    $XMPP_MODULES \
    --include-package-data=xmlschema \
    --include-data-dir="$PKG/qml=jaba_da_hat/qml" \
    --include-data-dir="$PKG/resources=jaba_da_hat/resources" \
    --linux-app-icon=assets/app-icon.png \
    --product-name=jaba-da-hat \
    --product-version="$VERSION" \
    --file-version="$VERSION" \
    --onefile-tempdir-spec="{CACHE_DIR}/jaba-da-hat/$VERSION" \
    --output-dir="$WORK" \
    --output-filename="$APP-$VERSION" \
    --assume-yes-for-downloads \
    --quiet \
    "$PKG"

mv -f "$WORK/$APP-$VERSION" "$OUT"
chmod +x "$OUT"
rm -rf "$WORK"
# older binaries only invite starting the wrong version by accident (tab completion); the one the
# registered launcher points at stays until the new binary has re-registered itself
REGISTERED=$(sed -n 's/^Exec=//p' "${XDG_DATA_HOME:-$HOME/.local/share}/applications/jaba-da-hat.desktop" 2>/dev/null | head -1)
for old in build/"$APP"-*; do
    [[ -f $old && $old != "$OUT" && $(readlink -f "$old") != "$REGISTERED" ]] && { rm -f "$old"; echo "removed old $old"; }
done

# 6. smoke test: the binary must at least report its version
# in a throw-away cache: a running copy of the same version keeps its unpacked files busy in ~/.cache
SMOKE_CACHE=$(mktemp -d)
XDG_CACHE_HOME="$SMOKE_CACHE" "./$OUT" --version
rm -rf "$SMOKE_CACHE"
echo "done: $OUT  ($(du -h "$OUT" | cut -f1))"
echo "install for your user (~/.local/bin/jdh, launcher, icon) with:  ./$OUT --register"
