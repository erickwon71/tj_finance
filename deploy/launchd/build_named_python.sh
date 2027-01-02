#!/bin/bash
# Build named Python launchers so macOS shows each job by purpose instead of "python".
#
# Why not a symlink: the framework python re-executes Python.app, so Activity Monitor still
# shows "Python". These launchers load the same Python library in-process, keep the venv
# (they live in .venv/bin next to pyvenv.cfg), and stay under their own name.
#
# Re-run after recreating a venv or changing its Python minor version.
# Usage: build_named_python.sh <venv-dir> <name> [<name> ...]
set -euo pipefail

[ $# -ge 2 ] || { echo "usage: $0 <venv-dir> <name> [<name> ...]" >&2; exit 2; }
VENV="$(cd "$1" && pwd)"; shift

BASE="$("$VENV/bin/python" -c 'import sys; print(sys.base_prefix)')"   # .../Python*.framework/Versions/X.Y
LIB=""
for c in "$BASE/Python3" "$BASE/Python"; do [ -f "$c" ] && LIB="$c" && break; done
[ -n "$LIB" ] || { echo "no framework library under $BASE" >&2; exit 1; }
RPATH="$(cd "$BASE/../../.." && pwd)"   # directory that holds the .framework

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/launcher.c" <<'C'
int Py_BytesMain(int argc, char **argv);
int main(int argc, char **argv) { return Py_BytesMain(argc, argv); }
C

for name in "$@"; do
  clang "$TMP/launcher.c" "$LIB" -Wl,-rpath,"$RPATH" -o "$TMP/$name"
  got="$(cp "$TMP/$name" "$VENV/bin/.$name.new" && "$VENV/bin/.$name.new" -c 'import sys; print(sys.prefix)')"
  [ "$got" = "$VENV" ] || { rm -f "$VENV/bin/.$name.new"; echo "$name: wrong prefix $got" >&2; exit 1; }
  mv -f "$VENV/bin/.$name.new" "$VENV/bin/$name"
  echo "built $VENV/bin/$name"
done
