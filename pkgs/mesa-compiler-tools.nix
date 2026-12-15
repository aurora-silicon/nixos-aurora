# Native x86 shader tools are shared by both guest driver architectures.
{ callPackage, src, version, commit }:
(callPackage ./mesa-common.nix { inherit src version commit; }).overrideAttrs (_: {
  pname = "aurora-mesa-compiler-tools";
  configurePhase = ''
    runHook preConfigure
    meson setup tools --prefix="$out" --libdir=lib --buildtype=release "''${mesonFlags[@]}" \
      -Dgallium-drivers="$agx_driver",zink,softpipe -Dvulkan-drivers="$agx_driver" -Dgallium-va=disabled \
      -Dllvm=enabled -Dbuild-tests=false
  '';
  buildPhase = ''
    # Mesa moves the AGX sources from src/asahi to src/aurora; the tool keeps its name.
    if [ -d src/aurora/clc ]; then
      asahi_clc=src/aurora/clc/asahi_clc
    else
      asahi_clc=src/asahi/clc/asahi_clc
    fi
    ninja -C tools -j "$NIX_BUILD_CORES" src/compiler/clc/mesa_clc \
      src/compiler/spirv/vtn_bindgen2 "$asahi_clc"
  '';
  doCheck = false;
  installPhase = ''
    mkdir -p $out/bin
    if [ -d src/aurora/clc ]; then
      asahi_clc=src/aurora/clc/asahi_clc
    else
      asahi_clc=src/asahi/clc/asahi_clc
    fi
    cp tools/src/compiler/clc/mesa_clc tools/src/compiler/spirv/vtn_bindgen2 \
      "tools/$asahi_clc" $out/bin/
  '';
  postFixup = "";
  postInstall = "";
})
