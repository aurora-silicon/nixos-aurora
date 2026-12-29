{ lib, callPackage, path, writeText, writeShellScriptBin, ccache, llvmPackages, openssl, binutils, aurora-bindgen, apfsEngine
, src, pin, kernelCtxrExecmem, kernelDtbAbi, kernelPatches ? [ ], configDir ? ../kernel }:
let
  # Single-word compiler wrapper so Kbuild and rust/Makefile see one CC token.
  # Uses the CI ccache directory when the Nix sandbox exposes it and it is
  # writable; otherwise (user builds, Hydra-style builders) it execs clang
  # directly, so the compiled objects are the same either way.
  #
  # nixpkgs compiles from inside the dev output, whose store path changes with
  # every pin and would change every cache key. Name the sources by a fixed
  # link instead (configurePhase), with or without a cache. CCACHE_BASEDIR
  # would make these paths relative, which -fmacro-prefix-map does not strip,
  # and a cached kernel would differ from an uncached one.
  auroraKernelCc = writeShellScriptBin "aurora-kernel-cc" ''
    if [ -n "''${AURORA_KERNEL_SOURCE:-}" ]; then
      set -- "''${@//"$AURORA_KERNEL_SOURCE"/"$AURORA_KERNEL_SOURCE_LINK"}"
    fi
    if [ -d /var/cache/aurora-ccache ] && [ -w /var/cache/aurora-ccache ]; then
      export CCACHE_DIR=/var/cache/aurora-ccache
      export CCACHE_MAXSIZE=5G
      export CCACHE_COMPRESSION=true
      export CCACHE_COMPRESSIONLEVEL=6
      export CCACHE_COMPILERCHECK=content
      export CCACHE_NOHASHDIR=true
      export CCACHE_SLOPPINESS=time_macros,include_file_mtime,include_file_ctime,random_seed
      export CCACHE_UMASK=000
      exec ${ccache}/bin/ccache ${llvmPackages.clang-unwrapped}/bin/clang "$@"
    fi
    exec ${llvmPackages.clang-unwrapped}/bin/clang "$@"
  '';
  releaseSuffix = "-${builtins.substring 0 12 pin.commit}";
  kernelRelease = pin.version + releaseSuffix;
  stableFile = path: writeText (builtins.baseNameOf path) (builtins.readFile path);
  kernelProvenance = builtins.fromJSON (builtins.readFile (configDir + "/provenance.json"));
  resolvedConfig = configDir + "/config";
  kernelBase =
    assert lib.assertMsg
      (kernelProvenance.kernel_commit == pin.commit
        && kernelProvenance.config_upstream.kernel_commit == kernelProvenance.kernel_commit)
      "Refresh the canonical ALARM resolved config together with the kernel pin";
    assert lib.assertMsg
      (builtins.hashFile "sha256" resolvedConfig == kernelProvenance.config_upstream.config_sha256)
      "The vendored ALARM resolved config does not match its provenance";
    builtins.readFile resolvedConfig;
  kernelBaseFile = writeText "config" kernelBase;
  baseConfig = lib.listToAttrs (lib.concatMap (line:
    let matched = builtins.match "(CONFIG_[^=]+)=([ym])" line;
    in lib.optional (matched != null) {
      name = builtins.elemAt matched 0; value = builtins.elemAt matched 1;
    }) (lib.splitString "\n" (kernelBase + "\n" + builtins.readFile ../kernel/nixos.config)));
  # Keep the complete builder argument set available to .override callbacks.
  # Recompute owner fragments when the inner kernel's patch list changes too.
  buildKernel = args:
    let
      overrides = import ../kernel/overrides.nix {
        inherit lib writeText;
        inherit (args) kernelPatches;
        nixpkgsPath = path;
      };
      inherit (overrides) requests configOverrides requiredOverrides optionalRequests optionalDefaults optionalPattern;
      # Optional requests must not advertise capabilities Kconfig may disable.
      config = builtins.removeAttrs args.config (map (request: request.name) optionalRequests)
        // overrides.guaranteedConfig;
      features = lib.foldr (patch: features: (patch.features or { }) // features)
        args.features args.kernelPatches;
    in ((callPackage (path + "/pkgs/os-specific/linux/kernel/build.nix") {
      rust-bindgen-unwrapped = aurora-bindgen;
    }) (args // { inherit config features; })).overrideAttrs (finalAttrs: old: {
      # NixOS consumers (including ASLR limits) need the resolved config,
      # which the kernel builder already installs in its development output.
      # Keep the configure input fragment private to the build environment.
      passthru = old.passthru // {
        configfile = "${finalAttrs.finalPackage.dev}/lib/modules/${old.passthru.modDirVersion}/build/.config";
        # Installed generations check Aura compatibility and record the DT ABI.
        auroraCtxrExecmem = kernelCtxrExecmem;
        auroraDtbAbi = kernelDtbAbi;
        auroraModuleCertificates = true;
        # The oldest aurora-avd-firmware this kernel's device trees work with
        # (modules/platform.nix checks it). The T8122 (M3) tree maps the CM3
        # SRAM at +0x90000 (linux#2586), which only the 64 KiB v4 image of
        # avd-fw ea8ae7c8 fits: the older 0x12000-byte image fails the probe
        # with -EINVAL. Fedora and ALARM carry the same requirement.
        auroraMinAvdFirmware = "0.1-unstable-2026-11-21";
        # Source overrides must not keep advertising the packaged revision.
        auroraSourceCommit = finalAttrs.src.rev or null;
      };
      env = old.env // { RUSTC_BOOTSTRAP = "1"; };
      nativeBuildInputs = old.nativeBuildInputs ++ [ binutils llvmPackages.lld ];
      # The source-tree entry point is selected by the pinned Kbuild.
      postPatch = (old.postPatch or "") + ''
        mkdir -p tools/aurora-bindgen/build/bin
        ln -s ${aurora-bindgen}/bin/bindgen tools/aurora-bindgen/build/bin/bindgen
      '';
      # Apply the pinned hardware defaults to the same base as
      # alarm-aurora. NixOS policy and owner overrides take precedence.
      configurePhase = ''
        runHook preConfigure
        export AURORA_KERNEL_SOURCE="$PWD" AURORA_KERNEL_SOURCE_LINK="$NIX_BUILD_TOP/source"
        ln -s -- "$PWD" "$AURORA_KERNEL_SOURCE_LINK"
        # nixpkgs retains this tree beside source/ in the development output.
        # Its postInstall move must not target the build directory itself.
        export buildRoot="$NIX_BUILD_TOP/build"
        mkdir -- "$buildRoot"
        cp ${kernelBaseFile} "$buildRoot/.config"
        chmod u+w "$buildRoot/.config"
        bash scripts/kconfig/merge_config.sh -m -O "$buildRoot" \
          "$buildRoot/.config" arch/arm64/configs/asahi.config \
          ${stableFile ../kernel/nixos.config}${lib.optionalString (requests != [ ]) " ${configOverrides}"}
        make "''${makeFlags[@]}" olddefconfig
        runHook postConfigure
        make -j"$NIX_BUILD_CORES" "''${makeFlags[@]}" prepare
        test "$(cat "$buildRoot/include/config/kernel.release")" = ${kernelRelease}
        buildFlags+=("KBUILD_BUILD_TIMESTAMP=$(date -u -d @$SOURCE_DATE_EPOCH)")
      '';
      postConfigure = lib.optionalString (optionalRequests != [ ]) ''
        # Optional requests may be absent or disabled by Kconfig dependencies.
        # Relax their base-config expectations to the resolved values only;
        # mandatory requests below must still match exactly.
        cat ${optionalDefaults} > "$TMPDIR/aurora-kernel-optional.config"
        grep -E ${lib.escapeShellArg "^(${optionalPattern})=|^# (${optionalPattern}) is not set$"} \
          "$buildRoot/.config" >> "$TMPDIR/aurora-kernel-optional.config" || true
      '' + ''
        python3 ${stableFile ../kernel/validate-config.py} arch/arm64/configs/asahi.config \
          ${stableFile ../kernel/nixos.config}${lib.optionalString (optionalRequests != [ ]) " \"$TMPDIR/aurora-kernel-optional.config\""}${lib.optionalString (requests != [ ]) " ${requiredOverrides}"} "$buildRoot/.config"
        python3 ${stableFile ../kernel/check-required.py} "$buildRoot/.config"
        grep -qx 'CONFIG_RUST=y' "$buildRoot/.config"
        grep -qx 'CONFIG_ARM64_16K_PAGES=y' "$buildRoot/.config"
        ctxr=false
        if grep -qx 'CONFIG_ARM64_CTXR_EXECMEM=y' "$buildRoot/.config"; then ctxr=true; fi
        if [ "$ctxr" != ${lib.boolToString kernelCtxrExecmem} ]; then
          echo "overlay.nix: set kernelCtxrExecmem = $ctxr; which this pin's configuration resolves to" >&2
          exit 1
        fi
        make "''${makeFlags[@]}" rustavailable
        make "''${makeFlags[@]}" certs/
        "$buildRoot/certs/extract-cert" "" "$TMPDIR/aurora-empty-cert"
      '';
      # apfs (aurora-silicon/apfs kmod/): the engine is pkgs/apfs-engine.nix; the
      # C glue is built and linked against this tree, like the in-tree modules.
      postBuild = (old.postBuild or "") + ''
        cp -r ${apfsEngine}/share/kmod "$TMPDIR/apfs-kmod"
        chmod -R u+w "$TMPDIR/apfs-kmod"
        cp ${apfsEngine}/lib/libapfs_kmod.a "$TMPDIR/apfs-kmod/"
        make "''${makeFlags[@]}" M="$TMPDIR/apfs-kmod" -j"$NIX_BUILD_CORES" modules
      '';
      # Keep commonMakeFlags' kmodigest rule for both builds. Kbuild strips
      # before signing. A second strip during fixup truncates the PKCS#7 trailer.
      stripExclude = old.stripExclude ++ [ "*.ko" ];
      postInstall = ''
        if [[ -v modules ]]; then
          moddir="$modules/lib/modules/${old.passthru.modDirVersion}"
          make "''${makeFlags[@]}" M="$TMPDIR/apfs-kmod" INSTALL_MOD_PATH="$modules" \
            INSTALL_MOD_DIR=extra INSTALL_MOD_STRIP=1 modules_install
          test -s "$moddir/extra/apfs.ko"
          test -s "$moddir/extra/apfs.ko.cer"
          # External modules_install leaves modules.order unchanged. Include
          # APFS in nixpkgs' ordered modules.cer and depmod's in-tree count.
          echo extra/apfs.ko >> "$moddir/modules.order"
          if [[ -r "$buildRoot/System.map" ]]; then
            depmod -ae -F "$buildRoot/System.map" -b "$modules" "${old.passthru.modDirVersion}"
            grep -qE '(^|/)extra/apfs\.ko:' "$moddir/modules.dep"
          fi
        fi
      '' + (old.postInstall or "") + ''
        printf '%s\n' ${lib.escapeShellArg (finalAttrs.src.rev or "unknown")} > "$out/aurora-source-commit"
      '';
    });
  defaults = {
  pname = "linux-aurora";
  inherit (pin) version;
  modDirVersion = kernelRelease;
  inherit src;
  configfile = kernelBaseFile;
  config = baseConfig;
  inherit (llvmPackages) stdenv;
  # Keep the native wrapped host compiler for host tools/RPATHs;
  # compile the Apple kernel and Rust bindings with pinned LLVM.
  extraMakeFlags = [ "LLVM=1" "LOCALVERSION=${releaseSuffix}" "HOSTLDFLAGS=-fuse-ld=bfd -Wl,-rpath,${lib.getLib openssl}/lib"
    "CC=${auroraKernelCc}/bin/aurora-kernel-cc"
    "LD=${llvmPackages.lld}/bin/ld.lld"
    "AR=${llvmPackages.llvm}/bin/llvm-ar"
    "NM=${llvmPackages.llvm}/bin/llvm-nm"
    "STRIP=${llvmPackages.llvm}/bin/llvm-strip"
    "OBJCOPY=${llvmPackages.llvm}/bin/llvm-objcopy"
    "OBJDUMP=${llvmPackages.llvm}/bin/llvm-objdump"
    "READELF=${llvmPackages.llvm}/bin/llvm-readelf"
    "CFLAGS_MODULE=-I${lib.getLib llvmPackages.clang-unwrapped}/lib/clang/${lib.versions.major llvmPackages.clang-unwrapped.version}/include"
    "CFLAGS_KERNEL=-I${lib.getLib llvmPackages.clang-unwrapped}/lib/clang/${lib.versions.major llvmPackages.clang-unwrapped.version}/include"
  ];
  extraMeta.branch = lib.versions.majorMinor pin.version;
  # nixpkgs' generic kernel builder sets efiBootStub; this builder does not.
  # NixOS's systemd-boot module refuses kernels without it, so declare it
  # from the config (passthru only: the kernel's output does not change).
  features = {
    rust = true;
    efiBootStub = (baseConfig.CONFIG_EFI_STUB or "n") == "y";
  };
  inherit kernelPatches;
  };
  # NixOS sets these for every kernel; neither changes a kernel without patches.
  changes = args: builtins.removeAttrs args [ "features" "randstructSeed" ] // { rev = args.src.rev or null; };
  # Any other override (a patch, an option, a source) compiles the kernel.
  selectKernel = args:
    if pin ? payload_release && kernelPatches == [ ] && changes args == changes defaults
    then callPackage ./kernel-shared.nix {
      compiled = buildKernel (args // { modDirVersion = pin.payload_release; });
      fromSource = lib.makeOverridable buildKernel defaults;
      inherit pin src;
    }
    else buildKernel args;
in lib.makeOverridable selectKernel defaults
