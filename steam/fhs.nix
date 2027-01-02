# nixpkgs' steam FHS environment (pkgs/by-name/st/steam/package.nix at the
# flake's nixpkgs, MIT) for aarch64: glibc_multi needs the i686 package set,
# so the environment takes the native glibc's tools, and it carries GTK 2 and
# python3, which the native client and Aurora's launcher need. The arguments
# are nixpkgs', so programs.steam's overrides still apply.
{
  lib,
  steam-unwrapped,
  buildFHSEnv,
  writeShellScript,
  writeShellApplication,
  makeWrapper,
  coreutils,
  aurora-proton,
  proton ? aurora-proton,
  fex-emu-steam,
  fexSteam ? fex-emu-steam,
  extraPkgs ? _pkgs: [ ], # extra packages to add to targetPkgs
  extraLibraries ? _pkgs: [ ], # extra packages to add to multiPkgs
  extraProfile ? "", # string to append to profile
  extraPreBwrapCmds ? "", # extra commands to run before calling bubblewrap
  extraBwrapArgs ? [ ], # extra arguments to pass to bubblewrap (real default is at usage site)
  extraArgs ? "", # arguments to always pass to steam
  extraEnv ? { }, # Environment variables to pass to Steam
  privateTmp ? true, # if the steam bubblewrap should isolate /tmp
}:
let
  prepareProton = if proton == null then null else writeShellApplication {
    name = "aurora-prepare-proton";
    runtimeInputs = [ coreutils ];
    text = builtins.replaceStrings [ "@PROTON@" ] [ (lib.escapeShellArg (toString proton)) ]
      (builtins.readFile ./prepare-proton);
  };
  prepareDefaultProton = lib.optionalString (proton != null && !(extraEnv ? STEAM_EXTRA_COMPAT_TOOLS_PATHS)) ''
    if [ -z "''${STEAM_EXTRA_COMPAT_TOOLS_PATHS:-}" ]; then
      defaultProtonPath="$(${prepareProton}/bin/aurora-prepare-proton)" || exit 1
      export STEAM_EXTRA_COMPAT_TOOLS_PATHS="$defaultProtonPath"
    fi
  '';
  buildRuntimeEnv =
    {
      extraPkgs ? _pkgs: [ ],
      extraLibraries ? _pkgs: [ ],
      extraProfile ? "",
      extraPreBwrapCmds ? "",
      extraBwrapArgs ? [ ],
      extraEnv ? { },
      privateTmp ? true,
      ...
    }@args:
    buildFHSEnv (
      (removeAttrs args [
        "extraPkgs"
        "extraLibraries"
        "extraProfile"
        "extraPreBwrapCmds"
        "extraBwrapArgs"
        "extraArgs"
        "extraEnv"
      ])
      // {
        inherit privateTmp;

        multiArch = true;
        includeClosures = true;

        # https://gitlab.steamos.cloud/steamrt/steam-runtime-tools/-/blob/main/docs/distro-assumptions.md#command-line-tools
        targetPkgs =
          pkgs:
          with pkgs;
          [
            bash
            coreutils
            file
            lsb-release # not documented, called from Big Picture
            pciutils # not documented, complains about lspci on startup
            glibc.bin
            lsof # Steam checks the owner of its local webhelper connections.
            mangohud # Native Vulkan layer selected by Play's per-tool Stats setting.
            python3
            usbutils # not documented, complains about lsusb on startup (needed for the 'Enter VR Mode' button to appear)
            xdg-utils # calls xdg-open occasionally
            xz
            zenity

            # crashes on startup if it can't find libx11 locale files
            (pkgs.runCommand "xorg-locale" { } ''
              mkdir -p $out
              ln -s ${libx11}/share $out/share
            '')
          ]
          ++ extraPkgs pkgs;

        # https://gitlab.steamos.cloud/steamrt/steam-runtime-tools/-/blob/main/docs/distro-assumptions.md#shared-libraries
        multiPkgs =
          pkgs:
          with pkgs;
          [
            glibc
            libxcrypt
            libGL
            gtk2
            # Valve's native UI, browser and graphics-query dependencies.
            libSM
            libICE
            SDL2
            ibus
            nss
            nspr

            libdrm
            libgbm
            # GE expects WinePulse's audio clients in the host runtime.
            libpulseaudio
            alsa-lib
            udev
            libudev0-shim
            libva
            vulkan-loader

            networkmanager
            # not documented, used for network status things in Big Picture
            # FIXME: figure out how to only build libnm?
            libcap # not documented, required by srt-bwrap
          ]
          ++ extraLibraries pkgs;

        profile = ''
          # prevents log spam from SteamRT GTK trying to load host GIO modules
          unset GIO_EXTRA_MODULES

          # udev event notifications don't work reliably inside containers.
          # SDL2 already tries to automatically detect flatpak and pressure-vessel
          # and falls back to inotify-based discovery [1]. We make SDL2 do the
          # same by telling it explicitly.
          #
          # [1] <https://github.com/libsdl-org/SDL/commit/8e2746cfb6e1f1a1da5088241a1440fd2535e321>
          export SDL_JOYSTICK_DISABLE_UDEV=1

          # This is needed for IME (e.g. iBus, fcitx5) to function correctly on non-CJK locales
          # https://github.com/ValveSoftware/steam-for-linux/issues/781#issuecomment-2004757379
          export GTK_IM_MODULE='xim'

          # See https://gitlab.steamos.cloud/steamrt/steam-runtime-tools/-/blob/main/docs/distro-assumptions.md#graphics-driver
          export LIBGL_DRIVERS_PATH=/run/opengl-driver/lib/dri:/run/opengl-driver-32/lib/dri
          export __EGL_VENDOR_LIBRARY_DIRS=/run/opengl-driver/share/glvnd/egl_vendor.d:/run/opengl-driver-32/share/glvnd/egl_vendor.d
          export LIBVA_DRIVERS_PATH=/run/opengl-driver/lib/dri:/run/opengl-driver-32/lib/dri
          export VDPAU_DRIVER_PATH=/run/opengl-driver/lib/vdpau:/run/opengl-driver-32/lib/vdpau

          # Steam gets confused by the symlinks to bind mounts to symlinks /etc/localtime ends up being, so help it out.
          # See also: https://github.com/flathub/com.valvesoftware.Steam/blob/28481f09f33c12b6ac7421d13af9ed1523c54ec4/steam_wrapper/steam_wrapper.py#L160
          if [ -z ''${TZ+x} ]; then
            new_TZ="$(readlink -f /etc/localtime | grep -P -o '(?<=/zoneinfo/).*$')"
            if [ $? -eq 0 ]; then
              export TZ="$new_TZ"
            fi
          fi

          set -a
          ${lib.toShellVars extraEnv}
          set +a

          ${extraProfile}
        '';

        inherit extraPreBwrapCmds;

        # Steam expects /sbin/ldconfig to exist, and since SinceRT3
        # symlinking it results in a symlink loop in nested containers.
        # Thus, just copy it.
        extraBuildCommands = ''
          cp -f $out/usr/{bin,sbin}/ldconfig
        '';

        extraBwrapArgs = [
          # Steam will dump crash reports here, make those more accessible
          "--bind-try /tmp/dumps /tmp/dumps"
        ]
        ++ extraBwrapArgs;
      }
    );
