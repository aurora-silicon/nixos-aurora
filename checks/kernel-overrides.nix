{ pkgs }:
let
  inherit (pkgs) lib;
  default = pkgs.linux-asahi.kernel;
  # Every override compiles the kernel (pkgs/kernel.nix), so they are tested
  # against the compiled one and not the build shared by every distribution.
  base = default.fromSource or default;
  revision = "1111111111111111111111111111111111111111";
  sourceOverride = base.override { src = base.src // { rev = revision; }; };
  attrsSourceOverride = base.overrideAttrs { src = base.src // { rev = revision; }; };
  unknownSource = base.override { src = builtins.removeAttrs base.src [ "rev" ]; };
  manifest = kernel: builtins.fromJSON (builtins.unsafeDiscardStringContext (import ../modules/parity.nix {
    inherit pkgs;
    config = {
      boot.kernelPackages = { inherit kernel; };
      aurora.audio = { skipLockedControls = true; initrdSequencer = true; };
      aurora.fexMesa.enable = false;
      aurora.flatpak.enable = false;
      aurora.systemFixes.malcontentSignal = true;
    };
  }).environment.etc."aurora/parity.json".text);
  withPatch = patch: (pkgs.linux-asahi.override {
    _kernelPatches = [ ({ name = "aurora-config-override-test"; patch = null; } // patch) ];
  }).kernel;
  structured = withPatch { structuredExtraConfig.DUMMY = lib.kernel.no; };
  legacy = withPatch { extraConfig = "DUMMY n"; };
  repeated = withPatch { extraConfig = "DUMMY m\nDUMMY n"; };
  commented = withPatch { extraConfig = "# Disable the optional network device\nDUMMY n # owner override"; };
  forced = (pkgs.linux-asahi.override {
    _kernelPatches = [
      { name = "request-dummy"; patch = null; structuredExtraConfig.DUMMY = lib.kernel.yes; }
      { name = "force-no-dummy"; patch = null; structuredExtraConfig.DUMMY = lib.mkForce lib.kernel.no; }
    ];
  }).kernel;
  hostname = withPatch { structuredExtraConfig.DEFAULT_HOSTNAME = lib.kernel.freeform "custom-host"; };
  legacyHostname = withPatch { extraConfig = "DEFAULT_HOSTNAME custom-host"; };
  quotedHostname = withPatch { extraConfig = ''DEFAULT_HOSTNAME "custom # host" # keep the quoted hash''; };
  optional = withPatch {
    structuredExtraConfig.AURORA_TEST_ABSENT = lib.kernel.option lib.kernel.yes;
  };
  optionalDisabled = withPatch { structuredExtraConfig.DUMMY = lib.kernel.option lib.kernel.yes; };
  missingRequired = withPatch { structuredExtraConfig.DM_CRYPT = lib.kernel.no; };
  feature = withPatch { features.auroraTest = true; };
  inner = base.override {
    kernelPatches = [ {
      name = "inner-kernel-override";
      patch = null;
      structuredExtraConfig.DUMMY = lib.kernel.no;
      features.auroraInner = true;
    } ];
  };
  afterAttrs = (base.overrideAttrs (old: {
    passthru = old.passthru // { auroraOverrideAttrs = true; };
    postConfigure = old.postConfigure + ''
      touch "$TMPDIR/aurora-override-attrs"
    '';
  })).override (args: {
    inherit (inner) kernelPatches;
    features = args.features // { auroraCallback = true; };
    extraMakeFlags = args.extraMakeFlags ++ [ "AURORA_TEST_CALLBACK=1" ];
  });
  sourceFragments = pkgs.runCommand "aurora-kernel-configure-test-source" { } ''
    mkdir -p $out
    tar -xzf ${base.src} -C $out --strip-components=1 --wildcards \
      '*/scripts/kconfig/merge_config.sh' '*/arch/arm64/configs/asahi.config'
  '';
  # Only Kbuild resolution is simulated. The actual configurePhase must copy
  # the ALARM base and use the pinned kernel's merge_config.sh for the shared,
  # NixOS and owner fragments before applying synthetic dependency changes.
  resolveFixture = pkgs.writeText "resolve-kernel-fixture.py" ''
    from pathlib import Path
    import sys
    lines = {}
    config = Path(sys.argv[1])
    for path in [config, Path(sys.argv[2])]:
        for line in path.read_text().splitlines():
            if line.startswith('CONFIG_'):
                lines[line.split('=', 1)[0]] = line
            elif line.startswith('# CONFIG_') and line.endswith(' is not set'):
                lines[line.split()[1]] = line
    lines.pop('CONFIG_AURORA_TEST_ABSENT', None)
    config.write_text('\n'.join(lines.values()) + '\n')
  '';
  configureHook = name: kernel: changes: pkgs.writeShellScript "kernel-configure-${name}" ''
    set -euo pipefail
    makeFlags=()
    buildFlags=()
    export SOURCE_DATE_EPOCH=1
    sourceDirectory="$PWD"
    postConfigure() {
      ${kernel.postConfigure}
    }
    runHook() {
      case "$1" in
        preConfigure) : ;;
        postConfigure) postConfigure ;;
        *) return 1 ;;
      esac
    }
    make() {
      if [[ "''${!#}" == modules_install ]]; then
        # Exercise the real signer and nixpkgs certificate aggregation.
        echo modules_install >> "$NIX_BUILD_TOP/make-calls"
        extra="$modules/lib/modules/${base.modDirVersion}/extra"
        mkdir -p "$extra"
        echo 'fixture apfs module' > "$extra/apfs.ko"
        ${lib.getExe pkgs.kmodigest} "$extra/apfs.ko"
        cp "$extra/apfs.ko.cer" "$TMPDIR/apfs.cer"
        return 0
      fi
      while [[ $# -gt 1 && $1 == -* ]]; do
        shift
      done
      echo "$1" >> "$NIX_BUILD_TOP/make-calls"
      case "$1" in
        olddefconfig)
          cp "$buildRoot/.config" "$NIX_BUILD_TOP/merged.config"
          python3 ${resolveFixture} "$buildRoot/.config" ${pkgs.writeText "kconfig-result-${name}" changes}
          ;;
        certs/)
          mkdir -p "$buildRoot/certs"
          printf '#!${pkgs.runtimeShell}\n: > "$2"\n' > "$buildRoot/certs/extract-cert"
          chmod +x "$buildRoot/certs/extract-cert"
          ;;
        prepare)
          mkdir -p "$buildRoot/include/config" "$buildRoot/arch/arm64"
          echo "fixture vmlinux" > "$buildRoot/vmlinux"
          echo ${lib.escapeShellArg base.modDirVersion} > "$buildRoot/include/config/kernel.release"
          ;;
        rustavailable|clean) : ;;
        outputmakefile) printf 'KBUILD_OUTPUT=%s\n' "$buildRoot" > "$buildRoot/Makefile" ;;
        *) return 1 ;;
      esac
    }
    ${kernel.configurePhase}
    test "$PWD" = "$sourceDirectory"
    test "$buildRoot" = "$NIX_BUILD_TOP/build"
    test ! -e "$sourceDirectory/build"
    ${kernel.postInstall}
    test "$(cat "$out/aurora-source-commit")" = ${lib.escapeShellArg (
      if kernel.auroraSourceCommit == null then "unknown" else kernel.auroraSourceCommit
    )}
    test ! -e "$NIX_BUILD_TOP/build"
    test -s "$dev/lib/modules/${base.modDirVersion}/build/.config"
    test -f "$dev/lib/modules/${base.modDirVersion}/source/Makefile"
    test "$(readlink "$dev/vmlinux")" = "$dev/lib/modules/${base.modDirVersion}/build/vmlinux"
    grep -qxF "KBUILD_OUTPUT=$dev/lib/modules/${base.modDirVersion}/build" "$dev/lib/modules/${base.modDirVersion}/build/Makefile"
    dir="$modules/lib/modules/${base.modDirVersion}"
    cat "$TMPDIR/fixture.cer" "$TMPDIR/apfs.cer" | cmp - "$dir/modules.cer"
    test ! -e "$dir/fixture.ko.cer"
    test ! -e "$dir/extra/apfs.ko.cer"
    printf 'fixture.ko:\nextra/apfs.ko:\n' > "$dir/modules.dep"
    cat "$dir/modules.cer" >> "$out/Image"
    python3 ${../kernel/verify-modules.py} "$out/Image" "$dir" ${lib.getExe pkgs.openssl}
    test ! -L "$modules/lib/modules/${base.modDirVersion}/build"
  '';
  exercise = name: kernel: changes: failure: ''
    (
      mkdir -p ${name}/tmp
      export NIX_BUILD_TOP="$PWD/${name}" TMPDIR="$PWD/${name}/tmp"
      export dev="$NIX_BUILD_TOP/dev" out="$NIX_BUILD_TOP/out" modules="$NIX_BUILD_TOP/modules"
      sourceDirectory="$dev/lib/modules/${base.modDirVersion}/source"
      mkdir -p "$sourceDirectory" "$out" "$modules/lib/modules/${base.modDirVersion}"
      cp -r ${sourceFragments}/. "$sourceDirectory/"
      chmod -R u+w "$sourceDirectory"
      cd "$sourceDirectory"
      mkdir -p drivers/firmware/efi/libstub rust
      echo '# fixture kernel Makefile' > Makefile
      touch drivers/firmware/efi/libstub/fixture.h rust/Makefile
      ln -s "$dev/lib/modules/${base.modDirVersion}/build" "$modules/lib/modules/${base.modDirVersion}/build"
      printf 'fixture.ko\n' > "$modules/lib/modules/${base.modDirVersion}/modules.order"
      module="$modules/lib/modules/${base.modDirVersion}/fixture.ko"
      echo 'fixture in-tree module' > "$module"
      ${lib.getExe pkgs.kmodigest} "$module"
      cp "$module.cer" "$TMPDIR/fixture.cer"
      ${if failure == null then ''
        ${configureHook name kernel changes}
        test -s "$dev/lib/modules/${base.modDirVersion}/build/include/config/kernel.release"
        test -f "$TMPDIR/aurora-empty-cert"
        printf 'olddefconfig\nrustavailable\ncerts/\nprepare\nmodules_install\nclean\noutputmakefile\n' > "$NIX_BUILD_TOP/expected-make-calls"
        diff -u "$NIX_BUILD_TOP/expected-make-calls" "$NIX_BUILD_TOP/make-calls"
      '' else ''
        if ${configureHook name kernel changes} > failure.log 2>&1; then
          echo 'kernel validation unexpectedly accepted ${name}' >&2
          exit 1
        fi
        grep -F ${lib.escapeShellArg failure} failure.log
      ''}
    )
  '';

