{ stdenvNoCC, lib, fetchurl, makeWrapper, bash, v4l-utils, coreutils, gnugrep, gawk }:
let
  pin = (builtins.fromJSON (builtins.readFile ./sources.json)).aurora-cec;
in stdenvNoCC.mkDerivation {
  pname = "aurora-cec";
  inherit (pin) version;
  src = fetchurl {
    name = "aurora-cec-${pin.commit}.tar.gz";
    url = pin.source_url;
    hash = pin.nix_hash;
  };
  patches = [
    ./patches/0001-cec-mixed-adapters.patch
  ];
  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [ bash ];
  dontBuild = true;
  installPhase = ''
    runHook preInstall
    make install-cec PREFIX=$out
    # NixOS declares the units in modules/cec.nix with store paths.
    rm -r $out/lib/systemd
    patchShebangs $out/bin
    wrapProgram $out/bin/aurora-cec \
      --prefix PATH : ${lib.makeBinPath [ v4l-utils coreutils gnugrep gawk ]}
    runHook postInstall
  '';
  passthru = { inherit (pin) commit; };
  meta = {
    description = "HDMI-CEC TV power, input switch, and volume control for the built-in HDMI port";
    homepage = "https://github.com/aurora-silicon/aurora-platform";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "aurora-cec";
  };
}
