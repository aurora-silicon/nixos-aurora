# Reproduce the exact Wine preparation for the GE release; see README.md.
{
  stdenv,
  fetchurl,
  autoconf,
  bison,
  flex,
  perl,
  python3,
  pkg-config,
  patchelf,
  clang-unwrapped,
  lld,
  llvm,
  util-linux,
  libpulseaudio,
  alsa-lib,
  udev,
  freetype,
  fontconfig,
  dbus,
  libglvnd,
  vulkan-loader,
}:
let
  pin = builtins.fromJSON (builtins.readFile ./sources.json);
  source = name: fetchurl pin.archives.${name};
  protonPatchesArchive = source "proton-patches";
  vkXml = source "vk-xml";
  videoXml = source "video-xml";
  geSource = source "ge-source";
  wineStaging = source "wine-staging";
  restoreConfigure = source "restore-configure";
in
stdenv.mkDerivation {
  pname = "aurora-proton-sme-ntdll";
  inherit (pin) version;
  src = source "wine";
  nativeBuildInputs = [ autoconf bison flex perl python3 pkg-config patchelf clang-unwrapped lld llvm util-linux ];
  buildInputs = [ libpulseaudio alsa-lib udev freetype fontconfig dbus libglvnd vulkan-loader ];
  configurePhase = ''
    runHook preConfigure
    export XDG_CACHE_HOME="$TMPDIR/cache"
    # Reproduce GE's own Wine preparation before applying the SME fix.
    # Its Wine submodule alone omits Wine-Staging and GE's patch series.
    originalWineSource="$PWD"
    mkdir -p "$TMPDIR/ge/wine-staging"
    tar -xf ${geSource} -C "$TMPDIR/ge" --strip-components=1
    tar -xf ${wineStaging} -C "$TMPDIR/ge/wine-staging" --strip-components=1
    rmdir "$TMPDIR/ge/wine" 2>/dev/null || true
    mv "$originalWineSource" "$TMPDIR/ge/wine"
    wineSource="$TMPDIR/ge/wine"
    cd "$wineSource"
    # Wine-Staging's gitapply uses a bare + in an awk regexp; newer gawk
    # rejects it. The character class preserves the intended literal match.
    substituteInPlace "$TMPDIR/ge/wine-staging/patches/gitapply.sh" --replace-fail '|+|-' '|[+]|-'
    patchShebangs tools dlls/winevulkan "$TMPDIR/ge/wine-staging/staging" "$TMPDIR/ge/wine-staging/patches"
    (cd "$TMPDIR/ge/wineopenxr" && patch -Np1 < ../patches/wineopenxr/wineopenxr_decouple.patch)
    {
      head -n 14 "$TMPDIR/ge/patches/protonprep-valve-staging.sh"
      sed -n '/^### (2) WINE PATCHING ###/,/^### END WINE PATCHING ###/p' "$TMPDIR/ge/patches/protonprep-valve-staging.sh" |
        sed -e '/^[[:space:]]*git reset --hard HEAD/d' \
            -e '/^[[:space:]]*git clean -xdf/d' \
            -e 's|git revert --no-commit e813ca5771658b00875924ab88d525322e50d39f|patch -Rp1 < ${restoreConfigure}|'
    } > "$TMPDIR/ge/prepare-wine.sh"
    (cd "$TMPDIR/ge" && bash -e prepare-wine.sh)
    cd "$wineSource"
    patch -Np1 < ${./wine-sve-guard.patch}
    patch -Np1 < ${./wine-pulse-cap-8ch.patch}
    patchDir="aurora-steam-native-${pin.proton_patches_commit}/proton"
    tar -xzf ${protonPatchesArchive} -C "$TMPDIR" --strip-components=2 \
      "$patchDir/wine-win32u-vulkan-vr-ext-null-guard.patch" \
      "$patchDir/wine-win32u-message-poll-yield.patch" \
      "$patchDir/wine-share-unaligned-image-sections.patch" \
      "$patchDir/wine-arm64-yield-spin-backoff.patch" \
      "$patchDir/test-yield-spin-backoff.sh" "$patchDir/yield-spin-backoff-test.c"
    patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/wine-win32u-vulkan-vr-ext-null-guard.patch"
    patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/wine-win32u-message-poll-yield.patch"
    patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/wine-share-unaligned-image-sections.patch"
    patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/wine-arm64-yield-spin-backoff.patch"
    bash "$TMPDIR/test-yield-spin-backoff.sh" "$wineSource"
    perl tools/make_requests
    perl tools/make_specfiles
    (cd dlls/winevulkan && python3 make_vulkan -x ${vkXml} -X ${videoXml})
    autoreconf -if
    mkdir build
    cd build
    ../configure --enable-archs=aarch64 --disable-tests --without-x --without-wayland \
      --with-freetype --with-fontconfig --with-dbus --with-opengl --with-vulkan \
      --with-pulse --with-udev --with-alsa
    for macro in \
      'SONAME_LIBFREETYPE "libfreetype.so.6"' \
      'SONAME_LIBFONTCONFIG "libfontconfig.so.1"' \
      'SONAME_LIBDBUS_1 "libdbus-1.so.3"' \
      'SONAME_LIBEGL "libEGL.so.1"' \
      'SONAME_LIBVULKAN "libvulkan.so.1"'; do
      grep -Fq "#define $macro" include/config.h || {
        echo "missing expected Wine configure definition: #define $macro" >&2
        exit 1
      }
    done
    runHook postConfigure
  '';
  buildPhase = ''
    runHook preBuild
    make -j "$NIX_BUILD_CORES" dlls/ntdll/ntdll.so dlls/winepulse.drv/winepulse.so \
      dlls/win32u/win32u.so server/wineserver
    runHook postBuild
  '';
  installPhase = ''
    mkdir -p "$out/lib" "$out/bin"
    cp dlls/ntdll/ntdll.so "$out/lib/ntdll.so"
    cp dlls/winepulse.drv/winepulse.so "$out/lib/winepulse.so"
    cp dlls/win32u/win32u.so "$out/lib/win32u.so"
    install -m755 server/wineserver "$out/bin/wineserver"
    install -Dm644 ../COPYING.LIB "$out/share/licenses/LGPL-2.1"
    install -Dm644 "$TMPDIR/wine-win32u-vulkan-vr-ext-null-guard.patch" \
      "$out/share/doc/wine-win32u-vulkan-vr-ext-null-guard.patch"
    install -Dm644 "$TMPDIR/wine-win32u-message-poll-yield.patch" \
      "$out/share/doc/wine-win32u-message-poll-yield.patch"
    install -Dm644 "$TMPDIR/wine-share-unaligned-image-sections.patch" \
      "$out/share/doc/wine-share-unaligned-image-sections.patch"
    install -Dm644 "$TMPDIR/wine-arm64-yield-spin-backoff.patch" \
      "$out/share/doc/wine-arm64-yield-spin-backoff.patch"
    patchelf --remove-rpath "$out/lib/ntdll.so" "$out/lib/winepulse.so" \
      "$out/lib/win32u.so" "$out/bin/wineserver"
    patchelf --set-interpreter /lib/ld-linux-aarch64.so.1 "$out/bin/wineserver"
    # Nix glibc links -pthread to a compatibility DSO. GE and our glibc
    # resolve the pthread symbols in libc. Keep GE's exact dependency set.
    for target in "$out/lib/winepulse.so" "$out/lib/win32u.so" "$out/bin/wineserver"; do
      LC_ALL=C readelf --version-info --wide "$target" > "$(basename "$target").versions"
      if grep -Fq 'File: libpthread.so.0' "$(basename "$target").versions"; then
        echo "$target requires versioned symbols from libpthread.so.0" >&2
        exit 1
      fi
      patchelf --remove-needed libpthread.so.0 "$target"
    done
    for soname in libfreetype.so.6 libfontconfig.so.1 libdbus-1.so.3 libEGL.so.1 libvulkan.so.1 liblsteamclient_overlay_bridge.so.1; do
      grep -aFq "$soname" "$out/lib/win32u.so"
    done
  '';
  dontStrip = true;
}
