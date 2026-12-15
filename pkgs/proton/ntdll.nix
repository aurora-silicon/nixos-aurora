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
}:
let
  pin = builtins.fromJSON (builtins.readFile ./sources.json);
  source = name: fetchurl pin.archives.${name};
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
  buildInputs = [ libpulseaudio alsa-lib udev ];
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
    perl tools/make_requests
    perl tools/make_specfiles
    (cd dlls/winevulkan && python3 make_vulkan -x ${vkXml} -X ${videoXml})
    autoreconf -if
    mkdir build
    cd build
    ../configure --enable-archs=aarch64 --disable-tests --without-x --without-freetype --without-fontconfig \
      --with-pulse --with-udev --with-alsa
    runHook postConfigure
  '';
  buildPhase = ''
    runHook preBuild
    make -j "$NIX_BUILD_CORES" dlls/ntdll/ntdll.so dlls/winepulse.drv/winepulse.so
    runHook postBuild
  '';
  installPhase = ''
    mkdir -p "$out/lib"
    cp dlls/ntdll/ntdll.so "$out/lib/ntdll.so"
    cp dlls/winepulse.drv/winepulse.so "$out/lib/winepulse.so"
    install -Dm644 ../COPYING.LIB "$out/share/licenses/LGPL-2.1"
    patchelf --remove-rpath "$out/lib/ntdll.so" "$out/lib/winepulse.so"
    # Nix glibc links -pthread to a compatibility DSO. GE and our glibc
    # resolve the pthread symbols in libc. Keep GE's exact dependency set.
    LC_ALL=C readelf --version-info --wide "$out/lib/winepulse.so" > winepulse.versions
    if grep -Fq 'File: libpthread.so.0' winepulse.versions; then
      echo "WinePulse requires versioned symbols from libpthread.so.0" >&2
      exit 1
    fi
    patchelf --remove-needed libpthread.so.0 "$out/lib/winepulse.so"
  '';
  dontStrip = true;
}
