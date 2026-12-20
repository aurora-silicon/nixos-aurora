{ lib, stdenvNoCC, fetchurl, python3 }:
stdenvNoCC.mkDerivation {
  pname = "aurora-trackpad-click";
  version = "0-unstable-2026-12-20";

  src = fetchurl {
    name = "aurora-platform-4814bff.tar.gz";
    url = "https://codeload.github.com/aurora-silicon/aurora-platform/tar.gz/4814bff71842679f32e72a0dbe576a9dc3a5e5aa";
    hash = "sha256-YbBfXrLhMZjiORgqG4KZKOeoCR28dltji9RBxITzpK8=";
  };

  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ${python3}/bin/python3 -B -m unittest discover -s tests -p test_trackpad.py
    runHook postCheck
  '';

  installPhase = ''
    runHook preInstall
    make -C trackpad install DESTDIR="$TMPDIR/stage"
    mv "$TMPDIR/stage/usr" "$out"
    # NixOS owns the target links. Keep the upstream unit and its conditions.
    rm "$out/lib/systemd/system/multi-user.target.wants/aurora-trackpad-restore.service"
    substituteInPlace "$out/libexec/aurora-trackpad-click" \
      --replace-fail /usr/bin/python3 ${python3}/bin/python3
    substituteInPlace "$out/share/polkit-1/actions/org.aurorasilicon.trackpad.policy" \
      "$out/lib/udev/rules.d/65-aurora-trackpad-level.rules" \
      "$out/lib/systemd/system/aurora-trackpad-restore.service" \
      --replace-fail /usr/libexec/aurora-trackpad-click "$out/libexec/aurora-trackpad-click"
    runHook postInstall
  '';

  meta.license = [ lib.licenses.gpl2Only lib.licenses.mit ];
}
