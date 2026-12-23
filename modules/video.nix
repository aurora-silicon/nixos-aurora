{ pkgs, ... }:
let
  # Only the patched plugin, not the whole of aurora-gst-plugins-good: every
  # other GStreamer plugin keeps coming from the application's own closure.
  gstVideo4linux2 = pkgs.runCommandLocal "aurora-gst-video4linux2" { } ''
    plugin=${pkgs.aurora-gst-plugins-good}/lib/gstreamer-1.0/libgstvideo4linux2.so
    test -f "$plugin"
    mkdir -p "$out/lib/gstreamer-1.0"
    ln -s "$plugin" "$out/lib/gstreamer-1.0/"
  '';
in
{
  # GStreamer scans GST_PLUGIN_PATH_1_0 before GST_PLUGIN_SYSTEM_PATH_1_0, where
  # nixpkgs' wrappers put an application's own plugins, and keeps the first
  # plugin it finds under a file name. The patched plugin therefore replaces
  # nixpkgs' copy of the same plugin, and nothing else.
  environment.sessionVariables.GST_PLUGIN_PATH_1_0 = [ "${gstVideo4linux2}/lib/gstreamer-1.0" ];
}
