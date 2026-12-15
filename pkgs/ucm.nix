{ lib, stdenvNoCC, symlinkJoin, alsa-ucm-conf, src, pin, extraPatches ? [ ] }:
let
  models = stdenvNoCC.mkDerivation {
    pname = "aurora-ucm-models";
    inherit (pin) version;
    inherit src;
    patches = extraPatches;
    dontBuild = true;
    installPhase = ''
      runHook preInstall
      mkdir -p "$out/share/alsa"
      cp -r ucm2 "$out/share/alsa/"
      echo ${pin.commit} > "$out/.aurora-ucm-commit"
      runHook postInstall
    '';
  };
in symlinkJoin {
  pname = "alsa-ucm-conf-aurora";
  inherit (models) version src;
  paths = [ models alsa-ucm-conf ];
  postBuild = ''
    test "$(cat "$out/.aurora-ucm-commit")" = ${pin.commit}
    grep -qF 'Include.arraymic.File "/conf.d/aop_audio/ArrayMic.conf"' \
      "$out/share/alsa/ucm2/conf.d/aop_audio/3chan/HiFi.conf"
    grep -qF 'Include.micjack.File "/conf.d/aop_audio/MicJack.conf"' \
      "$out/share/alsa/ucm2/conf.d/aop_audio/ArrayMic.conf"
    grep -qF 'JackControl "Internal Mic Jack"' \
      "$out/share/alsa/ucm2/conf.d/aop_audio/MicJack.conf"
    test -f "$out/share/alsa/ucm2/conf.d/macaudio/MacBook Neo J700.conf"
    grep -qF "cset \"name='Speaker Playback Mux' 'Secondary'\"" \
      "$out/share/alsa/ucm2/conf.d/macaudio/cs42l84/HiFi-jack.conf"
    grep -qF 'Comment "External Headphones"' \
      "$out/share/alsa/ucm2/conf.d/macaudio/cs42l83/Headphones.conf"
    grep -qF 'Comment "External Headphones"' \
      "$out/share/alsa/ucm2/conf.d/macaudio/cs42l84/Headphones.conf"
    grep -qF 'Comment "External Headphones"' \
      "$out/share/alsa/ucm2/conf.d/macaudio/cs42l84/HiFi-jack.conf"
    test -s "$out/share/alsa/ucm2/conf.d/aop_audio/aop_audio.conf"
    test -s "$out/share/alsa/ucm2/conf.d/aop_audio/mic/HiFi.conf"
  '';
  passthru.commit = pin.commit;
  meta = {
    description = "Aurora model profiles with native common ALSA UCM definitions";
    homepage = "https://github.com/aurora-silicon/alsa-ucm-conf-asahi";
    license = lib.licenses.bsd3;
    platforms = [ "aarch64-linux" ];
  };
}
