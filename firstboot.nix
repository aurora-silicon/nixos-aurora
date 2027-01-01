{ stdenvNoCC, lib, fetchurl, makeWrapper, bash, cryptsetup, btrfs-progs, e2fsprogs, findutils, util-linux,
  coreutils, systemd, gawk, gnugrep, gnused, python3, shadow, sudo, kbd, ckbcomp, glibc, procps }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-firstboot;
  rootTools = [ bash cryptsetup btrfs-progs e2fsprogs findutils util-linux coreutils systemd gawk gnugrep gnused ];
in stdenvNoCC.mkDerivation {
  pname = "aurora-firstboot";
  inherit (pin) version;
  src = fetchurl { name = "aurora-firstboot-${pin.commit}.tar.gz"; url = pin.source_url; hash = pin.nix_hash; };
  # aurora-platform#154, #191 and its NixOS part; drop them once the pinned
  # commit contains them.
  patches = [
    ./patches/aurora-firstboot/0001-initrd-root-order-before-dracut-initqueue.patch
    ./patches/aurora-firstboot/0002-firstboot-disk-prompt-keyboard.patch
    ./patches/aurora-firstboot/0003-boot-keymap.patch
    ./patches/aurora-firstboot/0004-keep-boot-keymap.patch
  ];
  nativeBuildInputs = [ makeWrapper ];
  dontBuild = true;
  installPhase = ''
    runHook preInstall
    make install-common PREFIX=$out
    substituteInPlace $out/lib/aurora/aurora-initrd-root \
      --replace-fail /usr/lib/aurora/vendor/omarchy-mac-encrypt $out/lib/aurora/vendor/omarchy-mac-encrypt
    mv $out/lib/aurora/aurora-initrd-root $out/lib/aurora/aurora-initrd-root.sh
    install -m755 ${./scripts/aurora-nixos-root} $out/lib/aurora/aurora-initrd-root
    # The PAM hook runs the first-boot program from the store.
    substituteInPlace $out/lib/aurora/aurora-password-hook \
      --replace-fail /usr/lib/aurora/aurora-firstboot $out/lib/aurora/aurora-firstboot
    # A session without a dialog program names the console fallback by path.
    substituteInPlace $out/lib/aurora/aurora-recovery-key \
      --replace-fail /usr/lib/aurora/aurora-recovery-key $out/lib/aurora/aurora-recovery-key
    patchShebangs $out/lib/aurora
    # kbd: the disk prompt loads the keyboard the first setup left on Boot.
    wrapProgram $out/lib/aurora/aurora-initrd-root --prefix PATH : ${lib.makeBinPath (rootTools ++ [ kbd ])}
    # The Plymouth client is the one the system runs (installed with
    # boot.plymouth.enable), so it is found in the system profile last.
    wrapProgram $out/lib/aurora/aurora-firstboot --prefix PATH : ${lib.makeBinPath (rootTools ++ [ python3 shadow sudo kbd ckbcomp glibc.getent procps ])} \
      --suffix PATH : /run/current-system/sw/bin
    # The recovery-key handoff locks and logs with util-linux. The owner's
    # session unit puts the desktop's dialog on PATH (modules/firstboot.nix);
    # one installed system-wide is found last.
    wrapProgram $out/lib/aurora/aurora-recovery-key --prefix PATH : ${lib.makeBinPath [ coreutils util-linux ]} \
      --suffix PATH : /run/current-system/sw/bin
    # NixOS declares units through its modules rather than importing /usr paths.
    rm -r $out/lib/systemd
    runHook postInstall
  '';
  passthru.initrdInputs = map lib.getBin (rootTools ++ [ kbd ]);
  meta.license = lib.licenses.mit;
}
