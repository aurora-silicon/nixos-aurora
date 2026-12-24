{ stdenvNoCC, lib, fetchurl, makeWrapper, python3, openssl }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-secboot;
  py = python3.withPackages (ps: [ ps.cbor2 ps.cryptography ]);
in stdenvNoCC.mkDerivation {
  pname = "aurora-attestation-verifier";
  inherit (pin) version;
  src = fetchurl { name = "aurora-attestation-verifier-${pin.commit}.tar.gz"; url = pin.source_url; hash = pin.nix_hash; };
  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [ py openssl ];
  dontBuild = true;
  installPhase = ''
    runHook preInstall
    make install-attestation-stage1 DESTDIR=$out PREFIX=
    mkdir -p $out/bin
    for tool in reference verifier stage1_service sep_csr_service keylime_aurora_policy; do
      makeWrapper ${py}/bin/python3 "$out/bin/aurora-attest-$tool" \
        --prefix PATH : ${lib.makeBinPath [ openssl ]} \
        --add-flags "$out/lib/aurora-attestation/$tool.py"
    done
    runHook postInstall
  '';
  passthru = { inherit (pin) commit; };
  meta = {
    description = "Opt-in Aurora reference attestation verifier, CoRIM, and Keylime policy tools";
    homepage = "https://github.com/aurora-silicon/aurora-platform";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
  };
}
