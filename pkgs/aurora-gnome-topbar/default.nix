{ lib, stdenvNoCC, glib, python3 }:

stdenvNoCC.mkDerivation {
  pname = "aurora-gnome-topbar";
  version = "44.71";
  dontUnpack = true;
  nativeBuildInputs = [ glib ];

  installPhase = ''
    runHook preInstall
    extdir="$out/share/gnome-shell/extensions/aurora-topbar@aurorasilicon.org"
    install -Dm644 ${./aurora-topbar-extension.js} "$extdir/extension.js"
    install -Dm644 ${./aurora-topbar-geometry.js} "$extdir/geometry.js"
    install -Dm644 ${./aurora-topbar-stylesheet.css} "$extdir/stylesheet.css"
    install -Dm644 ${./aurora-topbar-metadata.json} "$extdir/metadata.json"
    install -Dm644 ${./aurora-topbar-prefs.js} "$extdir/prefs.js"

    schemadir="$out/share/glib-2.0/schemas"
    install -Dm644 ${./org.gnome.shell.extensions.aurora-topbar.gschema.xml} \
      "$schemadir/org.gnome.shell.extensions.aurora-topbar.gschema.xml"
    glib-compile-schemas "$schemadir"

    install -Dm755 ${./aurora-gnome-topbar-enable} "$out/libexec/aurora-gnome-topbar-enable"
    substituteInPlace "$out/libexec/aurora-gnome-topbar-enable" \
      --replace-fail '#!/usr/bin/python3' '#!${python3}/bin/python3'
    install -Dm755 ${./aurora-gdm-monitors-sync} "$out/libexec/aurora-gdm-monitors-sync"
    substituteInPlace "$out/libexec/aurora-gdm-monitors-sync" \
      --replace-fail '#!/usr/bin/python3' '#!${python3}/bin/python3'
    runHook postInstall
  '';

  passthru.extensionUuid = "aurora-topbar@aurorasilicon.org";

  meta = {
    description = "Split GNOME top bar around Apple silicon display cutouts";
    homepage = "https://github.com/aurora-silicon/nixos-aurora";
    license = lib.licenses.gpl2Plus;
    platforms = lib.platforms.linux;
  };
}
