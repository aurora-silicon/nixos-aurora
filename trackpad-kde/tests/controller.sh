#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
cd "$(dirname "$0")"
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
cat > "$dir/desktop" <<'BRIDGE'
#!/bin/sh
case "$1:$2" in
    event7:level) echo '{"level":"medium","error":"permission","force":"disabled"}' ;;
    event7:force) echo '{"level":"medium","force":"overview"}' ;;
    event7:) echo '{"level":"medium","force":"disabled"}' ;;
    *) echo '{}' ;;
esac
BRIDGE
chmod +x "$dir/desktop"
sed "s|@desktop@|$dir/desktop|" ../forceclick.h > "$dir/forceclick.h"
moc=$(pkg-config --variable=libexecdir Qt6Core)/moc
"$moc" "$dir/forceclick.h" -o "$dir/moc_forceclick.cpp"
"$moc" controller.cpp -o "$dir/controller.moc"
${CXX:-c++} -std=c++20 -fPIC -I"$dir" controller.cpp "$dir/moc_forceclick.cpp" \
    $(pkg-config --cflags --libs Qt6Test Qt6Qml) -o "$dir/test"
# Nix scans compiled outputs for ASCII/UTF-8 store paths; QStringLiteral stores
# UTF-16 and would hide the substituted aurora-trackpad-desktop path from Nix.
grep -aFq "$dir/desktop" "$dir/test"
"$dir/test"
