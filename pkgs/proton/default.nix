# Adapted from the user-maintained m4rch GE-Proton package; see README.md.
{
  lib,
  stdenvNoCC,
  fetchurl,
  callPackage,
  llvmPackages,
  binutils,
  python3,
}:
let
  pin = builtins.fromJSON (builtins.readFile ./sources.json);
  fexWine = callPackage ./fex-wine.nix { };
  patchedNtdll = callPackage ./ntdll.nix { inherit (llvmPackages) clang-unwrapped lld llvm; };
in
stdenvNoCC.mkDerivation {
  pname = "aurora-proton";
  inherit (pin) version;
  src = fetchurl pin.archives.proton;
  nativeBuildInputs = [ binutils python3 llvmPackages.llvm ];
  dontBuild = true;
  dontFixup = true;
  installPhase = ''
    runHook preInstall
    original=files/lib/wine/aarch64-unix/ntdll.so
    test -f "$original"
    # Refuse to combine Wine builds with different exported interfaces.
    nm -D --defined-only --format=posix "$original" | awk '{print $1}' | sort > original-symbols
    nm -D --defined-only --format=posix ${patchedNtdll}/lib/ntdll.so | awk '{print $1}' | sort > patched-symbols
    diff -u original-symbols patched-symbols
    python3 ${./verify-fex-wine.py} files/lib/wine ${fexWine}/lib/wine ${patchedNtdll}/lib/winepulse.so
    mkdir -p "$out"
    cp -a . "$out/"
    chmod u+w "$out/$original"
    cp ${patchedNtdll}/lib/ntdll.so "$out/$original"
    install -m755 ${patchedNtdll}/lib/winepulse.so "$out/files/lib/wine/aarch64-unix/winepulse.so"
    for name in libarm64ecfex libwow64fex; do
      for path in "aarch64-windows/$name.dll" "aarch64-unix/$name.so"; do
        install -m755 "${fexWine}/lib/wine/$path" "$out/files/lib/wine/$path"
      done
    done
    chmod u+w "$out/compatibilitytool.vdf"
    substituteInPlace "$out/compatibilitytool.vdf" \
      --replace-fail 'GE-Proton${pin.version}-aarch64' 'Aurora-Proton${pin.version}'
    rm "$out/original-symbols" "$out/patched-symbols"
    install -Dm644 ${./wine-sve-guard.patch} "$out/aurora-wine-sve-guard.patch"
    install -m644 ${./wine-pulse-cap-8ch.patch} "$out/aurora-wine-pulse-cap-8ch.patch"
    install -m644 ${patchedNtdll}/share/licenses/LGPL-2.1 "$out/aurora-wine-LGPL-2.1"
    install -m644 ${fexWine}/share/licenses/FEX-LICENSE "$out/aurora-fex-LICENSE"
    runHook postInstall
  '';
  passthru = { inherit patchedNtdll fexWine; };
  meta = {
    description = "Native ARM64 GE-Proton with Aurora FEX, Wine SME and multichannel audio fixes";
    platforms = [ "aarch64-linux" ];
    license = [ lib.licenses.lgpl21Plus ] ++ fexWine.meta.license;
    homepage = "https://github.com/GloriousEggroll/proton-ge-custom";
  };
}
