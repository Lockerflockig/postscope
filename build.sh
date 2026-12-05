#!/usr/bin/env bash
# PostScope build script for Linux and macOS
#   ./build.sh              full build: core binary + UI + app bundles
#   ./build.sh --core-only  only build the core binary (for development)
#   ./build.sh --skip-core  reuse an existing core binary
#   ./build.sh --bundles deb,appimage   pass bundle types to tauri (default: all for this OS)
set -euo pipefail
cd "$(dirname "$0")"

CORE_ONLY=0; SKIP_CORE=0; BUNDLES=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --core-only) CORE_ONLY=1 ;;
    --skip-core) SKIP_CORE=1 ;;
    --bundles) BUNDLES="$2"; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
  shift
done

step() { printf '\n\033[36m==> %s\033[0m\n' "$1"; }
fail() { printf '\033[31mERROR: %s\033[0m\n' "$1"; exit 1; }

# ---------- tool checks ----------
step "Checking tools"
PY=""
for c in python3.14 python3.13 python3.12 python3 python; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[[ -n "$PY" ]] || fail "Python >= 3.12 not found"
"$PY" -c 'import venv, ensurepip' 2>/dev/null || fail "Python venv module missing (Debian/Ubuntu: sudo apt install python3-venv)"
echo "Python: $($PY --version)"

if [[ $CORE_ONLY -eq 0 ]]; then
  command -v node >/dev/null || fail "Node.js not found"
  command -v cargo >/dev/null || fail "Rust/cargo not found (https://rustup.rs)"
  echo "Node: $(node --version)  Rust: $(rustc --version)"

  if [[ "$(uname)" == "Linux" ]]; then
    if ! pkg-config --exists webkit2gtk-4.1 2>/dev/null; then
      echo
      echo "WebKitGTK 4.1 development packages are missing. Install them with:"
      echo "  Debian/Ubuntu: sudo apt install libwebkit2gtk-4.1-dev build-essential curl wget file libxdo-dev libssl-dev libayatana-appindicator3-dev librsvg2-dev"
      echo "  Fedora:        sudo dnf install webkit2gtk4.1-devel openssl-devel curl wget file libappindicator-gtk3-devel librsvg2-devel libxdo-devel && sudo dnf group install c-development"
      echo "  Arch:          sudo pacman -S --needed webkit2gtk-4.1 base-devel curl wget file openssl appmenu-gtk-module libappindicator-gtk3 librsvg xdotool"
      echo "  openSUSE:      sudo zypper in webkit2gtk3-devel libopenssl-devel curl wget file libappindicator3-1 librsvg-devel && sudo zypper in -t pattern devel_basis"
      fail "system packages missing"
    fi
  fi
fi

# ---------- UI (first: it gets bundled into the core for headless mode) ----------
if [[ $CORE_ONLY -eq 0 || ! -f dist/index.html ]] && command -v npm >/dev/null; then
  step "Installing npm packages and building the UI"
  if [[ -f package-lock.json ]]; then npm ci; else npm install; fi
  npm run build
fi

# ---------- core ----------
TRIPLE="$(rustc -vV 2>/dev/null | sed -n 's/^host: //p')"
[[ -n "$TRIPLE" ]] || TRIPLE="$(uname -m)-unknown-linux-gnu"
SIDECAR="src-tauri/binaries/postscope-core-$TRIPLE"
if [[ $SKIP_CORE -eq 0 ]]; then
  step "Building the core (Python venv + PyInstaller)"
  [[ -x core/.venv/bin/python ]] || "$PY" -m venv core/.venv
  core/.venv/bin/python core/pycheck.py
  core/.venv/bin/python -m pip install --upgrade pip --quiet
  core/.venv/bin/python -m pip install -r core/requirements.txt --quiet
  (cd core && .venv/bin/pyinstaller --noconfirm --clean --distpath dist --workpath build postscope-core.spec)
  mkdir -p src-tauri/binaries
  cp core/dist/postscope-core "$SIDECAR"
  echo "Core: $SIDECAR"
fi
if [[ $CORE_ONLY -eq 1 ]]; then printf '\n\033[32mDone (core only).\033[0m\n'; exit 0; fi
[[ -f "$SIDECAR" ]] || fail "$SIDECAR is missing - build without --skip-core"

# ---------- app ----------
step "Building the Tauri app"
if [[ -n "$BUNDLES" ]]; then npx tauri build --bundles "$BUNDLES"; else npx tauri build; fi

printf '\n\033[32mDone.\033[0m Packages:\n'
find src-tauri/target/release/bundle -maxdepth 2 -type f \( -name '*.deb' -o -name '*.rpm' -o -name '*.AppImage' -o -name '*.dmg' \) | sed 's/^/  /'
echo "Run without installing: src-tauri/target/release/postscope"
