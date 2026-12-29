# ARM64X vkd3d-proton built with Aurora's Borealis patches and GE's swapchain patch.
{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  patchelf,
  meson,
  ninja,
  glslang,
}:
let
  rootPins = builtins.fromJSON (builtins.readFile ../../sources.json);
  proton = builtins.fromJSON (builtins.readFile ./sources.json);
  archive = name: fetchurl proton.archives.${name};
  vulkanHeadersPin = rootPins.fex-emu.extra_sources.Vulkan-Headers;
  vulkanHeadersArchive = fetchurl {
    name = "Vulkan-Headers-${vulkanHeadersPin.commit}.tar.gz";
    url = vulkanHeadersPin.source_url;
    hash = vulkanHeadersPin.nix_hash;
  };
  geVkd3dPatches = [
    "0001-vkd3d-bound-present-waits-during-swapchain-drain.patch"
  ];
  short = builtins.substring 0 12 proton.vkd3d_proton_commit;
in
stdenv.mkDerivation {
  pname = "aurora-proton-vkd3d-proton";
  version = "${proton.version}-aurora-${short}";
  src = archive "vkd3d-proton";
  nativeBuildInputs = [ autoPatchelfHook patchelf meson ninja glslang ];
  buildInputs = [ stdenv.cc.cc.lib ];
  dontAutoPatchelf = true;
  dontStrip = true;
  NIX_DONT_SET_RPATH = 1;
  NIX_NO_SELF_RPATH = 1;
  allowedReferences = [ ];
  hardeningDisable = [ "all" ];

  postUnpack = ''
    mkdir -p "$sourceRoot/khronos/SPIRV-Headers" \
      "$sourceRoot/khronos/Vulkan-Headers" \
      "$sourceRoot/subprojects/dxil-spirv"
    tar -xzf ${archive "vkd3d-spirv-headers"} --strip-components=1 \
      -C "$sourceRoot/khronos/SPIRV-Headers"
    tar -xzf ${vulkanHeadersArchive} --strip-components=1 \
      -C "$sourceRoot/khronos/Vulkan-Headers"
    tar -xzf ${archive "vkd3d-dxil-spirv"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxil-spirv"
    mkdir -p "$sourceRoot/subprojects/dxil-spirv/third_party/spirv-headers" \
      "$sourceRoot/subprojects/dxil-spirv/subprojects/dxbc-spirv"
    tar -xzf ${archive "vkd3d-dxil-spirv-headers"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxil-spirv/third_party/spirv-headers"
    tar -xzf ${archive "vkd3d-dxbc-spirv"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxil-spirv/subprojects/dxbc-spirv"
    mkdir -p "$sourceRoot/subprojects/dxil-spirv/subprojects/dxbc-spirv/submodules/spirv_headers"
    tar -xzf ${archive "vkd3d-dxbc-spirv-headers"} --strip-components=1 \
      -C "$sourceRoot/subprojects/dxil-spirv/subprojects/dxbc-spirv/submodules/spirv_headers"
  '';

  postPatch = ''
    for name in ${lib.escapeShellArgs geVkd3dPatches}; do
      tar -xzOf ${archive "ge-source"} \
        "proton-ge-custom-GE-Proton${proton.version}/patches/vkd3d-proton/$name" \
        | patch -Np1 -F0 --no-backup-if-mismatch
    done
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
      --cross-file build-arm64x.txt \
      --buildtype release \
      --strip \
      -Db_ndebug=true \
      -Denable_tests=false
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    ninja -C build -j "$NIX_BUILD_CORES"
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 build/libs/d3d12/d3d12.dll \
      "$out/lib/wine/vkd3d-proton/aarch64-windows/d3d12.dll"
    install -Dm755 build/libs/d3d12core/d3d12core.dll \
      "$out/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll"
    grep -aq 'Running rasterizer ordered views with sample interlock' \
      "$out/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll"
    install -Dm644 LICENSE "$out/share/licenses/vkd3d-proton-LICENSE"
    install -Dm644 COPYING "$out/share/licenses/vkd3d-proton-COPYING"
    install -Dm644 subprojects/dxil-spirv/LICENSE.MIT "$out/share/licenses/dxil-spirv-LICENSE.MIT"
    install -Dm644 subprojects/dxil-spirv/subprojects/dxbc-spirv/LICENSE \
      "$out/share/licenses/dxbc-spirv-LICENSE"
    runHook postInstall
  '';

  passthru = {
    commit = proton.vkd3d_proton_commit;
  };

  meta = {
    description = "vkd3d-proton ARM64X DLLs built with Aurora Borealis patches";
    homepage = "https://github.com/aurora-silicon/vkd3d-proton";
    platforms = [ "aarch64-linux" ];
    license = with lib.licenses; [ lgpl21Plus mit ];
  };
}
