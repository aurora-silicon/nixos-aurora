{ stdenvNoCC, lib, fetchurl, python3 }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-secboot;
in stdenvNoCC.mkDerivation {
  pname = "aurora-attestation-client";
  inherit (pin) version;
  src = fetchurl { name = "aurora-attestation-client-${pin.commit}.tar.gz"; url = pin.source_url; hash = pin.nix_hash; };
  buildInputs = [ python3 ];
  dontBuild = true;
  installPhase = ''
    runHook preInstall
    make install-attestation-client DESTDIR=$out PREFIX=
    patchShebangs $out/bin
    runHook postInstall
  '';
  passthru = { inherit (pin) commit; };
  meta = {
    description = "Opt-in Aurora SEP and TPM attestation quote collector";
    homepage = "https://github.com/aurora-silicon/aurora-platform";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "aurora-attest-collect";
  };
}
