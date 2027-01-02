{ pkgs, self, nixpkgs }:
let
  inherit (nixpkgs) lib;
  graphicsFixture = pkgs.runCommandCC "steam-configured-graphics-fixture" {} ''
    mkdir -p "$out/lib" "$out/share/vulkan/icd.d"
    printf '%s\n' 'int aurora_graphics_fixture(void) { return 42; }' > driver.c
    $CC -shared -fPIC -Wl,-soname,libaurora_fixture.so driver.c -o "$out/lib/libaurora_fixture.so"
    $CC -shared -fPIC -Wl,-soname,libvulkan_aurora.so driver.c -o "$out/lib/libvulkan_aurora.so"
    printf '{"file_format_version":"1.0.1","ICD":{"api_version":"1.4.370","library_arch":"64","library_path":"%s/lib/libvulkan_aurora.so"}}\n' "$out" \
      > "$out/share/vulkan/icd.d/aurora_icd.aarch64.json"
  '';
  system = self.nixosConfigurations.aurora-minimal.extendModules {
    modules = [ ({ lib, ... }: {
      programs.steam.enable = true;
      programs.steam.package = pkgs.steam.override {
        extraEnv.AURORA_STEAM_CONFIGURED = "module-selected";
      };
      # Exercise NixOS's driver injection with a real, tiny shared library.
      # Hardware-package CI independently builds the actual Mesa variants.
      hardware.graphics.package = lib.mkForce graphicsFixture;
      hardware.graphics.extraPackages = lib.mkForce [];
    }) ];
  };
  cfg = system.config;
  failures = map (value: value.message) (builtins.filter (value: !value.assertion) cfg.assertions);
  steam = cfg.programs.steam.package;
  customTool = pkgs.writeTextDir "user_settings.py" "fixture compatibility tool\n";
  customSystem = system.extendModules {
    modules = [ { programs.steam.extraCompatPackages = [ customTool ]; } ];
  };
  disabledSystem = system.extendModules {
    modules = [ ({ lib, ... }: {
      programs.steam.package = lib.mkForce (pkgs.steam.override {
        proton = null;
        fexSteam = null;
        extraEnv.AURORA_STEAM_CONFIGURED = "module-selected";
      });
    }) ];
  };
  payload = pkgs.runCommandCC "steam-native-entry-fixture" {} ''
    $CC -Wall -Wextra -Werror ${./steam-payload.c} -o "$out"
  '';
  # The virtual-platform kernel uses 4 KiB pages and lacks Aurora's private
  # prctl. Keep the launcher protocol and verify the real ELF parent and
  # Python descendant rather than substituting a shell-only payload.
  pageLauncher = pkgs.writeShellScript "steam-fixture-page-launcher" ''
    [ "$1" = 4k ] || exit 64
    shift
    if [ "$(${pkgs.glibc.bin}/bin/getconf PAGE_SIZE)" = 4096 ]; then
      exec "$@"
    fi
    exec ${pkgs.aurora-userpages}/bin/userpages 4k "$@"
  '';
  runtimeConfig = pkgs.writeText "steam-runtime-fixture.json" (builtins.toJSON {
    inherit payload pageLauncher;
    probe = ./steam-runtime-probe.py;
    proton = pkgs.aurora-proton;
    configuredCompat = lib.makeSearchPathOutput "steamcompattool" "" [ customTool ];
    packages = {
      default = steam;
      configured-custom = customSystem.config.programs.steam.package;
      disabled = disabledSystem.config.programs.steam.package;
    };
  });
  packagingTest = pkgs.writeShellApplication {
    name = "aurora-steam-packaging-test";
    runtimeInputs = [ pkgs.python3 pkgs.coreutils pkgs.gnugrep pkgs.diffutils ];
    text = ''
  test "$(id -u)" != 0
  export HOME="$TMPDIR/home" XDG_DATA_HOME="$TMPDIR/data"
  mkdir -p "$HOME" "$XDG_DATA_HOME"
  test -x ${steam}/bin/steam
  test -x ${steam}/bin/aurora-play
  test -x ${steam}/bin/aurora-fex-vk
  test -x ${steam}/bin/aurora-core-pin
  test -x ${pkgs.steam-unwrapped}/lib/aurora-steam-native/libexec/aurora-core-pinner
  grep -qx 'Exec=aurora-play' ${steam}/share/applications/org.aurorasilicon.Play.desktop
  ${steam}/bin/aurora-play --help > /dev/null
  ${steam}/bin/aurora-fex-vk --help > /dev/null
  ${steam}/bin/aurora-core-pin --help > /dev/null
  AURORA_CORE_PIN=0 ${steam}/bin/aurora-core-pin --check > /dev/null
  test ! -e "$XDG_DATA_HOME/aurora-proton"
  test -x ${pkgs.aurora-proton}/proton
  fex_tool="${steam.fhsenv}/usr/share/steam/compatibilitytools.d/fex-aurora"
  for f in FEXCompatTool fex-compat-tool usr/bin/FEX usr/bin/FEXServerManager toolmanifest.vdf emulator.json compatibilitytool.vdf VERSIONS.txt; do
    test -e "$fex_tool/$f"
  done
  test ! -e "${disabledSystem.config.programs.steam.package.fhsenv}/usr/share/steam/compatibilitytools.d/fex-aurora"
  test -f ${pkgs.aurora-proton}/files/bin/wine
  cmp ${pkgs.aurora-proton.patchedNtdll}/lib/ntdll.so \
    ${pkgs.aurora-proton}/files/lib/wine/aarch64-unix/ntdll.so
  cmp ${pkgs.aurora-proton.patchedNtdll}/lib/winepulse.so \
    ${pkgs.aurora-proton}/files/lib/wine/aarch64-unix/winepulse.so
  for name in libarm64ecfex libwow64fex; do
    for path in "aarch64-windows/$name.dll" "aarch64-unix/$name.so"; do
      cmp "${pkgs.aurora-proton.fexWine}/lib/wine/$path" "${pkgs.aurora-proton}/files/lib/wine/$path"
    done
  done
  for dll in d3d12.dll d3d12core.dll; do
    cmp "${pkgs.aurora-proton.vkd3dProton}/lib/wine/vkd3d-proton/aarch64-windows/$dll" \
      "${pkgs.aurora-proton}/files/lib/wine/vkd3d-proton/aarch64-windows/$dll"
  done
  grep -aq 'Running rasterizer ordered views with sample interlock' \
    "${pkgs.aurora-proton}/files/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll"
  cmp ${pkgs.aurora-proton.fexWine}/share/licenses/FEX-LICENSE ${pkgs.aurora-proton}/aurora-fex-LICENSE
  cmp ${pkgs.aurora-proton.vkd3dProton}/share/licenses/vkd3d-proton-LICENSE \
    ${pkgs.aurora-proton}/aurora-vkd3d-proton-LICENSE
  test -s ${pkgs.aurora-proton}/aurora-wine-LGPL-2.1
  grep -q 'Aurora-Proton${pkgs.aurora-proton.version}' ${pkgs.aurora-proton}/compatibilitytool.vdf
  ${pkgs.python3}/bin/python3 ${../steam/test-play.py} \
    ${pkgs.steam-unwrapped}/lib/aurora-steam-native/bin/.aurora-play-wrapped ${pkgs.aurora-proton}
  ${pkgs.python3}/bin/python3 ${../steam/test-installer.py} \
    ${pkgs.steam-unwrapped}/lib/aurora-steam-native/install-steam-arm64.py
  ${pkgs.python3}/bin/python3 ${../steam/test-fex-vk.py} \
    ${steam}/bin/aurora-fex-vk
  fhs_check="$(${steam.run}/bin/steam-run aurora-fex-vk --check)"
  printf '%s\n' "$fhs_check" | grep -qFx 'host_icd: /usr/share/vulkan/icd.d/aurora_icd.aarch64.json'
  printf '%s\n' "$fhs_check" | grep -qFx 'slr_lib: ${graphicsFixture}/lib/libvulkan_aurora.so'
  host_check="$(AURORA_FEX_VK_HOST_ICD=${graphicsFixture}/share/vulkan/icd.d/aurora_icd.aarch64.json ${steam}/bin/aurora-fex-vk --check)"
  printf '%s\n' "$host_check" | grep -qFx 'slr_lib: ${graphicsFixture}/lib/libvulkan_aurora.so'
  python3 ${./steam-runtime.py} ${runtimeConfig}
  ${pkgs.python3}/bin/python3 - ${steam.fhsenv} <<'PY'
import json, pathlib, struct, sys
root = pathlib.Path(sys.argv[1])
manifests = list((root / 'usr/share/vulkan/implicit_layer.d').glob('*[Mm]ango[Hh]ud*.json'))
assert manifests, 'Steam must include the native MangoHud Vulkan layer for Play Stats'
for manifest in manifests:
    layer = json.loads(manifest.read_text())['layer']
    library = pathlib.Path(layer['library_path'])
    if not library.is_absolute():
        library = manifest.parent / library
    header = library.read_bytes()[:20]
    assert header[:6] == b'\x7fELF\x02\x01' and struct.unpack_from('<H', header, 18)[0] == 183, library
PY
    '';
  };
in
assert lib.assertMsg (failures == [ ]) "Aurora Steam module: ${lib.concatStringsSep "; " failures}";
assert !cfg.hardware.graphics.enable32Bit;
assert !cfg.services.pipewire.alsa.support32Bit;
assert !cfg.services.pulseaudio.support32Bit;
pkgs.testers.runNixOSTest {
  name = "aurora-steam-packaging";
  # Test actual unprivileged bubblewrap on a NixOS kernel, independently of
  # Ubuntu runner AppArmor policy or the Nix builder's user namespace.
  requiredFeatures.kvm = false;
  nodes.machine = _: {
    virtualisation.memorySize = 2048;
    virtualisation.diskSize = 4096;
    networking.useDHCP = false;
    console.enable = false;
    users.users.fixture = { isNormalUser = true; };
    environment.systemPackages = [ packagingTest ];
  };
  testScript = ''
    machine.start()
    machine.wait_for_unit("multi-user.target")
    machine.succeed("install -d -m 0700 -o fixture -g users /home/fixture/test-tmp")
    machine.succeed("su - fixture -c 'TMPDIR=/home/fixture/test-tmp aurora-steam-packaging-test'", timeout=1200)
  '';
}
