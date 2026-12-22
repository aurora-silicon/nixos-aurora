# Source, compiler and dependency settings shared by the explicit Mesa outputs.
{ lib, mesa, src, version, llvmPackages, spirv-tools, stdenv
, mesa-libclc, spirv-llvm-translator, lm_sensors, libunwind
, rustc, rust-bindgen, rust-cbindgen, valgrind-light
, wayland-protocols, fetchurl, callPackage
, commit, guest ? false, nvkCrates ? [ ] }:
let
  # Mesa 27.0 requires wayland-protocols >= 1.50; pinned nixpkgs ships 1.49.
  # Disable tests here because 1.50 tests require wayland-scanner >= 1.25.0.
  waylandProtocols = if lib.versionAtLeast wayland-protocols.version "1.50"
    then wayland-protocols
    else wayland-protocols.overrideAttrs (_: {
      version = "1.50";
      doCheck = false;
      src = fetchurl {
        url = "https://gitlab.freedesktop.org/wayland/wayland-protocols/-/releases/1.50/downloads/wayland-protocols-1.50.tar.xz";
        hash = "sha256-RGDCDPz2i5lKXuIG7RX8Ga0xLxbJYHUYboOw4/SqSKU=";
      };
    });
  hostClang = callPackage ./ccache-clang.nix { inherit (llvmPackages) clang; };
in
(mesa.override {
  stdenv = if guest then stdenv else llvmPackages.stdenv;
  wayland-protocols = waylandProtocols;
}).overrideAttrs (old: {
  inherit src version;
  passthru = (old.passthru or { }) // { auroraCommit = commit; };
  env = (old.env or { }) // { MESA_GIT_SHA1_OVERRIDE = commit; }
    // lib.optionalAttrs guest {
      NIX_CFLAGS_COMPILE = "-ffile-prefix-map=/nix/store=/usr/src/nix -ffile-prefix-map=/build=/usr/src/mesa";
    };
  # The i686 BO-bind test fix is upstream since aurora-silicon/mesa#174, and
  # the i686 host image copy test and host alias offset fixes since
  # aurora-silicon/mesa#1154.
  # Mesa 2805 uses the device's virtual address alignment for RADV padding.
  patches = [ ];
  outputs = [ "out" ];
  # Guest debug outputs would retain host source paths. Preserve the build
  # IDs the drivers need explicitly, while shipping stripped guest libraries.
  separateDebugInfo = if guest then false else old.separateDebugInfo;
  mesonAutoFeatures = "auto";
  # Nix splits Clang's library output from LLVM's library directory.
  postPatch = (old.postPatch or "") + ''
    gpuDir=src/asahi
    if [ -f src/aurora/vulkan/meson.build ]; then
      gpuDir=src/aurora
    fi
    patch --batch --forward --fuzz=0 -d "$gpuDir" -p3 < ${../patches/mesa-submit-packing-timeout.patch}
  '' + lib.optionalString guest ''
    patch --batch --forward --fuzz=0 -d "$gpuDir" -p3 < ${../patches/mesa-guest-driver-info.patch}
  '' + lib.optionalString (!guest) ''
    substituteInPlace meson.build --replace-fail 'dirs : llvm_libdir' \
      "dirs : [llvm_libdir, '${lib.getLib llvmPackages.clang-unwrapped}/lib']"
    mkdir -p subprojects/packagecache
    ${lib.concatMapStringsSep "\n    " (c: "cp ${c.src} subprojects/packagecache/${c.name}") nvkCrates}
  '';
  preConfigure = lib.optionalString (!guest) (old.preConfigure or "") + ''
    export CC=${if guest then "${stdenv.cc}/bin/cc" else "${hostClang}/bin/clang"}
    export CXX=${if guest then "${stdenv.cc}/bin/c++" else "${hostClang}/bin/clang++"}
    export CC_FOR_BUILD="$CC"
    export CXX_FOR_BUILD="$CXX"
    "$CC" --version
    # Mesa moves the AGX sources from src/asahi to src/aurora and prefers the
    # aurora driver option name.
    if [ -d src/aurora/clc ]; then
      agx_driver=aurora
      mesonFlags=("''${mesonFlags[@]/#-Dgallium-drivers=asahi,/-Dgallium-drivers=aurora,}")
      mesonFlags=("''${mesonFlags[@]/#-Dvulkan-drivers=asahi,/-Dvulkan-drivers=aurora,}")
    else
      agx_driver=asahi
    fi
  '';
  mesonBuildType = "release";
  # The guest builds use the same native x86 shader tools. In particular,
  # they neither build nor link an i686 LLVM/translator stack.
  buildInputs = if guest then lib.filter (input:
    !(lib.elem (lib.getName input) (map lib.getName [ llvmPackages.clang
      llvmPackages.clang-unwrapped llvmPackages.libllvm spirv-tools mesa-libclc
      spirv-llvm-translator lm_sensors libunwind valgrind-light ]))) old.buildInputs else old.buildInputs;
  nativeBuildInputs = if guest then lib.filter (input:
    !(lib.elem (lib.getName input) (map lib.getName [ rustc rust-bindgen rust-cbindgen ])))
    old.nativeBuildInputs else old.nativeBuildInputs;
  mesonFlags = [
    "-Dplatforms=x11,wayland"
    "-Dgallium-drivers=asahi,radeonsi,r600,r300,iris,crocus,nouveau,zink,softpipe"
    "-Dvulkan-drivers=${if guest then "asahi,amd,intel,intel_hasvk" else "asahi,amd,intel,intel_hasvk,nouveau"}"
    (if lib.versionAtLeast version "27.0" then "-Damd-options=" else "-Damd-use-llvm=false")
    "-Ddraw-use-llvm=false"
    "-Dgallium-va=${if guest then "disabled" else "enabled"}"
    "-Dvulkan-layers=" "-Dglvnd=enabled" 
    "-Degl=enabled" "-Dgbm=enabled" "-Dglx=dri" "-Dgles1=enabled"
    "-Dgallium-rusticl=false" "-Dgles2=enabled" "-Dvideo-codecs=${if guest then "" else "all"}" "-Dexpat=enabled"
    "-Dzstd=enabled" "-Dlmsensors=${if guest then "disabled" else "enabled"}" "-Dlibunwind=disabled"
    "-Dvalgrind=disabled" "-Db_ndebug=true" "-Dwrap_mode=nodownload"
  ] ++ lib.optionals guest [ "-Dgallium-rusticl=false"
    "-Dc_link_args=-Wl,--build-id=sha1" "-Dcpp_link_args=-Wl,--build-id=sha1" ];
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    meson test --print-errorlogs --num-processes "$NIX_BUILD_CORES"
    runHook postCheck
  '';
  disallowedRequisites = [ ];
  allowedReferences = null;
} // lib.optionalAttrs (!guest) {
  # The archive's directory names the commit; debug info and cache keys would too.
  postUnpack = (old.postUnpack or "") + ''
    mv -- "$sourceRoot" mesa-source
    sourceRoot=mesa-source
  '';
})
