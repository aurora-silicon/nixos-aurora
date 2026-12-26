# The guest has no Nix store. Give Mesa its own SONAMEs so upgrading Mesa
# cannot change the libraries resolved by unrelated Fedora applications.
set -euo pipefail
layer=$1
expat=$2
display=$3
bits=$4

bundle() {
  local source=$1 soname=$2 private="libaurora-fex-${2#lib}" file needed
  local dest="$layer/$private" relative runpath
  test "$(patchelf --print-soname "$source/$soname")" = "$soname"
  readelf -h "$source/$soname" | grep -q "Class:.*ELF$bits"
  install -m755 "$source/$soname" "$dest"
  # As in mesa.nix, discard the original path bytes before removing the tag.
  patchelf --set-rpath "" "$dest"
  patchelf --remove-rpath "$dest"
  patchelf --set-soname "$private" "$dest"
  while IFS= read -r -d "" file; do
    needed=$(patchelf --print-needed "$file")
    if grep -Fxq "$soname" <<< "$needed"; then
      # Debian-style guests load the Vulkan ICD by absolute path but
      # do not search /usr/lib64. Mesa's guest build removed its RPATH.
      # For drivers below lib or lib64, walk back up to the private libraries.
      relative=$(realpath --relative-to="${file%/*}" "$layer")
      runpath='$ORIGIN'
      if [[ $relative != . ]]; then runpath+="/$relative"; fi
      patchelf --replace-needed "$soname" "$private" --set-rpath "$runpath" "$file"
    fi
  done < <(find "$layer" -type f -name '*.so*' -print0)
}

bundle "$expat" libexpat.so.1
bundle "$display" libdisplay-info.so.4
