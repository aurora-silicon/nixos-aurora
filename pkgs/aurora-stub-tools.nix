# Tools for upgrading an existing Aurora or Asahi boot stub from Linux:
# aurora-stub and apfuse (aurora-silicon/apfs crates, built with cargo from the
# pinned lock file), and aurora-upgrade with its helpers (aurora-installer
# tools/upgrade). Two pinned sources, one package, as on Fedora, ALARM and
# Debian (aurora-upgrade there). Testing is the beta channel, so the package
# ships the beta Stage 1 metadata keys, which aurora-stub reads under
# /usr/share/aurora-stub/keys/stage1-metadata; modules/upgrade.nix links that
# path and /usr/bin/openssl on NixOS.
{ lib, rustPlatform, python3, gnumake, makeWrapper, openssl, util-linux, e2fsprogs, zstd, curl
, coreutils, aurora-bless, aurora-nvram, src, pin, installerSrc, installerPin }:
assert lib.assertMsg (lib.versionAtLeast openssl.version "3.5")
  "aurora-stub-tools needs OpenSSL 3.5 or newer for the hybrid Stage 1 signature check";
rustPlatform.buildRustPackage {
  pname = "aurora-stub-tools";
  version = "${pin.version}-${builtins.substring 0 12 pin.commit}";
  inherit src;
  cargoLock.lockFile = ./../locks/apfs.Cargo.lock;
  nativeBuildInputs = [ python3 gnumake makeWrapper ];
  buildInputs = [ openssl ];
  # The two crates this package ships; the kernel engine and the harness are
  # other packages' business.
  cargoBuildFlags = [ "-p" "aurora-stub" "-p" "apfuse-cli" ];
  cargoTestFlags = [ "-p" "aurora-stub" ];
  doCheck = true;
  # aurora-stub's HTTPS TSS tests generate certificates with openssl.
  nativeCheckInputs = [ openssl ];
  # The recovery helpers run under macOS Recovery: keep their interpreters.
  dontPatchShebangs = true;
  checkFlags = [ "--test-threads=2" ];
  postPatch = ''
    mkdir installer
    tar -xzf ${installerSrc} -C installer --strip-components=1
  '';
  postInstall = ''
    root=$PWD
    bin=$out/bin
    # Make installs into an existing root; the cargo install above already
    # placed aurora-stub and apfuse.
    make -C $root/installer/tools/upgrade install PREFIX= DESTDIR=$out
    # buildRustPackage built the binaries; install-beta takes them from there.
    stub=$(find target -path '*/release/aurora-stub' -type f | head -n1)
    test -n "$stub"
    make -C crates/aurora-stub install-beta DESTDIR=$out AURORA_STUB=$PWD/$stub
    # install-beta stages /usr/...; move the tree under $out and point the
    # unit at the store path.
    if [ -d $out/usr ]; then
      cp -a $out/usr/. $out/
      rm -rf $out/usr
    fi
    mkdir -p $out/lib/systemd/system
    if [ -e $out/lib/systemd/system/aurora-stub-finish.service ]; then
      substituteInPlace $out/lib/systemd/system/aurora-stub-finish.service \
        --replace-fail /usr/bin/aurora-stub $out/bin/aurora-stub
    fi
    # The two Python entry points run with this interpreter; the shell
    # helpers keep /bin/sh for Recovery.
    for f in aurora-upgrade aurora-esp-check aurora_owner.py; do
      patchShebangs --host $bin/$f
    done
    # The tools they call: the startup-volume selector and NVRAM tools, util-linux,
    # e2fsprogs (container growth), zstd, curl and OpenSSL for the IPSW and
    # Stage 1 downloads.
    for f in aurora-upgrade aurora-stub; do
      wrapProgram $bin/$f --suffix PATH : $bin:${lib.makeBinPath [ aurora-bless aurora-nvram util-linux e2fsprogs zstd curl openssl coreutils ]}
    done
    install -Dm644 installer/tools/upgrade/README.md $out/share/doc/aurora-stub-tools/README.aurora-upgrade.md
    install -Dm644 docs/upgrade-stub.md $out/share/doc/aurora-stub-tools/upgrade-stub.md
    install -Dm644 -t $out/share/licenses/aurora-stub-tools \
      LICENSES/MIT.txt LICENSES/GPL-2.0.txt LICENSES/BSD-3-Clause-lzfse.txt LICENSES/Unicode-3.0.txt
  '';
  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    $out/bin/aurora-upgrade --help | grep -F -- --check
    $out/bin/aurora-stub --help 2>&1 | grep -F finish-upgrade
    grep -Fx "ExecStart=$out/bin/aurora-stub finish-upgrade" $out/lib/systemd/system/aurora-stub-finish.service
    test -f $out/share/aurora-stub/keys/stage1-metadata/beta.pub
    test "$(cat $out/etc/aurora/channel)" = beta
    cmp installer/tools/upgrade/aurora-stage1-enrol.sh $out/lib/aurora/aurora-stage1-enrol.sh
    runHook postInstallCheck
  '';
  passthru.commit = pin.commit;
  passthru.installerCommit = installerPin.commit;
  meta = {
    description = "Upgrade an Aurora or Asahi boot stub in place from Linux (aurora-upgrade, aurora-stub, apfuse)";
    homepage = "https://github.com/aurora-silicon/aurora-installer";
    license = with lib.licenses; [ mit gpl2Only bsd3 ];
    mainProgram = "aurora-upgrade";
    platforms = [ "aarch64-linux" ];
  };
}
