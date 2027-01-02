# FEX from Aurora's fork built as a Steam compatibility tool ("FEX (Aurora)"),
# matching Fedora, Debian, Ubuntu and Arch's fex-emu-steam package layout.
{
  lib,
  llvmPackages,
  fex,
  fetchurl,
  cmake,
  ninja,
  pkg-config,
  python3,
}:
let
  pin = (builtins.fromJSON (builtins.readFile ../sources.json)).fex-emu;
  proton = builtins.fromJSON (builtins.readFile ./proton/sources.json);
  short = builtins.substring 0 7 pin.commit;
  version = "${pin.version}-aurora-g${short}";
  describe = "FEX-${version}";
  archive = name: fetchurl proton.archives.${name};
  compatibilitytoolVdf = ''
    "compatibilitytools"
    {
      "compat_tools"
      {
        "fex-aurora"
        {
          "install_path" "."
          "display_name" "FEX (Aurora)"
          "from_oslist" "linux"
          "to_oslist" "linux"
        }
      }
    }
  '';
in
assert lib.assertMsg (fex.commit == pin.commit)
  "fex-emu-steam and host fex must use the same revision";
llvmPackages.stdenv.mkDerivation {
  pname = "fex-emu-steam";
  inherit version;
  # fex.nix assembles the unpatched source with all pinned gitlinks in place.
  inherit (fex) src;

  nativeBuildInputs = [
    cmake
    ninja
    pkg-config
    python3
    llvmPackages.bintools
  ];

  # Preserve x86_64 GuestThunks shared libraries copied from pkgs.fex.
  dontStrip = true;
  dontAddPrefix = true;

  postUnpack = ''
    tar -xf ${archive "fex-fmt"} --strip-components=1 -C "$sourceRoot/External/fmt"
    tar -xf ${archive "fex-xxhash"} --strip-components=1 -C "$sourceRoot/External/xxhash"
  '';

  cmakeFlags = [
    (lib.cmakeFeature "CMAKE_INSTALL_PREFIX" "/usr")
    (lib.cmakeFeature "USE_LINKER" "lld")
    (lib.cmakeBool "BUILD_STEAM_SUPPORT" true)
    (lib.cmakeBool "BUILD_THUNKS" false)
    (lib.cmakeBool "BUILD_TESTING" false)
    (lib.cmakeBool "BUILD_FEXCONFIG" false)
    (lib.cmakeBool "ENABLE_OFFLINE_TELEMETRY" false)
    (lib.cmakeBool "ENABLE_CCACHE" false)
    (lib.cmakeFeature "TUNE_CPU" "none")
    (lib.cmakeFeature "OVERRIDE_VERSION" describe)
    (lib.cmakeFeature "OVERRIDE_HASH" pin.commit)
    (lib.cmakeBool "CMAKE_CXX_SCAN_FOR_MODULES" false)
    (lib.cmakeBool "FMT_MODULE" false)
  ];

  installPhase = ''
    runHook preInstall
    tool="$out/share/steam/compatibilitytools.d/fex-aurora"
    mkdir -p "$tool"
    DESTDIR="$tool" cmake --install .

    # SteamLinuxRuntime_4 bind-mounts the tool directory with FEX_PORTABLE=1, so
    # copy the host and guest thunks as real files at ConfigTemplate.json's
    # ThunkHostLibs and ThunkGuestLibs paths.
    mkdir -p "$tool/usr/lib/aarch64-linux-gnu/fex-emu" "$tool/usr/share/fex-emu"
    cp -a "${fex}/lib/fex-emu/HostThunks" "$tool/usr/lib/aarch64-linux-gnu/fex-emu/"
    if [ -d "${fex}/lib/fex-emu/HostThunks_32" ]; then
      cp -a "${fex}/lib/fex-emu/HostThunks_32" "$tool/usr/lib/aarch64-linux-gnu/fex-emu/"
    fi
    cp -a "${fex}/share/fex-emu/GuestThunks" "$tool/usr/share/fex-emu/"
    if [ -d "${fex}/share/fex-emu/GuestThunks_32" ]; then
      cp -a "${fex}/share/fex-emu/GuestThunks_32" "$tool/usr/share/fex-emu/"
    fi
    if [ ! -f "$tool/usr/share/fex-emu/ThunksDB.json" ] && [ -f "${fex}/share/fex-emu/ThunksDB.json" ]; then
      cp -a "${fex}/share/fex-emu/ThunksDB.json" "$tool/usr/share/fex-emu/"
    fi

    printf '%s' ${lib.escapeShellArg compatibilitytoolVdf} > "$tool/compatibilitytool.vdf"
    # toolmanifest.vdf starts /fex-compat-tool in the tool's root.
    ln -s FEXCompatTool "$tool/fex-compat-tool"
    install -Dm644 ../LICENSE "$out/share/licenses/fex-emu-steam/LICENSE"
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    tool="$out/share/steam/compatibilitytools.d/fex-aurora"
    for f in FEXCompatTool fex-compat-tool usr/bin/FEX usr/bin/FEXServerManager toolmanifest.vdf emulator.json compatibilitytool.vdf VERSIONS.txt ConfigTemplate.json; do
      test -e "$tool/$f"
    done
    grep -qF ${lib.escapeShellArg describe} "$tool/VERSIONS.txt"
    python3 - "$tool" <<'PY'
    import json, pathlib, sys
    root = pathlib.Path(sys.argv[1])
    cfg = json.loads((root / 'ConfigTemplate.json').read_text())['Config']
    host = pathlib.Path(cfg['ThunkHostLibs'].replace('@FEX_COMPAT_TOOL@', str(root)))
    guest = pathlib.Path(cfg['ThunkGuestLibs'].replace('@FEX_COMPAT_TOOL@', str(root)))
    assert host == root / 'usr/lib/aarch64-linux-gnu/fex-emu/HostThunks', host
    assert guest == root / 'usr/share/fex-emu/GuestThunks', guest
    for p in (host / 'libvulkan-host.so', guest / 'libvulkan-guest.so'):
        assert p.is_file() and not p.is_symlink(), p
    PY
    runHook postInstallCheck
  '';

  passthru = {
    inherit (pin) commit;
    compatToolDir = "share/steam/compatibilitytools.d/fex-aurora";
  };

  meta = {
    description = "FEX as a Steam compatibility tool, \"FEX (Aurora)\"";
    homepage = "https://github.com/aurora-silicon/fex";
    changelog = "https://github.com/aurora-silicon/fex/commits/${pin.commit}";
    platforms = [ "aarch64-linux" ];
    license = lib.licenses.mit;
  };
}
