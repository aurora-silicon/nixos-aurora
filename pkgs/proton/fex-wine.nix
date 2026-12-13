{
  lib,
  stdenv,
  fex,
  fetchurl,
  autoPatchelfHook,
  patchelf,
  cmake,
  ninja,
  python3,
}:
let
  pin = (builtins.fromJSON (builtins.readFile ../../sources.json)).fex-emu;
  proton = builtins.fromJSON (builtins.readFile ./sources.json);
  archive = name: fetchurl proton.archives.${name};
  version = "${pin.version}-aurora-${builtins.substring 0 12 pin.commit}";
in
assert lib.assertMsg (fex.commit == pin.commit) "Proton and host FEX must use the same revision";
stdenv.mkDerivation {
  pname = "aurora-proton-fex-wine";
  inherit version;
  # fex.nix assembles the unpatched source with all pinned gitlinks in place.
  inherit (fex) src;
  nativeBuildInputs = [ autoPatchelfHook patchelf cmake ninja python3 ];
  buildInputs = [ stdenv.cc.cc.lib ];
  dontAutoPatchelf = true;
  dontStrip = true;
  # Removing RUNPATH alone leaves store references in the ELF string table.
  NIX_DONT_SET_RPATH = 1;
  NIX_NO_SELF_RPATH = 1;
  allowedReferences = [ ];
  # On AArch64 __stack_chk_guard adds ld-linux-aarch64.so.1 to NEEDED.
  hardeningDisable = [ "stackprotector" ];

  postUnpack = ''
    tar -xf ${archive "fex-fmt"} --strip-components=1 -C "$sourceRoot/External/fmt"
    tar -xf ${archive "fex-xxhash"} --strip-components=1 -C "$sourceRoot/External/xxhash"
  '';

  # glibc provides shm_open since 2.34. Nix's librt would add a dependency
  # absent from GE, which links libm like the default g++ runtime.
  postPatch = ''
    substituteInPlace Source/Windows/UnixLib/CMakeLists.txt \
      --replace-fail 'PRIVATE rt)' 'PRIVATE m)'
  '';

  configurePhase = ''
    runHook preConfigure
    # Patch only Linux host tools and their libraries, leaving the Windows SDK intact.
    mingw="$TMPDIR/llvm-mingw"
    mkdir "$mingw"
    tar -xf ${archive "llvm-mingw"} --strip-components=1 -C "$mingw"
    patchShebangs --build "$mingw/bin"
    autoPatchelf --no-recurse "$mingw/bin" "$mingw/lib"

    # The standalone Unix project builds both libraries. MinSizeRel keeps
    # libstdc++ symbol requirements within GE's runtime on recent GCC.
    cmake -S Source/Windows/UnixLib -B unix -G Ninja \
      -DCMAKE_BUILD_TYPE=MinSizeRel -DCMAKE_SYSTEM_NAME=Linux \
      -DCMAKE_SYSTEM_PROCESSOR=aarch64 -DCMAKE_CXX_COMPILER="$CXX" \
      -DCMAKE_INSTALL_PREFIX="$out" -DCMAKE_INSTALL_LIBDIR=lib/wine/aarch64-unix

    # The DLLs embed the configured prefix in their runtime defaults. Keep
    # /usr for Steam's container and override the destination at install time.
    export PATH="$mingw/bin:$PATH"
    for cpu in arm64ec aarch64; do
      cmake -S . -B "$cpu" -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_TOOLCHAIN_FILE="$PWD/Data/CMake/toolchain_mingw.cmake" \
        -DMINGW_TRIPLE="$cpu-w64-mingw32" -DCMAKE_INSTALL_PREFIX=/usr \
        -DCMAKE_INSTALL_LIBDIR=lib/wine/aarch64-windows \
        -DENABLE_LTO=False -DENABLE_ASSERTIONS=False -DENABLE_JEMALLOC_GLIBC_ALLOC=False \
        -DBUILD_TESTING=False -DBUILD_FEX_LINUX_TESTS=False -DBUILD_THUNKS=False \
        -DUSE_LINKER=lld -DENABLE_CCACHE=False -DENABLE_WERROR=False \
        -DTUNE_ARCH=generic -DTUNE_CPU=none -DRANGES_NATIVE=OFF \
        -DOVERRIDE_HASH=${pin.commit} -DOVERRIDE_VERSION=FEX-${version} \
        -DCMAKE_CXX_SCAN_FOR_MODULES=OFF -DFMT_MODULE=OFF
    done
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    cmake --build unix --parallel "$NIX_BUILD_CORES"
    cmake --build arm64ec --target arm64ecfex --parallel "$NIX_BUILD_CORES"
    cmake --build aarch64 --target wow64fex --parallel "$NIX_BUILD_CORES"
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    cmake --install unix
    # The top-level MinGW install also includes unrelated tools.
    cmake --install arm64ec/Source/Windows/ARM64EC --prefix "$out"
    cmake --install aarch64/Source/Windows/WOW64 --prefix "$out"
    patchelf --remove-rpath "$out"/lib/wine/aarch64-unix/lib*fex.so
    install -Dm644 LICENSE "$out/share/licenses/FEX-LICENSE"
    runHook postInstall
  '';

  meta = {
    description = "Aurora FEX ARM64EC and WOW64 Wine libraries";
    platforms = [ "aarch64-linux" ];
    license = with lib.licenses; [ mit asl20 boost bsd3 gpl2Only ];
  };
}
