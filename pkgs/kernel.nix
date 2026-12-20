{ lib, callPackage, path, writeText, llvmPackages, openssl, binutils, aurora-bindgen, apfsEngine
, src, pin, kernelCtxrExecmem, kernelDtbAbi, kernelPatches ? [ ], configDir ? ../kernel }:
let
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
        make "''${makeFlags[@]}" prepare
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
      # Kbuild signs the modules with the key this build puts in the kernel, as on
      # ALARM and Fedora. nixpkgs' kmodigest signatures need CRYPTO_ECDSA and their
      # certificates in the image, which this configuration doesn't have.
      makeFlags = lib.filter (flag: !lib.hasPrefix "cmd_sign=" flag) old.makeFlags;
      # INSTALL_MOD_STRIP strips each module before it's signed; stripping it again
      # would drop the signature.
      stripExclude = old.stripExclude ++ [ "*.ko" ];
      # nixpkgs folds each module's kmodigest certificate into modules.cer, so give
      # it empty ones. The signatures are checked here, before nixpkgs' make clean
      # removes the build's certificate (and its key) from the build tree.
      postInstall = ''
        if [[ -v modules ]]; then
          moddir="$modules/lib/modules/${old.passthru.modDirVersion}"
          # Installed with the kernel's modules, so it is signed with this build's
          # key and checked below with them. 'modprobe apfs' works on a stock install.
          make "''${makeFlags[@]}" M="$TMPDIR/apfs-kmod" INSTALL_MOD_PATH="$modules" \
            INSTALL_MOD_DIR=extra INSTALL_MOD_STRIP=1 modules_install
          test -f "$moddir/extra/apfs.ko"
          if [[ -r "$buildRoot/System.map" ]]; then
            depmod -ae -F "$buildRoot/System.map" -b "$modules" "${old.passthru.modDirVersion}"
            grep -qE '(^|/)extra/apfs\.ko:' "$moddir/modules.dep"
          fi
          (cd -- "$moddir" && sed 's/$/.cer/' modules.order | xargs -r -d'\n' touch --)
          if [[ -n $(find "$moddir" -name '*.ko' -print -quit) ]] &&
              grep -qx 'CONFIG_MODULE_SIG=y' "$buildRoot/.config"; then
            # Every module's signature verifies against the certificate built into
            # this kernel. sign-file appends a PKCS#7 blob, its 12-byte
            # module_signature (sig_len big-endian in the last 4) and a 28-byte marker.
            # modinfo can't read the signer: nixpkgs' kmod has no OpenSSL.
            cert="$buildRoot/certs/signing_key.x509"
            if [[ ! -f $cert ]]; then
              echo "no module signing certificate at $cert" >&2
              exit 1
            fi
            openssl=${lib.getBin openssl}/bin/openssl
            "$openssl" x509 -inform DER -in "$cert" -out "$TMPDIR/aurora-module-cert.pem"
            serial=$("$openssl" x509 -inform DER -in "$cert" -noout -serial | cut -d= -f2)
            signed=0 bad=0
            while IFS= read -r -d "" ko; do
              if [[ "$(tail -c 28 "$ko")" == "~Module signature appended~" ]]; then
                size=$(stat -c %s "$ko")
                siglen=$(tail -c 32 "$ko" | head -c 4 | od -An -tu4 --endian=big | tr -d ' ')
                tail -c $((siglen + 40)) "$ko" | head -c "$siglen" > "$TMPDIR/aurora-module-sig"
                head -c $((size - siglen - 40)) "$ko" > "$TMPDIR/aurora-module-body"
                if "$openssl" cms -verify -binary -inform DER -in "$TMPDIR/aurora-module-sig" \
                    -content "$TMPDIR/aurora-module-body" -certfile "$TMPDIR/aurora-module-cert.pem" \
                    -nointern -noverify -out /dev/null 2>/dev/null; then
                  signed=$((signed + 1))
                  continue
                fi
              fi
              echo "module not signed by the built-in certificate: $ko" >&2
              bad=$((bad + 1))
            done < <(find "$moddir" -name '*.ko' -print0)
            rm -f -- "$TMPDIR"/aurora-module-{cert.pem,sig,body}
            echo "modules signed by the built-in certificate (serial $serial): $signed, other: $bad"
            if (( bad > 0 )); then
              exit 1
            fi
          fi
        fi
      '' + (old.postInstall or "") + ''
        printf '%s\n' ${lib.escapeShellArg (finalAttrs.src.rev or "unknown")} > "$out/aurora-source-commit"
      '';
    });
in lib.makeOverridable buildKernel {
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
    "CC=${llvmPackages.clang-unwrapped}/bin/clang"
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
}
