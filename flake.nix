{
  description = "Aurora NixOS for Apple Silicon";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    apple-silicon.url = "github:nix-community/nixos-apple-silicon/12cd234285d3037cedfab979aa70b75284a59afc";
    apple-silicon.inputs.nixpkgs.follows = "nixpkgs";
    nuschtos-search = {
      url = "github:NuschtOS/search/cbdbeef58566d5107808b467832c2203387c2dec";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };
  outputs = { self, nixpkgs, apple-silicon, ... }:
    let
      system = "aarch64-linux";
      overlays = [ apple-silicon.overlays.default self.overlays.default ];
      pkgs = import nixpkgs {
        inherit system overlays;
        # Steam's ARM64 runtime includes GTK 2; retain its deprecation warning.
        # Remove this exception when Steam no longer needs GTK 2.
        # https://github.com/NixOS/nixpkgs/issues/410814
        config.problems.handlers."gtk+".broken = "warn";
      };
      # Match the default ALSA overlay in modules/audio.nix. The speaker
      # packages embed amixer or put alsa-utils on their wrapper PATH.
      speakerPkgs = pkgs.extend (final: _: { alsa-utils = final.aurora-alsa-utils; });
      makeSystem = desktop: nixpkgs.lib.nixosSystem {
        inherit system;
        modules = [ apple-silicon.nixosModules.default self.nixosModules.default self.nixosModules.installed
          { nixpkgs.overlays = overlays; aurora.desktop = desktop; aurora.imageLayout.perInstallDevices = nixpkgs.lib.mkDefault true; nix.registry.nixpkgs.flake = nixpkgs.lib.mkDefault nixpkgs; }
          ./modules/image.nix ];
      };
      makeEdgeSystem = desktop: (makeSystem desktop).extendModules {
        modules = [ { aurora.edge.enable = true; } ];
      };
      # Several packages as one output, so one CI job builds what they share.
      # Every output of each, so a change to one can reuse the others' headers.
      packageFarm = farm: packages:
        (pkgs.linkFarm farm (nixpkgs.lib.concatMapAttrs
          (name: package: nixpkgs.lib.listToAttrs (map
            (output: { name = "${name}-${output}"; value = package.${output}; })
            package.outputs))
          packages)).overrideAttrs (old: {
          passthru = (old.passthru or { }) // { inherit packages; };
        });
    in {
      overlays.default = import ./overlay.nix;
      nixosModules.image = ./modules/image.nix;
      nixosModules.default = ./modules/aurora.nix;
      # Decoupled Apple Silicon hardware-only module for hosts that bring their
      # own nixpkgs: pulls Aurora's binary-cached kernel, Mesa, firmware,
      # speakerguardd-v2, and platform tools directly without a global overlay.
      nixosModules.hardware = import ./modules/hardware.nix {
        auroraPkgs = pkgs;
        auroraSpeakerPkgs = speakerPkgs;
      };
      # An installed system: the native installer provisioned Stage 1, which
      # rebuilds never touch; every bootloader install refreshes the ESP
      # Stage 2 as update-m1n1 does on ALARM and Fedora (modules/installed.nix).
      nixosModules.installed = ./modules/installed.nix;
      nixosConfigurations = {
        aurora-kde = makeSystem "kde";
        aurora-gnome = makeSystem "gnome";
        aurora-minimal = makeSystem "minimal";
        aurora-kde-edge = makeEdgeSystem "kde";
        aurora-gnome-edge = makeEdgeSystem "gnome";
        aurora-minimal-edge = makeEdgeSystem "minimal";
      };
      packages.${system} = {
        inherit (pkgs)
          plymouth docker libinput libfprint fprintd omarchy-ane-tools mil-hwx-compiler upower
          fex steam mesa mutter aurora-bless aurora-stub-tools power-profiles-daemon
          plymouth-theme-aurora omdrop-awdl iio-sensor-proxy
          gnome-settings-daemon gnome-shell gnome-initial-setup
          fwupd udisks xdg-desktop-portal-gtk lsp-plugins nqptp hyprland;
        gnome-topbar = pkgs.aurora-gnome-topbar;
        logos = pkgs.aurora-logos;
        firstboot = pkgs.aurora-firstboot;
        power-budget = pkgs.aurora-power-budget;
        secboot = pkgs.aurora-secboot;
        attestation-client = pkgs.aurora-attestation-client;
        attestation-verifier = pkgs.aurora-attestation-verifier;
        cec = pkgs.aurora-cec;
        control = pkgs.aurora-control;
        sep = pkgs.aurora-sep;
        avd-fw = pkgs.aurora-avd-firmware;
        inherit (speakerPkgs) speakerguardd-v2;
        speaker-upgrade = speakerPkgs.aurora-speaker-upgrade;
        speaker-stack = speakerPkgs.aurora-speaker-stack;
        wifi-firmware = pkgs.aurora-wifi-firmware;
        libva-v4l2-request-avd = pkgs.libvaV4l2RequestAvd;
        bindgen = pkgs.aurora-bindgen;
        aura = pkgs.m1n1;
        uboot = pkgs.uboot-asahi;
        kernel = pkgs.linux-asahi.kernel;
        kernel-edge = pkgs.auroraEdgePackages.linux-asahi.kernel;
        userpages = pkgs.aurora-userpages;
        userpages-edge = pkgs.auroraEdgePackages.aurora-userpages;
        proton = pkgs.aurora-proton;
        rusticl = pkgs.aurora-rusticl;
        lavapipe = pkgs.aurora-lavapipe;
        mesa-edge = pkgs.auroraEdgePackages.mesa;
        rusticl-edge = pkgs.auroraEdgePackages.aurora-rusticl;
        lavapipe-edge = pkgs.auroraEdgePackages.aurora-lavapipe;
        graphics = pkgs.buildEnv {
          name = "aurora-graphics-interfaces";
          paths = [ pkgs.mesa pkgs.mesa.dev pkgs.aurora-rusticl pkgs.aurora-lavapipe ];
          pathsToLink = [ "/lib" "/include" "/etc" "/share" ];
          postBuild = ''
            cmp ${pkgs.mesa}/.aurora-mesa-commit ${pkgs.aurora-rusticl}/.aurora-mesa-commit
            cmp ${pkgs.mesa}/.aurora-mesa-commit ${pkgs.aurora-lavapipe}/.aurora-mesa-commit
            cp ${pkgs.mesa}/.aurora-mesa-commit $out/.aurora-mesa-commit
          '';
        };
        alsa-utils = pkgs.aurora-alsa-utils;
        pipewire = pkgs.aurora-pipewire;
        gst-plugins-good = pkgs.aurora-gst-plugins-good;
        audio = pkgs.asahi-audio;
        ucm = pkgs.alsa-ucm-conf-asahi;
        fex-mesa = pkgs.aurora-fex-mesa;
        fex-mesa-edge = pkgs.auroraEdgePackages.aurora-fex-mesa;
        flatpak-gl = pkgs.aurora-flatpak-gl;
        flatpak-gl-edge = pkgs.auroraEdgePackages.aurora-flatpak-gl;
        # The desktop profiles patch their own shell (trackpad-kde,
        # trackpad-gnome). Export what they install, not the plain overlay's
        # build, or images and installed systems compile these from source.
        # checks/desktop-cache.nix compares the two.
        networkmanager = self.nixosConfigurations.aurora-kde.config.networking.networkmanager.package;
        inherit (self.nixosConfigurations.aurora-gnome.pkgs) gnome-control-center;
        # One output, so one job builds kwin and plasma-workspace once for all
        # the packages that need them. The cache still serves each on its own.
        kde-desktop =
          let
            packages = nixpkgs.lib.genAttrs [
              "bluedevil" "discover" "kdeplasma-addons" "kinfocenter" "ksystemstats" "kwin"
              "plasma-browser-integration" "plasma-desktop" "plasma-login-manager" "plasma-pa"
              "plasma-setup" "plasma-workspace" "powerdevil" "print-manager" "xdg-desktop-portal-kde"
            ] (name: self.nixosConfigurations.aurora-kde.pkgs.kdePackages.${name});
          in
          packageFarm "aurora-kde-desktop" packages;
        # nixpkgs' GNOME programs, which build differently here because they use
        # Aurora's udisks, libinput, UPower and so on. cache.nixos.org has no
        # copy of them.
        gnome-desktop =
          let
            inherit (self.nixosConfigurations.aurora-gnome) config;
            packages = nixpkgs.lib.genAttrs [
              "evolution-data-server" "folks" "gdm" "gnome-bluetooth" "gnome-browser-connector"
              "gnome-calendar" "gnome-contacts" "gnome-disk-utility" "gnome-music"
              "gnome-online-accounts" "gnome-session" "grilo-plugins" "libmsgraph"
              "localsearch" "nautilus" "papers" "sushi"
            ] (name: self.nixosConfigurations.aurora-gnome.pkgs.${name}) // {
              gvfs = config.services.gvfs.package;
            };
          in
          packageFarm "aurora-gnome-desktop" packages;
        # Small packages that every installed system uses. cpupower alone would
        # make a Mac download and unpack the whole kernel source.
        system-tools =
          let inherit (self.nixosConfigurations.aurora-kde) config;
          in packageFarm "aurora-system-tools" {
            inherit (config.boot.kernelPackages) cpupower;
            inherit (self.nixosConfigurations.aurora-kde.pkgs)
              aurora-m5-platform-config aurora-touchid-rearm tiny-dfr;
            upower = config.services.upower.package;
            xwayland = config.programs.xwayland.package;
          };
        bankstown = pkgs.bankstown-lv2;
        neo-platform = pkgs.aurora-neo-platform-config;
        camera-denoise = pkgs.aurora-camera-denoise;
        camera-denoise-framing = pkgs.aurora-camera-denoise-framing;
        kbd-light = pkgs.aurora-kbd-light;
        panel-nits = pkgs.aurora-panel-nits;
        nvram = pkgs.aurora-nvram;
        btsync = pkgs.aurora-btsync;
        wifisync = pkgs.aurora-wifisync;
        diag = pkgs.aurora-diag;
        fido = pkgs.aurora-fido;
        sep-sk = pkgs.aurora-sep-sk;
        xart = pkgs.aurora-xart;
        sep-luks = pkgs.aurora-sep-luks;
        sep-host-state = pkgs.aurora-sep-host-state;
        firefox = pkgs.firefox-unwrapped;
        chromium = pkgs.chromium-browser-aurora;
      };
      # The payload runs in an ARM machine's x86 guest, and is built on x86.
      packages.x86_64-linux = {
        fex-mesa = pkgs.aurora-fex-mesa;
        fex-mesa-edge = pkgs.auroraEdgePackages.aurora-fex-mesa;
      };
      checks.${system} = import ./checks {
        inherit self nixpkgs pkgs system overlays makeSystem;
      };
    };
}
