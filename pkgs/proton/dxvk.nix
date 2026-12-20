# Build GE's ARM64X DXVK with the Aurora D3D11 fixes.
{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  patchelf,
  meson,
  ninja,
  glslang,
  python3,
}:
let
  rootPins = builtins.fromJSON (builtins.readFile ../../sources.json);
  proton = builtins.fromJSON (builtins.readFile ./sources.json);
  archive = name: fetchurl proton.archives.${name};
  steamNativePin = rootPins.aurora-steam-native;
  steamNativeArchive = fetchurl {
    name = "aurora-steam-native-${steamNativePin.commit}.tar.gz";
    url = steamNativePin.source_url;
    hash = steamNativePin.nix_hash;
  };
  # Preserve patches/protonprep-valve-staging.sh order.
  gePatches = [
    "layered-overlay-dxvk.patch"
    "dxvk-preserve-swapchain-on-acquire-backpressure.patch"
    "dxgi-defer-initial-fullscreen-for-probe-swapchains.patch"
    "dxgi-follow-d3d12-fullscreen-client-resizes.patch"
    "dxgi-keep-fullscreen-on-focus-loss.patch"
    "black-desert-keep-fullscreen-on-focus-loss.patch"
    "assassins-creed-keep-fullscreen-on-focus-loss.patch"
    "dxgi-respect-output-hdr-state.patch"
    "dxgi-auto-detect-hdr.patch"
    "starcraft2-disable-constant-buffer-streaming.patch"
  ];
  auroraPatches = [ "event-query-routing" "storage-oom" ];
  dlls = [ "d3d8.dll" "d3d9.dll" "d3d10core.dll" "d3d11.dll" "dxgi.dll" ];
  short = builtins.substring 0 15 proton.dxvk_commit;
in
stdenv.mkDerivation {
  pname = "aurora-proton-dxvk";
  version = "${proton.version}-aurora-${short}";
  src = archive "dxvk";
  nativeBuildInputs = [ autoPatchelfHook patchelf meson ninja glslang python3 ];
  buildInputs = [ stdenv.cc.cc.lib ];
  dontAutoPatchelf = true;
  dontStrip = true;
  NIX_DONT_SET_RPATH = 1;
  NIX_NO_SELF_RPATH = 1;
  allowedReferences = [ ];
  hardeningDisable = [ "all" ];

  postUnpack = ''
    mkdir -p "$TMPDIR/steam-native" "$TMPDIR/ge-dxvk-patches"
    tar -xzf ${steamNativeArchive} --strip-components=1 -C "$TMPDIR/steam-native"
    tar -xzf ${archive "ge-source"} --strip-components=3 -C "$TMPDIR/ge-dxvk-patches" \
      "proton-ge-custom-GE-Proton${proton.version}/patches/dxvk"
    mkdir -p "$sourceRoot/include/vulkan"
    tar -xzf ${archive "dxvk-vulkan-headers"} --strip-components=1 \
      -C "$sourceRoot/include/vulkan"
    mkdir -p "$sourceRoot/include/spirv"
    tar -xzf ${archive "dxvk-spirv-headers"} --strip-components=1 \
      -C "$sourceRoot/include/spirv"
    mkdir -p "$sourceRoot/subprojects/libdisplay-info"
    tar -xzf ${archive "dxvk-libdisplay-info"} --strip-components=1 \
      -C "$sourceRoot/subprojects/libdisplay-info"
    mkdir -p "$sourceRoot/subprojects/dxbc-spirv"
    tar -xzf ${archive "dxvk-dxbc-spirv"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxbc-spirv"
    mkdir -p "$sourceRoot/subprojects/dxbc-spirv/submodules/spirv_headers"
    tar -xzf ${archive "vkd3d-dxbc-spirv-headers"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxbc-spirv/submodules/spirv_headers"
  '';

  postPatch = ''
    for name in ${lib.escapeShellArgs gePatches}; do
      patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/ge-dxvk-patches/$name"
    done
    for name in ${lib.escapeShellArgs auroraPatches}; do
      patch -Np1 -F0 --no-backup-if-mismatch < "$TMPDIR/steam-native/proton/dxvk-$name.patch"
    done
    substituteInPlace version.h.in --replace-fail '@VCS_TAG@' '${short}-aurora'
    patchShebangs --build .
  '';

  configurePhase = ''
    runHook preConfigure
    unset CFLAGS CXXFLAGS CPPFLAGS LDFLAGS
    # Patch only Linux host tools and their libraries, leaving the Windows SDK intact.
    mingw="$TMPDIR/llvm-mingw"
    mkdir "$mingw"
    tar -xf ${archive "llvm-mingw"} --strip-components=1 -C "$mingw"
    patchShebangs --build "$mingw/bin"
    autoPatchelf --no-recurse "$mingw/bin" "$mingw/lib"
    export PATH="$mingw/bin:$PATH"

    meson setup build . \
      --cross-file "$TMPDIR/steam-native/tests/dxvk-arm64x.txt" \
      --buildtype release --strip --wrap-mode=nodownload -Db_ndebug=true \
      --prefix="$TMPDIR/dxvk-out" --bindir=.
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    ninja -C build -j "$NIX_BUILD_CORES"
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    meson install -C build --no-rebuild
    for dll in ${lib.escapeShellArgs dlls}; do
      install -Dm755 "$TMPDIR/dxvk-out/$dll" "$out/lib/wine/dxvk/aarch64-windows/$dll"
    done
    grep -aFq 'Failed to allocate buffer storage' "$out/lib/wine/dxvk/aarch64-windows/d3d11.dll"
    install -Dm644 LICENSE "$out/share/licenses/DXVK-LICENSE"
    install -Dm644 subprojects/libdisplay-info/LICENSE "$out/share/licenses/libdisplay-info-LICENSE"
    install -Dm644 subprojects/dxbc-spirv/LICENSE "$out/share/licenses/dxvk-dxbc-spirv-LICENSE"
    runHook postInstall
  '';

  passthru = {
    inherit dlls;
    commit = proton.dxvk_commit;
    steamNativeCommit = steamNativePin.commit;
  };

  meta = {
    description = "ARM64X DXVK for Aurora Proton with D3D11 event-query and storage allocation fixes";
    homepage = "https://github.com/doitsujin/dxvk";
    platforms = [ "aarch64-linux" ];
    license = with lib.licenses; [ zlib mit ];
  };
}