in
assert lib.assertMsg (!(default ? fromSource)
  || (!default.auroraModuleCertificates && structured.auroraModuleCertificates
    && (default.override { inherit (structured) kernelPatches; }).drvPath == structured.drvPath
    && (default.override { features.auroraTest = true; }).drvPath == default.drvPath
    && (default.override { src = base.src // { rev = revision; }; }).auroraModuleCertificates))
  "The shared kernel build must be used unchanged, and any override must compile the kernel";
assert lib.assertMsg (default.auroraSourceCommit == default.src.rev
  && (manifest default).kernelCommit == default.src.rev)
  "The packaged kernel and parity manifest must identify their source";
assert lib.assertMsg (lib.any (lib.hasPrefix "cmd_sign=${lib.getExe pkgs.kmodigest}") base.makeFlags
  && lib.any (lib.hasPrefix "cmd_sign=${lib.getExe pkgs.kmodigest}") base.commonMakeFlags)
  "In-tree and external modules must use the same deterministic signing command";
assert lib.assertMsg (base.auroraSourceCommit == base.src.rev
  && (manifest base).kernelCommit == base.src.rev)
  "The default kernel and parity manifest must identify their source";
assert lib.assertMsg (sourceOverride.auroraSourceCommit == revision
  && attrsSourceOverride.auroraSourceCommit == revision
  && (manifest sourceOverride).kernelCommit == revision
  && (manifest attrsSourceOverride).kernelCommit == revision)
  "Source overrides must update installed and manifest provenance";
assert lib.assertMsg (unknownSource.auroraSourceCommit == null
  && (manifest unknownSource).kernelCommit == null)
  "An unidentified source must not inherit the packaged commit";
assert lib.assertMsg (base.config.isEnabled "DUMMY") "Kernel override test requires the baseline dummy driver";
assert lib.assertMsg (!structured.config.isEnabled "DUMMY" && structured.drvPath != base.drvPath)
  "Kernel structuredExtraConfig must affect both build inputs and option metadata";
assert lib.assertMsg (!legacy.config.isEnabled "DUMMY" && legacy.drvPath != base.drvPath)
  "Kernel legacy extraConfig must affect both build inputs and option metadata";
assert lib.assertMsg (!repeated.config.isEnabled "DUMMY")
  "Later legacy kernel settings must override earlier ones";
assert lib.assertMsg (!forced.config.isEnabled "DUMMY")
  "Structured kernel settings must preserve mkForce priorities";
assert lib.assertMsg (hostname.config.getValue "DEFAULT_HOSTNAME" == ''"custom-host"'')
  "Bare string kernel settings must be quoted in Kconfig format";
assert lib.assertMsg (optional.drvPath != base.drvPath)
  "Optional kernel settings must reach Kconfig";
assert lib.assertMsg (!optional.config.isEnabled "AURORA_TEST_ABSENT"
  && !optionalDisabled.config.isEnabled "DUMMY")
  "Optional requests must not advertise unverified capabilities to NixOS";
assert lib.assertMsg (!commented.config.isEnabled "DUMMY")
  "Legacy configuration comments must not become setting values";
assert lib.assertMsg (feature.features.auroraTest or false)
  "Kernel patch feature metadata must be preserved";
assert lib.assertMsg (!inner.config.isEnabled "DUMMY" && inner.features.auroraInner)
  "Inner kernel overrides must regenerate config and patch features";
assert lib.assertMsg ((inner.override { inherit (base) kernelPatches; }).drvPath == base.drvPath)
  "Restoring the baseline kernel patches must restore the baseline derivation";
assert lib.assertMsg (afterAttrs.auroraOverrideAttrs && afterAttrs.features.auroraCallback
  && !afterAttrs.config.isEnabled "DUMMY" && lib.elem "AURORA_TEST_CALLBACK=1" afterAttrs.makeFlags)
  "Kernel override callbacks and overrideAttrs must remain composable";
pkgs.runCommand "aurora-kernel-overrides" { nativeBuildInputs = [ pkgs.python3 ]; } ''
  ${exercise "base" base "" null}
  ${exercise "source-override" sourceOverride "" null}
  ${exercise "attrs-source-override" attrsSourceOverride "" null}
  ${exercise "unknown-source" unknownSource "" null}
  ${exercise "structured" structured "" null}
  ${exercise "inner-structured" inner "" null}
  ${exercise "inner-after-attrs" afterAttrs "" null}
  test -f inner-after-attrs/tmp/aurora-override-attrs
  for path in fixture.ko extra/apfs.ko modules.cer; do
    cmp "base/modules/lib/modules/${base.modDirVersion}/$path" "source-override/modules/lib/modules/${base.modDirVersion}/$path"
  done
  ${exercise "forced" forced "" null}
  ${exercise "legacy" legacy "" null}
  ${exercise "repeated" repeated "" null}
  ${exercise "commented" commented "" null}
  ${exercise "hostname" hostname "" null}
  ${exercise "legacy-hostname" legacyHostname "" null}
  ${exercise "quoted-hostname" quotedHostname "" null}
  ${exercise "optional-absent" optional "" null}
  ${exercise "optional-disabled" optionalDisabled "# CONFIG_DUMMY is not set\n" null}
  ${exercise "optional-enabled" optionalDisabled "" null}
  ${exercise "mandatory-mismatch" structured "CONFIG_DUMMY=m\n" "CONFIG_DUMMY: wanted n, got m"}
  ${exercise "hardware-capability" base "# CONFIG_APPLE_SEP is not set\n" "CONFIG_APPLE_SEP: wanted m, got n"}
  ${exercise "required-capability" missingRequired "" "CONFIG_DM_CRYPT"}
  python3 - ${../kernel/config} ${sourceFragments}/arch/arm64/configs/asahi.config \
    ${../kernel/nixos.config} base/dev/lib/modules/${base.modDirVersion}/build/.config <<'PY'
  from pathlib import Path
  import sys
  def values(paths):
      result = {}
      for path in paths:
          for line in Path(path).read_text().splitlines():
              if line.startswith('CONFIG_'):
                  name, value = line.split('=', 1)
                  result[name] = value
              elif line.startswith('# CONFIG_') and line.endswith(' is not set'):
                  result[line.split()[1]] = 'n'
      return result
  assert values(sys.argv[1:-1]) == values(sys.argv[-1:]), 'ALARM/asahi/NixOS merge differs'
  PY
  touch $out
''
