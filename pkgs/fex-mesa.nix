{ runCommand, binutils, glibc, nukeReferences, pin, mesa64, mesa32 }:
runCommand "aurora-fex-mesa-${pin.version}-${builtins.substring 0 12 pin.commit}" {
  nativeBuildInputs = [ binutils ];
  allowedReferences = [ "out" ];
  passthru = { inherit (pin) commit; };
} ''
  # A minimal guest can lack ldconfig. If pressure-vessel uses the ARM
  # host tool instead, the cache labels x86-64 libraries as AArch64.
  tool=$out/usr/bin/ldconfig
  install -Dm755 ${glibc.bin}/bin/ldconfig "$tool"
  # The static tool has store paths for its compiled-in defaults.
  # pressure-vessel passes both the config and the cache path explicitly.
  ${nukeReferences}/bin/nuke-refs "$tool"
  readelf -h "$tool" | grep -q 'Class:.*ELF64'
  readelf -h "$tool" | grep -q 'Machine:.*X86-64'
  if readelf -lW "$tool" | grep -q INTERP; then
    echo "The guest needs a static x86-64 ldconfig" >&2
    exit 1
  fi
  cp -a ${mesa64}/usr/lib64 $out/usr/
  cp -a ${mesa32}/usr/lib $out/usr/
  cp -a ${mesa64}/usr/share $out/usr/
  # The manifest directory is shared by both guest architectures.
  chmod -R u+w $out/usr/share
  cp -a --update=none ${mesa32}/usr/share/. $out/usr/share/
  echo ${pin.commit} > $out/.aurora-mesa-commit
  # Mesa renames libvulkan_asahi.so to libvulkan_aurora.so; accept whichever it built.
  vulkan_driver() {
    for name in aurora asahi; do
      if [ -e "$1/libvulkan_$name.so" ]; then echo "$1/libvulkan_$name.so"; return; fi
    done
    echo "$1: no Aurora Vulkan driver" >&2
    return 1
  }
  vulkan64=$(vulkan_driver $out/usr/lib64)
  vulkan32=$(vulkan_driver $out/usr/lib)
  for library in $out/usr/lib64/libgallium*.so "$vulkan64"; do
    readelf -h "$library" | grep -q 'Advanced Micro Devices X86-64'
    readelf -n "$library" | grep -Eq 'Build ID: [0-9a-f]{40}'
  done
  for library in $out/usr/lib/libgallium*.so "$vulkan32"; do
    readelf -h "$library" | grep -q 'Intel 80386'
    readelf -n "$library" | grep -Eq 'Build ID: [0-9a-f]{40}'
  done
  if find $out/usr/lib64 $out/usr/lib -type f -name '*.so*' -exec readelf -d {} + | \
    grep -E '\(NEEDED\).*(libLLVM|libSPIRV-Tools|libdisplay-info|libsensors|libunwind|/nix/store)|\((RPATH|RUNPATH)\).*/nix/store'; then
    echo 'aurora-fex-mesa retains a host or release-specific dependency' >&2
    exit 1
  fi
  if find $out/usr/lib64 $out/usr/lib -type f -name '*.so*' -exec readelf --dyn-syms -W {} + | \
    grep -E '[[:space:]]UND[[:space:]]+XML_GetCurrent(LineNumber|ColumnNumber|ByteIndex)64($|@|[[:space:]])'; then
    echo 'aurora-fex-mesa requires Expat >= 2.9 *64 symbols absent from stock guest rootfs' >&2
    exit 1
  fi
''
