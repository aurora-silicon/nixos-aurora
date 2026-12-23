{ stdenvNoCC, lib, fetchurl, python3 }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-control;
in stdenvNoCC.mkDerivation {
  pname = "aurora-control";
  inherit (pin) version;
  src = fetchurl {
    name = "aurora-control-${pin.commit}.tar.gz";
    url = pin.source_url;
    hash = pin.nix_hash;
  };
  nativeBuildInputs = [ python3 ];
  buildInputs = [ python3 ];
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    python3 -m unittest tests.test_control
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    make install-control PREFIX=$out
    runHook postInstall
  '';
  passthru = { inherit (pin) commit; };
  meta = {
    description = "Change Aurora settings of this Mac, such as the notch area";
    homepage = "https://github.com/aurora-silicon/aurora-platform";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "aurora-control";
  };
}
