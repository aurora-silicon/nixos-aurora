{ pkgs, nixpkgs, makeSystem }:
let
  inherit (nixpkgs) lib;
  key = "flatpak/remotes.d/flathub.flatpakrepo";
  etc = system: system.config.environment.etc;
  off = (makeSystem "gnome").extendModules { modules = [ { aurora.flatpak.flathub.enable = false; } ]; };
  repoFile = desktop: (etc (makeSystem desktop)).${key}.source or null;
in
assert lib.assertMsg (repoFile "gnome" != null && repoFile "kde" != null) "desktop images configure no Flathub remote";
assert lib.assertMsg (repoFile "minimal" == null) "the minimal image must not add Flathub";
assert lib.assertMsg (!((etc off) ? ${key})) "aurora.flatpak.flathub.enable = false still adds Flathub";
# The build sandbox has no network, like a first start before Wi-Fi is set up.
pkgs.runCommand "aurora-flathub-remote" { nativeBuildInputs = [ pkgs.fakeroot ]; } ''
  export HOME=$PWD/home FLATPAK_CONFIG_DIR=$PWD/etc FLATPAK_SYSTEM_DIR=$PWD/system
  mkdir -p home etc/remotes.d
  # Only root imports remotes.d. On a Mac that is aurora-flatpak-gl.service,
  # which runs flatpak at every start before the login screen.
  flatpak() { fakeroot ${pkgs.flatpak}/bin/flatpak "$@"; }
  remotes() { flatpak remotes --system --columns=name,url; }

  cp ${repoFile "gnome"} etc/remotes.d/flathub.flatpakrepo
  test "$(remotes)" = "$(printf 'flathub\thttps://dl.flathub.org/repo/')"
  grep -q '^gpg-verify=true' system/repo/config

  # A user's removal sticks.
  flatpak remote-delete --system flathub
  test -z "$(remotes)"

  # A remote the user already has keeps its address.
  export FLATPAK_SYSTEM_DIR=$PWD/existing
  cp -r etc saved && rm -r etc/remotes.d
  flatpak remote-add --system --no-gpg-verify flathub https://example.org/mine
  cp -r saved/remotes.d etc/
  remotes | grep -qx "$(printf 'flathub\thttps://example.org/mine')"
  touch $out
''
