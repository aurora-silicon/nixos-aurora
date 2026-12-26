# The kernel aurora-silicon/linux compiles once for every distribution
# (.github/workflows/kernel-dist.yml there), in the layout of nixpkgs' kernel
# builder. `compiled` is the same kernel as a source build: it is not built,
# but supplies what the kernel package set and NixOS read from a kernel.
{ lib, stdenv, fetchurl, autoPatchelfHook, elfutils, openssl, zlib, kmod, python3, compiled, fromSource, pin, src }:
let
  release = pin.payload_release;
  modules = "lib/modules/${release}";
in stdenv.mkDerivation (finalAttrs: {
  pname = "linux-aurora";
  inherit (pin) version;
  payload = fetchurl {
    url = pin.payload_url;
    sha256 = pin.payload_sha256;
  };
  outputs = [ "out" "dev" "modules" ];
  __structuredAttrs = true;
  strictDeps = true;
  dontUnpack = true;
  dontConfigure = true;
  dontBuild = true;
  # Changing a module would break its signature.
  dontStrip = true;
  dontPatchELF = true;
  nativeBuildInputs = [ autoPatchelfHook kmod openssl python3 ];
  # Module builds run the host tools in dev.
  buildInputs = [ elfutils openssl zlib ];
  # vmlinux is an ELF file too, and not a program.
  dontAutoPatchelf = true;
  installPhase = ''
    runHook preInstall
    mkdir -p "$out" "$dev/${modules}" "$modules/lib/modules" shared
    tar -xJf "$payload" -C shared --strip-components=1

    # The archive must be the build of the pinned commit, and kernel/config
    # its configuration: NixOS modules read their options from that copy.
    test "$(cat shared/source.commit) $(cat shared/kernel.release)" = ${lib.escapeShellArg "${finalAttrs.passthru.auroraSourceCommit} ${release}"}
    cmp shared/config ${../kernel/config}
    # Only NixOS's own module signing differs: see kernel/nixos.config.
    grep -vE '^CONFIG_(MODULE_SIG_KEY|CRYPTO_ECDSA|SYSTEM_EXTRA_CERTIFICATE(_SIZE)?)=' ${../kernel/nixos.config} > nixos.config
    python3 ${../kernel/validate-config.py} nixos.config shared/config
    python3 ${../kernel/check-required.py} shared/config
    ctxr=false
    if grep -qx 'CONFIG_ARM64_CTXR_EXECMEM=y' shared/config; then ctxr=true; fi
    test "$ctxr" = ${lib.boolToString compiled.auroraCtxrExecmem}

    cp shared/Image shared/System.map "$out/"
    mkdir "$out/dtbs"
    cp -r shared/dtb/apple "$out/dtbs/"
    cp shared/source.commit "$out/aurora-source-commit"

    cp -r "shared/${modules}" "$modules/lib/modules/"
    # nixpkgs keeps each module's certificate in modules.cer and takes the
    # lines of modules.order for the kernel's own modules. One key signed all
    # of these; the archive's modules.order has apfs.ko too.
    cp shared/module-signing-cert.der "$modules/${modules}/modules.cer"
    python3 ${../kernel/verify-modules.py} --one-certificate "$out/Image" "$modules/${modules}" openssl

    cp -r shared/headers "$dev/${modules}/build"
    ln -s build "$dev/${modules}/source"
    ln -s "${modules}/build/vmlinux" "$dev/vmlinux"
    runHook postInstall
  '';
  preFixup = ''
    chmod -R u+w "$dev"
    patchShebangs --build "$dev/${modules}/build/scripts"
    autoPatchelf "$dev/${modules}/build/scripts" "$dev/${modules}/build/tools"
  '';
  passthru = compiled.passthru // {
    # perf and similar packages build from the kernel's source.
    inherit src;
    # This kernel compiled here, with NixOS's own module signing.
    inherit fromSource;
    configfile = "${finalAttrs.finalPackage.dev}/${modules}/build/.config";
    # The image trusts one key, and its private half is gone. Modules built
    # here are not signed by it, so there is no image to rebuild for them.
    auroraModuleCertificates = false;
    auroraSourceCommit = (finalAttrs.src or src).rev or "unknown";
  };
  inherit (compiled) meta;
})
