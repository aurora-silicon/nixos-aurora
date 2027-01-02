{ stdenv, lib, fetchurl, coreutils }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-memory-pager;
in stdenv.mkDerivation {
  pname = "aurora-memory-pager";
  inherit (pin) version;
  src = fetchurl {
    name = "aurora-memory-pager-${pin.commit}.tar.gz";
    url = pin.source_url;
    hash = pin.nix_hash;
  };
  sourceRoot = "${pin.archive_root}/memory/pager";
  doCheck = stdenv.buildPlatform.canExecute stdenv.hostPlatform;
  installFlags = [ "PREFIX=$(out)" "SYSCONFDIR=$(out)/etc" ];
  postInstall = ''
    substituteInPlace "$out/lib/systemd/system/aurora-pagerd.service" \
      --replace-fail /usr/bin/kill ${coreutils}/bin/kill
  '';
  passthru = { inherit (pin) commit; };
  meta = {
    description = "On-demand encrypted swapfiles and compressed memory for Aurora";
    homepage = pin.repository;
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "aurora-pagerd";
  };
}