in
buildRuntimeEnv {
  pname = "steam";
  nativeBuildInputs = [ makeWrapper ];
  inherit (steam-unwrapped) version meta;

  extraPkgs = pkgs: [ steam-unwrapped ] ++ lib.optional (fexSteam != null) fexSteam ++ extraPkgs pkgs;
  inherit
    extraLibraries
    extraProfile
    extraBwrapArgs
    extraEnv
    privateTmp
    ;

  extraPreBwrapCmds = prepareDefaultProton + extraPreBwrapCmds;

  runScript = writeShellScript "steam-wrapped" ''
    exec steam ${extraArgs} "$@"
  '';

  extraInstallCommands = ''
    ln -s ${steam-unwrapped}/share $out/share
    ln -s ${steam-unwrapped}/bin/aurora-fex-vk $out/bin/aurora-fex-vk
    ln -s ${steam-unwrapped}/bin/aurora-core-pin $out/bin/aurora-core-pin
    makeWrapper ${steam-unwrapped}/bin/aurora-play $out/bin/aurora-play \
      --set AURORA_STEAM_LAUNCHER "$out/bin/steam" \
      ${lib.optionalString (extraEnv ? STEAM_EXTRA_COMPAT_TOOLS_PATHS)
        "--set STEAM_EXTRA_COMPAT_TOOLS_PATHS ${lib.escapeShellArg extraEnv.STEAM_EXTRA_COMPAT_TOOLS_PATHS}"} \
      --run ${lib.escapeShellArg ''
        case "''${1-}" in
          --help*) ;;
          *) ${prepareDefaultProton} ;;
        esac
      ''}
  '';

  passthru =
    let
      makeSteamRun =
        package:
        buildRuntimeEnv {
          inherit (steam-unwrapped) version;
          pname = "steam-run";

          extraPkgs = pkgs: package ++ extraPkgs pkgs;

          inherit
            extraLibraries
            extraProfile
            extraPreBwrapCmds
            extraBwrapArgs
            extraEnv
            privateTmp
            ;

          runScript = writeShellScript "steam-run" ''
            if [ $# -eq 0 ]; then
              echo "Usage: steam-run command-to-run args..." >&2
              exit 1
            fi

            exec "$@"
          '';

          meta = {
            description = "Run commands in the same FHS environment that is used for Steam";
            mainProgram = "steam-run";
            name = "steam-run";
            license = lib.licenses.mit;
          };
        };
    in
    {
      inherit buildRuntimeEnv proton prepareProton fexSteam;

      run = makeSteamRun [ steam-unwrapped ];
      run-free = makeSteamRun [ ];
    };
}
