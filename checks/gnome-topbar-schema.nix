{ pkgs }:
let
  extension = "${pkgs.aurora-gnome-topbar}/share/gnome-shell/extensions/${pkgs.aurora-gnome-topbar.extensionUuid}";
in
# The extension calls getSettings() in enable(); GNOME Shell finds its schema
# only in the extension's schemas/ directory on NixOS. Without it the
# extension stays in the ERROR state and the clock is not split.
pkgs.runCommand "aurora-gnome-topbar-schema" { nativeBuildInputs = [ pkgs.glib ]; } ''
  test -f ${extension}/schemas/gschemas.compiled
  gsettings --schemadir ${extension}/schemas list-keys org.gnome.shell.extensions.aurora-topbar > keys
  test -s keys
  grep -q '"settings-schema": "org.gnome.shell.extensions.aurora-topbar"' ${extension}/metadata.json
  touch $out
''
