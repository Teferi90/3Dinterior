#!/usr/bin/env bash
# Build LibreDWG's dwg2dxf from source (Linux / WSL / cloud dev containers).
# Usage: tools/setup_libredwg.sh [install_prefix]   (default: $HOME/.local)
# After install, dwg2dxf is at <prefix>/bin/dwg2dxf. Set libredwg_dwg2dxf in
# config/settings.toml or put <prefix>/bin on PATH.
# Needs: git, gcc, make, autoconf, automake, libtool, texinfo (apt install build-essential autoconf automake libtool texinfo).
set -euo pipefail

PREFIX="${1:-$HOME/.local}"
REF="${LIBREDWG_REF:-0.15}"   # 0.13.x output fails ezdxf.recover; 0.15 verified on both real drawings
WORK="${LIBREDWG_BUILD_DIR:-$(mktemp -d)}"

if command -v dwg2dxf >/dev/null 2>&1; then
  echo "dwg2dxf already on PATH: $(command -v dwg2dxf)"
  exit 0
fi

git clone --depth 1 --branch "$REF" https://github.com/LibreDWG/libredwg.git "$WORK/libredwg"
cd "$WORK/libredwg"
git submodule update --init --depth 1 jsmn
sh ./autogen.sh
# Newer compilers turn some upstream warnings into errors; drop -Werror.
./configure --prefix="$PREFIX" --disable-bindings --disable-docs --disable-werror || \
  ./configure --prefix="$PREFIX" --disable-bindings --disable-docs
find . -name Makefile -exec sed -i 's/-Werror[^ ]*//g' {} +
make -j"$(nproc)"
make install
echo "Installed: $PREFIX/bin/dwg2dxf"
