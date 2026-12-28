# The Rust engine of aurora-silicon/apfs kmod/ (libapfs_kmod.a), built offline:
# the engine's crates and the crates rust-src's sysroot lock names (build-std
# resolves that whole workspace) come from fixed-output vendors. pkgs/kernel.nix
# links it with the C glue and installs apfs.ko with the kernel's modules.
# Refresh cargoHash with the apfs pin and stdHash with nixpkgs' rustc.
{ lib, stdenv, runCommand, rustPlatform, cargo, rustc, runtimeShell, src, pin }:
let
  tree = runCommand "apfs-${builtins.substring 0 12 pin.commit}-source" { } ''
    mkdir -p $out
    tar -xzf ${src} -C $out --strip-components=1
  '';
  engineVendor = rustPlatform.fetchCargoVendor {
    name = "apfs-engine";
    src = "${tree}/crates/apfs-kmod";
    hash = "sha256-B/KdbS7/ZknH6zY8HkFJ8cSmdZ8ROIcGTzr3UmjX2OQ=";
  };
  stdVendor = rustPlatform.fetchCargoVendor {
    name = "rust-lib-src";
    src = rustPlatform.rustLibSrc;
    hash = "sha256-kUUC6D6xrFap7+gn+lq1i3lBawfzbnUmDfB5QIvLnYA=";
  };
in stdenv.mkDerivation {
  pname = "apfs-engine";
  version = "${pin.version}-${builtins.substring 0 12 pin.commit}";
  src = tree;
  nativeBuildInputs = [ cargo rustc ];
  dontConfigure = true;
  # Kbuild links the archive; strip would only drop its debug info, keep it as built.
  dontStrip = true;
  buildPhase = ''
    runHook preBuild
    # kmod/Makefile's engine step: the cargo configuration uses -Z flags.
    export RUSTC_BOOTSTRAP=1 CARGO_HOME=$TMPDIR/cargo-home
    mkdir -p $CARGO_HOME $TMPDIR/vendor
    for v in ${engineVendor} ${stdVendor}; do
      for d in $v/source-registry-0/*/; do
        n=$(basename $d)
        [ -e $TMPDIR/vendor/$n ] || ln -s $d $TMPDIR/vendor/$n
      done
    done
    printf '[source.crates-io]\nreplace-with = "vendored"\n[source.vendored]\ndirectory = "%s"\n' \
      $TMPDIR/vendor > $CARGO_HOME/config.toml
    # build-std needs rust-src in rustc's sysroot, which nixpkgs keeps apart.
    real=$(rustc --print sysroot)
    sysroot=$TMPDIR/sysroot
    mkdir -p $sysroot/lib/rustlib/src/rust
    for e in $real/lib/*; do [ "''${e##*/}" = rustlib ] || ln -s $e $sysroot/lib/; done
    for e in $real/lib/rustlib/*; do ln -s $e $sysroot/lib/rustlib/; done
    ln -s ${rustPlatform.rustLibSrc} $sysroot/lib/rustlib/src/rust/library
    printf '#!%s\nexec %s --sysroot %s "$@"\n' ${runtimeShell} $(command -v rustc) $sysroot > $TMPDIR/rustc
    chmod +x $TMPDIR/rustc
    export RUSTC=$TMPDIR/rustc
    (cd crates/apfs-kmod && cargo build --release --offline --locked)
    runHook postBuild
  '';
  installPhase = ''
    runHook preInstall
    install -Dm644 crates/apfs-kmod/target/aarch64-unknown-none-softfloat/release/libapfs_kmod.a \
      $out/lib/libapfs_kmod.a
    mkdir -p $out/share
    cp -r kmod $out/share/kmod
    runHook postInstall
  '';
  passthru = { inherit tree; };
  meta.license = lib.licenses.gpl2Only;
}
