final: prev:
let
  # True once the pinned aura has no monitor (aura#77); its build checks this
  # against the source. Such an aura moves the kernel into the CTXR window, so it
  # needs kernelCtxrExecmem.
  auraMonitorFree = true;
  # True with a kernel pin whose configuration resolves CONFIG_ARM64_CTXR_EXECMEM=y
  # (aurora-silicon/linux#985), which keeps every kernel code page inside that
  # window. The kernel build checks this against its configuration.
  kernelCtxrExecmem = true;
  # The DT ABI generation of the kernel's device trees, the integer fedora-aurora
  # ships as packages/kernel-aurora/dtb-abi. Raise it only for a device tree
  # change older kernels cannot boot with: Stage 2 updates then wait until no
  # configuration GRUB lists has an older generation (docs/updates.md).
  kernelDtbAbi = configDir: let value = final.lib.fileContents (configDir + "/dtb-abi"); in
    assert final.lib.assertMsg (builtins.match "0|[1-9][0-9]*" value != null)
      "kernel/dtb-abi must hold one non-negative integer";
    final.lib.toInt value;
  stableFile = path: final.writeText (builtins.baseNameOf path) (builtins.readFile path);
  # nixpkgs constructs the CLI and engine with the same builder argument.
  # Patch only the engine, so the resulting Docker symlinks and wrappers all
  # refer to the fixed moby derivation, including its exposed .moby output.
  dockerPolicyBuilder = args: prev.buildGoModule (args // final.lib.optionalAttrs
    ((args.pname or "") == "moby") {
      patches = (args.patches or [ ]) ++ [ (stableFile ./patches/docker-query-forwarding-policy.patch) ];
      doCheck = true;
      checkPhase = ''
        runHook preCheck
        go test -mod=vendor -p=8 ./daemon/libnetwork/iptables -run '^TestSetupDockerForwardingPolicy$' -count=1 -v
        runHook postCheck
      '';
    });
  kernelLLVM = final.llvmPackages_22;
  # GNOME Initial Setup creates the owner account on GNOME images (its
  # new-user mode). nixpkgs' vendor file skips the account and password pages,
  # which only that mode shows; keep its other choices.
  gnomeInitialSetupVendor = final.writeText "aurora-gnome-initial-setup-vendor.conf" ''
    [pages]
    skip=software;timezone;
  '';
  pins = builtins.fromJSON (builtins.readFile ./sources.json);
  source = name: final.fetchurl {
    # Reuse the same fixed-output archive when Edge and Testing share a revision.
    name = "${final.lib.removeSuffix "-edge" name}-${pins.${name}.commit}.tar.gz";
    url = pins.${name}.source_url;
    hash = pins.${name}.nix_hash;
  };
  rustPackage = name: lock: extra: final.rustPlatform.buildRustPackage ({
    pname = name;
    version = pins.${name}.version;
    src = source name;
    cargoLock.lockFile = lock;
    doCheck = true;
  } // extra);
  guestPkgs = system: import final.path { inherit system; };
  x86 = guestPkgs "x86_64-linux";
  x86_32 = guestPkgs "i686-linux";
  kernelPackages = sourceName: configDir: final.lib.makeOverridable ({ _kernelPatches ? [ ] }:
    final.lib.recurseIntoAttrs (final.linuxPackagesFor (import ./pkgs/kernel.nix {
      # Preserve buildLinux's .override API (features, extraMakeFlags, ...).
      inherit (final) lib callPackage path writeText writeShellScriptBin ccache openssl binutils aurora-bindgen;
      apfsEngine = final.aurora-apfs-engine;
      inherit configDir kernelCtxrExecmem;
      src = source sourceName // { rev = pins.${sourceName}.commit; };
      pin = pins.${sourceName};
      llvmPackages = kernelLLVM;
      kernelDtbAbi = kernelDtbAbi configDir;
      kernelPatches = _kernelPatches;
    }))) { };
  userpages = name: final.callPackage ./pkgs/userpages.nix {
    src = source name;
    pin = pins.${name};
  };
  graphicsPackages = name: rusticl: let
    pin = pins.${name};
    src = source name;
    args = { inherit src; inherit (pin) version commit; };
    hostArgs = args // { inherit (prev) mesa; };
    mesaCompilerTools = x86.callPackage ./pkgs/mesa-compiler-tools.nix args;
    guestMesa = packages: packages.callPackage ./mesa.nix (args // {
      guest = true;
      compilerTools = mesaCompilerTools;
    });
  in {
    mesa = (final.callPackage ./mesa.nix (hostArgs // {
      nvkCrates = final.lib.mapAttrsToList (_: c: {
        name = c.archive_file;
        src = final.fetchurl { name = c.archive_file; url = c.source_url; hash = c.nix_hash; };
      }) (pin.extra_sources or { });
    })).overrideAttrs (old: {
      # Preserve the conventional interface without retaining LLVM in GL's closure.
      passthru = old.passthru // { opencl = rusticl; };
    });
    aurora-lavapipe = final.callPackage ./lavapipe.nix hostArgs;
    aurora-rusticl = final.callPackage ./rusticl.nix hostArgs;
    aurora-fex-mesa = x86.callPackage ./pkgs/fex-mesa.nix {
      inherit pin;
      mesa64 = guestMesa x86;
      mesa32 = guestMesa x86_32;
    };
    aurora-flatpak-gl = final.callPackage ./flatpak-gl/package.nix {
      mesaSrc = src;
      mesaPin = pin;
    };
  };
  edgeGraphics = graphicsPackages "mesa-aurora-edge" final.auroraEdgePackages.aurora-rusticl;
in {
  libvaV4l2RequestAvd = final.callPackage ./libva-v4l2-request-avd.nix {
    src = source "libva-v4l2-request-avd";
    version = pins.libva-v4l2-request-avd.version;
  };
  plymouth = prev.plymouth.overrideAttrs (old: {
    version = "${old.version}-aurora3";
    # Keep the upstream archive tag when only changing the carry release.
    src = prev.plymouth.src;
    passthru = (old.passthru or { }) // { scriptKeyboardLifetime = 1; };
    nativeCheckInputs = (old.nativeCheckInputs or [ ]) ++ [ final.xvfb final.fontconfig final.dejavu_fonts ];
    patches = (old.patches or [ ]) ++ [
      # Fedora's two upstream fixes, in Fedora's order: the frame-buffer plugin
      # no longer opens the fbdev of a DRM device plymouth already drives, and
      # the default XKB keymap no longer overrides KEYMAP.
      (stableFile ./plymouth/0001-ply-device-manager-Fix-race-in-fb_device_has_drm_dev.patch)
      (stableFile ./plymouth/0001-ply-device-manager-fix-default-XKB-keymap-fallback-o.patch)
      (stableFile ./plymouth/0001-ply-terminal-Keep-terminal-input-nonblocking.patch)
      (stableFile ./plymouth/0001-systemd-units-Start-plymouthd-without-waiting-for-coldplug.patch)
      (stableFile ./plymouth/0001-Fix-splash-keyboard-lifetime.patch)
      # Clear the previous DRM master's HDR state before the SDR splash scans out.
      (stableFile ./plymouth/0002-drm-Reset-inherited-HDR-connector-state-before-SDR.patch)
      # Dirty only the copied areas: a full-buffer flush makes simpledrm copy the
      # whole boot framebuffer for every animation frame.
      (stableFile ./plymouth/0003-drm-Flush-only-the-damaged-areas.patch)
    ];
    doCheck = true;
    postCheck = (old.postCheck or "") + ''
      export FONTCONFIG_FILE=${final.makeFontsConf { fontDirectories = [ final.dejavu_fonts ]; }}
      bash ${stableFile ./plymouth/check-keyboard-lifetime.sh} "$PWD/.." "$PWD" ${./plymouth}
      # Meson runs checks from the build directory; headers live in the source.
      $CC -D_GNU_SOURCE -Wall -Wextra -Werror \
        -I. -I.. -I../src/libply -I../src/libply-splash-core \
        ${stableFile ./plymouth/test-terminal-input.c} -o test-terminal-input \
        -Lsrc/libply-splash-core -Lsrc/libply \
        -Wl,-rpath,"$PWD/src/libply-splash-core" \
        -Wl,-rpath,"$PWD/src/libply" \
        -lply-splash-core -lply
      timeout 15s ./test-terminal-input
      echo 'Plymouth terminal-input PTY regression passed'
      # The DRM regression includes the production renderer and mocks libdrm.
      $CC -D_GNU_SOURCE -Wall \
        -I. -I.. -I../src/libply -I../src/libply-splash-core \
        $($PKG_CONFIG --cflags libdrm libevdev) \
        ${stableFile ./plymouth/test-drm-sdr.c} -o test-drm-sdr \
        -Lsrc/libply-splash-core -Lsrc/libply \
        -Wl,-rpath,"$PWD/src/libply-splash-core" \
        -Wl,-rpath,"$PWD/src/libply" \
        -lply-splash-core -lply $($PKG_CONFIG --libs libdrm libevdev) -lm
      timeout 15s ./test-drm-sdr
      $CC -D_GNU_SOURCE -Wall \
        -I. -I.. -I../src/libply -I../src/libply-splash-core \
        $($PKG_CONFIG --cflags libdrm libevdev) \
        ${stableFile ./plymouth/test-drm-damage.c} -o test-drm-damage \
        -Lsrc/libply-splash-core -Lsrc/libply \
        -Wl,-rpath,"$PWD/src/libply-splash-core" \
        -Wl,-rpath,"$PWD/src/libply" \
        -lply-splash-core -lply $($PKG_CONFIG --libs libdrm libevdev) -lm
      timeout 15s ./test-drm-damage
    '';
  });
  docker_29 = prev.docker_29.override { buildGoModule = dockerPolicyBuilder; };
  docker = final.docker_29;
  aurora-logos = final.callPackage ./logos/package.nix { };
  plymouth-theme-aurora = final.callPackage ./plymouth-theme-aurora/package.nix { };
  kdePackages = prev.kdePackages.overrideScope (_: kdePrev: {
    # Ambient white point in Night Light (AmbientWhitePoint in kwinrc, on by
    # default where a light sensor with a colour channel is present), fed by
    # iio-sensor-proxy's ColorTemperature. The same
    # patch is in fedora-aurora's and alarm-aurora's kwin packages.
    kwin = kdePrev.kwin.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ map stableFile [
        ./patches/kwin-nightlight-ambient-white-point.patch
        # Learn how early the display controller needs a frame, so that frames
        # do not slip by a whole refresh (alarm-aurora#825)
        ./patches/kwin-drm-adaptive-async-commit-safety-margin.patch
        # Brightness steps on built-in panels that look even
        ./patches/kwin-perceived-brightness.patch
        # A saved HDR setting on a display that doesn't offer HDR: keep brightness
        # control
        ./patches/kwin-hdr-not-offered.patch
      ];
    });
    kinfocenter = kdePrev.kinfocenter.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ map stableFile [
        ./patches/kinfocenter-unknown-memory.patch
      ];
    });
    ksystemstats = kdePrev.ksystemstats.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ map stableFile [
        ./patches/ksystemstats-apple-silicon.patch
      ];
    });
    plasma-login-manager = kdePrev.plasma-login-manager.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        (stableFile ./patches/plasma-login-manager/0001-greeter-keep-user-selection.patch)
        (stableFile ./patches/plasma-login-manager/0002-greeter-no-letter-shortcuts.patch)
        (stableFile ./patches/plasma-login-manager/0003-greeter-ask-before-shutdown.patch)
      ];
      postPatch = (old.postPatch or "") + ''
        QML_IMPORT_PATH=${final.buildPackages.qt6.qtdeclarative}/${final.buildPackages.qt6.qtbase.qtQmlPrefix} \
          sh ${stableFile ./patches/plasma-login-manager/run-selection.sh} \
          ${stableFile ./patches/plasma-login-manager/SessionManagementScreen.qml} \
          ${stableFile ./patches/plasma-login-manager/tst_selection.qml} \
          ${final.buildPackages.qt6.qtdeclarative}/bin/qmltestrunner
      '';
    });
    # NixOS paths: the completion flag in /etc (not the package's etc), and the
    # system profile for the account helper's useradd, usermod and chpasswd.
    plasma-setup = kdePrev.plasma-setup.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ map stableFile [
        ./patches/plasma-setup-nixos-paths.patch
        # NixOS shows each page package under two data directories; list each page once.
        ./patches/plasma-setup-unique-pages.patch
      ];
    });
  });
  # The ambient light's colour temperature as SensorProxy's ColorTemperature,
  # from the IIO in_colortemp_input channel. The same patch is in
  # fedora-aurora's and alarm-aurora's iio-sensor-proxy packages.
  iio-sensor-proxy = prev.iio-sensor-proxy.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/iio-sensor-proxy-ambient-colour-temperature.patch)
    ];
    # Run the integration tests, which include one for the colour channel.
    postPatch = (old.postPatch or "") + ''
      patchShebangs tests
    '';
    mesonFlags = (old.mesonFlags or [ ]) ++ [ (final.lib.mesonBool "tests" true) ];
    nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [
      final.gobject-introspection
      final.umockdev
      (final.python3.withPackages (p: [ p.dbus-python p.python-dbusmock p.pygobject3 p.psutil ]))
    ];
    checkInputs = (old.checkInputs or [ ]) ++ [ final.umockdev ];
    nativeCheckInputs = (old.nativeCheckInputs or [ ]) ++ [ final.dbus ];
    doCheck = true;
    # The Qualcomm SSC tests need SSC services that the sandbox lacks; they
    # fail the same way on the unpatched 3.9.
    checkPhase = ''
      runHook preCheck
      meson test --no-rebuild --print-errorlogs $(meson test --no-rebuild --list 2>/dev/null | grep -v ssc)
      runHook postCheck
    '';
  });
  fwupd = prev.fwupd.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [ (stableFile ./patches/fwupd-arm-hsi.patch) ];
    mesonFlags = builtins.filter (flag: !(prev.lib.hasPrefix "-Dhsi=" flag)) (old.mesonFlags or [ ])
      ++ [ "-Dhsi=enabled" ];
  });
  # Settings switch for the ambient white point on the Night Light page, shown
  # where a light sensor reports colour. The same patch is in fedora-aurora's
  # and alarm-aurora's gnome-control-center packages.
  gnome-control-center = prev.gnome-control-center.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/device-security.patch)
      (stableFile ./patches/gnome-control-center-ambient-white-point-switch.patch)
    ];
  });
  # Ambient white point in the colour plugin
  # (org.gnome.settings-daemon.plugins.color ambient-white-point-enabled, on by
  # default where a light sensor with a colour channel is present). The same
  # patch is in fedora-aurora's and alarm-aurora's gnome-settings-daemon
  # packages.
  gnome-settings-daemon = prev.gnome-settings-daemon.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/gnome-settings-daemon-ambient-white-point.patch)
      (stableFile ./patches/gnome-settings-daemon-ambient-brightness-neutral.patch)
      (stableFile ./patches/gnome-settings-daemon-ambient-brightness-log-curve.patch)
    ];
    nativeCheckInputs = (old.nativeCheckInputs or [ ]) ++ [ final.dbus ];
    doCheck = true;
    checkPhase = ''
      runHook preCheck
      glib-compile-schemas data
      export XDG_DATA_DIRS="${final.gsettings-desktop-schemas}/share/gsettings-schemas/${final.gsettings-desktop-schemas.name}''${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
      meson test --no-rebuild --print-errorlogs gcm-self-test ambient-policy ambient-service
      runHook postCheck
    '';
  });
  aurora-gnome-topbar = final.callPackage ./pkgs/aurora-gnome-topbar { };
  # Leave top bar camera and microphone icons to the kernel's panel indicator
  # while every active capture of that kind reads "kernel" in
  # capture_privacy_indicator and the top bar sits on the lit, open, un-mirrored
  # built-in panel as the primary display. The same patch is in fedora-aurora's
  # and alarm-aurora's gnome-shell packages.
  # The screencast service gets pipewiresrc from Shell's recording inputs.
  # Use the patched plugin here without replacing libpipewire globally.
  gnome-shell = (prev.gnome-shell.override {
    pipewire = final.aurora-pipewire;
  }).overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/gnome-shell-leave-capture-icons-to-kernel.patch)
      (stableFile ./patches/gnome-shell-userVerifier-superseded-begin.patch)
      (stableFile ./patches/gnome-shell-userVerifier-mechanisms-changed.patch)
    ];
  });
  gnome-initial-setup = prev.gnome-initial-setup.overrideAttrs (old: {
    mesonFlags = map (flag: if final.lib.hasPrefix "-Dvendor-conf-file=" flag
      then "-Dvendor-conf-file=${gnomeInitialSetupVendor}" else flag) old.mesonFlags;
  });
  aurora-sep = final.callPackage ./sep/package.nix { };
  # Use the same libinput release and ordered patches as alarm-aurora.
  libinput = prev.libinput.overrideAttrs (old: let
    version = "1.32.0";
    revision = "be012da2ee6d1a734b73100db87d07a0ed69a33e";
    series = final.fetchurl {
      name = "alarm-aurora-${revision}.tar.gz";
      url = "https://codeload.github.com/aurora-silicon/alarm-aurora/tar.gz/${revision}";
      hash = "sha256-cJHyDXGiZHqgZXq4HPVwsPXjqYNuFcoDXVhnBLCSVOk=";
    };
  in {
    inherit version;
    src = final.fetchurl {
      url = "https://gitlab.freedesktop.org/libinput/libinput/-/archive/${version}/libinput-${version}.tar.gz";
      hash = "sha256-fdbBypZMhutoEMzWY5zaY05ovcpDvzr+w56U6UL6yNQ=";
    };
    postPatch = (old.postPatch or "") + ''
      tar -xzf ${series} -C "$TMPDIR" alarm-aurora-${revision}/packages/libinput
      series="$TMPDIR/alarm-aurora-${revision}/packages/libinput"
      for p in "$series"/[0-9]*.patch; do
        patch -p1 --fuzz=0 < "$p"
      done
    '';
    postBuild = (old.postBuild or "") + final.lib.optionalString
      (final.stdenv.buildPlatform.canExecute final.stdenv.hostPlatform) ''
        $CC -std=c11 -Wall -Wextra -Werror -I../src \
          "$TMPDIR/alarm-aurora-${revision}/packages/libinput/test-apple-landing.c" \
          -lm -o test-apple-landing
        ./test-apple-landing
      '';
  });

  libfprint = prev.libfprint.overrideAttrs (old: {
    src = source "libfprint";
    version = pins.libfprint.version;
    nativeBuildInputs = (old.nativeBuildInputs or [ ]) ++ [ final.umockdev final.python3 ];
    nativeInstallCheckInputs = [ final.umockdev (final.python3.withPackages (p: [ p.pygobject3 p.pycairo ])) ];
    patches = (old.patches or [ ]) ++ map stableFile [
      ./sep/libfprint-1.94.100-apple-sep.patch
      ./sep/0002-aurora-report-unusable-captures-as-retries.patch
      ./sep/0003-hide-lid-covered-readers-while-the-lid-is-closed.patch
      ./sep/0004-aurora-refuse-unbound-enrollment.patch
      ./sep/0005-aurora-support-v4-and-v5.patch
      ./sep/0006-aurora-report-finger-lift-and-lockout.patch
      ./sep/0007-aurora-name-retry-causes-and-keep-waiting.patch
      ./sep/0008-aurora-report-the-touch-id-lockout-as-locked-out.patch
      ./sep/0009-aurora-say-why-touch-id-needs-the-password.patch
      ./sep/0010-let-a-front-end-ask-whether-the-reader-needs-the-password.patch
      # From alarm-aurora (aurora-silicon/alarm-aurora#254).
      ./sep/0011-run-a-close-requested-during-suspend-after-resume.patch
      # Full storage as FP_DEVICE_ERROR_DATA_FULL. Only safe with fprintd's
      # apple-sep no-collection guard (0005 below); modules/sep.nix asserts it.
      ./sep/0012-aurora-report-fingerprint-storage-full.patch
    ];
    postPatch = (old.postPatch or "") + ''
      install -Dm644 ${stableFile ./sep/apple-sep.h} aurora-uapi/linux/apple-sep.h
      ${final.python3.interpreter} ${stableFile ./sep/test_interface.py} libfprint/drivers/aurora/aurora.c aurora-uapi/linux/apple-sep.h
      ${final.python3.interpreter} ${stableFile ./sep/test_lockout_reason.py} libfprint/drivers/aurora/aurora.c
    '';
    preConfigure = (old.preConfigure or "") + ''
      export CFLAGS="''${CFLAGS:-} -I$PWD/aurora-uapi"
    '';
  });
  fprintd = prev.fprintd.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ map stableFile [
      ./sep/0001-preserve-print-on-device-delete-failure.patch
      # Needs FP_DEVICE_ERROR_LOCKED_OUT from libfprint 0008 above.
      ./sep/0002-report-lockout-and-fall-back-to-the-password.patch
      # Needs FP_DEVICE_ERROR_PASSWORD_REQUIRED{,_AFTER_BOOT} from libfprint 0009.
      ./sep/0003-say-why-the-reader-needs-the-password.patch
      # Looks up fp_device_get_password_required() from libfprint 0010 at run time.
      ./sep/0004-dont-ask-for-a-finger-the-reader-will-not-take.patch
      # DATA_FULL from apple-sep reports enroll-data-full instead of deleting
      # a SEP print fprintd does not know (it may belong to another OS).
      ./sep/0005-aurora-report-data-full-without-garbage-collection.patch
    ];
    postPatch = (old.postPatch or "") + ''
      ${final.python3.interpreter} ${stableFile ./sep/test_account_gate.py} src/device.c
      ${final.python3.interpreter} ${stableFile ./sep/test_enroll_capacity.py} src/device.c --enroll-utils utils/enroll.c
    '';
    passthru = (old.passthru or { }) // { auroraNoEnrollGc = 1; };
  });
  # Re-arms Touch ID with the password after a lockout: the PAM module that
  # modules/sep.nix puts after pam_unix, and the root service it asks.
  aurora-touchid-rearm = final.stdenv.mkDerivation {
    pname = "aurora-touchid-rearm";
    version = pins.aurora-touchid-rearm.version;
    src = source "aurora-touchid-rearm";
    buildInputs = [ final.pam ];
    nativeCheckInputs = [ final.python3 ];
    makeFlags = [
      "-C" "touchid-rearm" "WARN=-Wall"
      "LIBEXECDIR=${placeholder "out"}/libexec" "PAMDIR=${placeholder "out"}/lib/security"
      "PAMCONFDIR=${placeholder "out"}/lib/pam.d" "UNITDIR=${placeholder "out"}/lib/systemd/system"
      "DOCDIR=${placeholder "out"}/share/doc/aurora-touchid-rearm"
      "SYSCONFDIR=${placeholder "out"}/etc"
    ];
    doCheck = true;
    checkTarget = "check";
    AURORA_TEST_PAM_DIR = "${final.pam}/lib/security";
    passthru.commit = pins.aurora-touchid-rearm.commit;
    meta = {
      description = "Re-arm Touch ID with the password after a lockout";
      homepage = "https://github.com/aurora-silicon/aurora-sep-userspace";
      license = final.lib.licenses.gpl2Only;
      platforms = final.lib.platforms.linux;
    };
  };
  # Recovers /var/lib/aurora-sep-host-state.bin after a power cut left a
  # prefix of it: the helper, its unit and its preset ship in the shared SEP
  # userspace (host-state/, aurora-silicon/aurora-sep-userspace#36) so Fedora
  # and Arch run the same recovery. modules/sep.nix only orders the unit
  # before the loader.
  aurora-sep-host-state = final.stdenvNoCC.mkDerivation {
    pname = "aurora-sep-host-state";
    version = pins.aurora-sep-host-state.version;
    src = source "aurora-sep-host-state";
    sourceRoot = "${pins.aurora-sep-host-state.archive_root}/host-state";
    nativeCheckInputs = [ final.python3 ];
    makeFlags = [
      "LIBEXECDIR=${placeholder "out"}/libexec"
      "UNITDIR=${placeholder "out"}/lib/systemd/system"
      "PRESETDIR=${placeholder "out"}/lib/systemd/system-preset"
      "DOCDIR=${placeholder "out"}/share/doc/aurora-sep-host-state"
    ];
    doCheck = true;
    checkTarget = "check";
    postInstall = ''
      # The shebang names the distribution python, which NixOS does not have
      # under /usr; point it at the store interpreter, as the fido package
      # does for its python daemons.
      substituteInPlace $out/libexec/aurora-sep-host-state-repair \
        --replace-fail "#!/usr/bin/python3 -I" "#!${final.python3.interpreter} -I"
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      runHook preInstallCheck
      AURORA_SEP_HOST_STATE="$TMPDIR/no-store.bin" AURORA_SEP_QUARANTINE="$TMPDIR/no-quarantine" \
        $out/libexec/aurora-sep-host-state-repair
      runHook postInstallCheck
    '';
    passthru.commit = pins.aurora-sep-host-state.commit;
    meta = {
      description = "Recover a truncated SEP host-state store after a power cut";
      homepage = "https://github.com/aurora-silicon/aurora-sep-userspace";
      license = final.lib.licenses.mit;
      platforms = final.lib.platforms.linux;
    };
  };
  aurora-firstboot = final.callPackage ./firstboot.nix { };
  aurora-power-budget = final.callPackage ./power-budget.nix { };
  aurora-secboot = final.callPackage ./secboot.nix { };
  aurora-attestation-client = final.callPackage ./attestation-client.nix { };
  aurora-attestation-verifier = final.callPackage ./attestation-verifier.nix { };
  aurora-cec = final.callPackage ./cec.nix { };
  aurora-control = final.callPackage ./control.nix { };
  # The installed macOS's Wi-Fi firmware onto the ESP (modules/wifi-firmware.nix).
  aurora-wifi-firmware = final.callPackage ./aurora-wifi-firmware.nix {
    src = source "aurora-wifi-firmware";
    version = pins.aurora-wifi-firmware.version;
  };
  # The speakerguardd v2 upgrade tool (modules/speaker-upgrade.nix).
  aurora-speaker-upgrade = final.callPackage ./aurora-speaker-upgrade.nix {
    src = source "aurora-speaker-upgrade";
    version = pins.aurora-speaker-upgrade.version;
  };
  # The speaker protection stack selector (modules/audio.nix).
  aurora-speaker-stack = final.callPackage ./aurora-speaker-stack.nix { };
  aurora-avd-firmware = final.callPackage ./avd-fw.nix {
    src = source "avd-fw";
    version = pins.avd-fw.version;
  };
  # Userspace for the kernel's ANE driver; no firmware, module or overlays.
  mil-hwx-compiler = final.callPackage ./mil-hwx-compiler.nix {
    basePatch = stableFile ./ane/gnustep-base-block-ivar.patch;
    baseSrc = let pin = pins.mil-hwx-compiler.extra_sources.gnustep-base; in final.fetchurl {
      name = "gnustep-base-${pin.commit}.tar.gz";
      url = pin.source_url;
      inherit (pin) sha256;
    };
    src = source "mil-hwx-compiler";
    version = pins.mil-hwx-compiler.version;
  };
  omarchy-ane-tools = final.callPackage ./omarchy-ane-tools.nix {
    src = source "omarchy-ane-tools";
    version = pins.omarchy-ane-tools.version;
  };
  # power-profiles-daemon reads the platform profile only from ACPI's
  # /sys/firmware/acpi/platform_profile. A device tree boot (Apple silicon)
  # has a platform profile only as a class device, such as the M5 Pro/Max
  # CLPC's apple-clpc: fall back to the first /sys/class/platform-profile
  # device when the ACPI file is missing. Use low-power and balanced
  # even when the class device has no performance mode.
  power-profiles-daemon = prev.power-profiles-daemon.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/power-profiles-daemon-platform-profile-class.patch)
      (stableFile ./patches/power-profiles-daemon-two-class-profiles.patch)
    ];
  });
  # Drive.Size for NVMe controllers that leave TNVMCAP at zero, such as the
  # Apple silicon SSDs, from their namespaces (udisks f032f09cc760 for 2.11.x),
  # so GNOME's About page and desktop tools show the internal disk's capacity.
  # udisks 2.12.0 has f032f09cc760 itself and the backport no longer applies,
  # so a nixpkgs bump past 2.11 drops it instead of failing the build.
  udisks = prev.udisks.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ final.lib.optional (final.lib.versionOlder old.version "2.12.0")
      (stableFile ./patches/udisks-nvme-namespace-size.patch);
  });
  # PipeWire with the patches fedora-aurora and alarm-aurora carry, for the
  # daemon (modules/audio.nix sets it as services.pipewire.package). It is a
  # separate attribute, not a replacement for pipewire: clients that link
  # libpipewire (SDL, Qt, the portals, the compositors) keep nixpkgs' cached
  # builds, and the fixed code runs where the speaker graph runs, in the
  # daemon's filter-chain. 1006: filter-graph keeps the software volume at
  # unity on every volume or mute update, so a repeated write no longer
  # applies the speaker volume twice (-31 dB at a 30 % slider). 1005: it
  # follows its plugins' latency after activation. 1007: spa-alsa waits a
  # period after a refused start and reports refusals at most once per 5 s;
  # 1008: a retry on a PCM that a system sleep suspended is an info line.
  # 1009: display audio nodes carry the ELD product name (upstream efb5aa06).
  # 1010: a stream whose start the driver refused is prepared again on the next
  # start (it failed every later start with -EPIPE until PipeWire restarted).
  # 1013-1014: upstream b71b90721d and 2daeb938a8, a client going idle or
  # reactivating mid-cycle no longer stalls the graph cycle (speaker XRUN and
  # pop on a seek or short sound). 1015: a filter-graph volume control with
  # soft-mute = false carries the mute itself, so a mute no longer cuts the
  # speaker graph's input and makes its filters ring. 1016: an async node
  # moving to another driver keeps its buffer slot parity, so the first quantum
  # of a stream that starts the speaker graph is neither silence nor dropped
  # (speakerguardd#417).
  # 1000-1004: AirPlay (RAOP)
  # sender fixes. nixpkgs runs the meson suite, with both new tests.
  aurora-pipewire = prev.pipewire.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ map stableFile [
      ./patches/pipewire/1000-module-raop-match-an-RTSP-reply-without-CSeq-to-the-.patch
      ./patches/pipewire/1001-module-raop-sink-say-why-a-receiver-session-was-drop.patch
      ./patches/pipewire/1002-module-raop-sink-default-sess.latency.msec-to-whole-.patch
      ./patches/pipewire/1003-module-raop-discover-reload-a-sink-that-unloaded-its.patch
      ./patches/pipewire/1004-module-raop-sink-give-up-on-a-session-that-never-rea.patch
      ./patches/pipewire/1005-filter-graph-follow-plugin-latency-after-activation.patch
      ./patches/pipewire/1006-filter-graph-keep-the-software-volume-at-unity-on-ev.patch
      ./patches/pipewire/1007-alsa-back-off-a-refused-snd_pcm_start-and-rate-limit.patch
      ./patches/pipewire/1008-alsa-a-start-on-a-suspended-PCM-is-expected-not-an-error.patch
      ./patches/pipewire/1009-alsa-put-the-ELD-product-name-on-HDMI-DP-nodes.patch
      ./patches/pipewire/1010-alsa-prepare-a-stream-again-after-its-start-failed.patch
      ./patches/pipewire/1011-alsa-announce-an-HDMI-DP-node-again-when-its-monitor.patch
      ./patches/pipewire/1012-alsa-use-the-ELD-product-name-as-the-HDMI-DP-node-an.patch
      ./patches/pipewire/1013-impl-node-don-t-update-the-driver-pending-state.patch
      ./patches/pipewire/1014-impl-node-remove-pending-from-peers-of-inactive-node.patch
      ./patches/pipewire/1015-filter-graph-let-a-volume-control-carry-the-mute-sof.patch
      ./patches/pipewire/1016-impl-node-preserve-async-slot-parity-on-driver-change.patch
      ./patches/pipewire/1018-gst-report-incompatible-source-caps.patch
    ];
    doCheck = true;
  });
  # GStreamer's V4L2 plugin with the patches fedora-aurora, alarm-aurora and
  # debian-aurora carry: ProRes, a supported capture format before allocation,
  # timestamps with B-frames, and the encoder crash at heights that are not a
  # multiple of 16, such as 1080 (aurora-silicon/linux#7297). A separate
  # attribute, not a replacement: Qt Multimedia links gst-plugins-good, so
  # replacing it would rebuild most of the desktop instead of using nixpkgs'
  # cached builds. modules/video.nix puts its video4linux2 plugin in front.
  aurora-gst-plugins-good = prev.gst_all_1.gst-plugins-good.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ map stableFile [
      ./patches/gst-plugins-good/0001-v4l2-add-ProRes-decoder-and-encoder.patch
      ./patches/gst-plugins-good/0002-v4l2videodec-switch-to-a-supported-capture-format-be.patch
      ./patches/gst-plugins-good/0003-v4l2videoenc-offset-DTS-and-set-min-pts-when-B-frames.patch
      ./patches/gst-plugins-good/0004-v4l2-preserve-mplane-output-plane-offsets.patch
    ];
  });
  # AirPlay 2 receivers (services.shairport-sync with nqptp): nqptp's main loop
  # polled with a 10 ms select() timeout, so its SCHED_FIFO thread woke 100
  # times a second with no AirPlay session and held a CPU cluster at its top
  # performance state (0.3-1.4 W at idle on Aurora's Macs). Fedora's nqptp
  # 1.2.9 carries this patch; it blocks until a packet arrives or a clock is
  # waiting to be awakened. Same file as fedora-aurora packages/nqptp.
  nqptp = prev.nqptp.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [ (stableFile ./patches/nqptp-1.2.9-idle-wakeups.patch) ];
  });
  upower = prev.upower.overrideAttrs (old: {
    src = source "upower-aurora";
    version = pins.upower-aurora.version;
    doCheck = true;
    postConfigure = (old.postConfigure or "") + ''
      meson test --list > aurora-registered-tests.txt
      grep -q test_macsmc_kernel_time_at_zero_rate aurora-registered-tests.txt
      grep -q test_other_supply_ignores_kernel_time aurora-registered-tests.txt
      grep -q test_macsmc_kernel_time_charge_units aurora-registered-tests.txt
    '';
  });
  # FEX from Aurora's fork in place of nixpkgs' (fex.nix).
  fex = import ./fex.nix {
    inherit (final) lib fetchurl runCommand;
    inherit (prev) fex;
    pin = pins.fex-emu;
  };
  aurora-proton = final.callPackage ./pkgs/proton { };
  # Aurora's Steam: nixpkgs' steam FHS environment around the native ARM64
  # launcher (steam/package.nix) in place of Valve's x86 bootstrap.
  steam-unwrapped = final.callPackage ./steam/package.nix {
    src = source "aurora-steam-native";
    inherit (pins.aurora-steam-native) commit;
  };
  steam = final.callPackage ./steam/fhs.nix { };
  # The userpages launcher, from the kernel's own source: it uses that tree's
  # private PR_AURORA_* prctl numbers.
  aurora-userpages = userpages "kernel-aurora";
  auroraEdgePackages = edgeGraphics // {
    linux-asahi = kernelPackages "kernel-aurora-edge" ./kernel/edge;
    aurora-userpages = userpages "kernel-aurora-edge";
  };
  aurora-bindgen = final.callPackage ./bindgen { llvmPackages = kernelLLVM; };
  # apfs.ko's Rust engine; both kernels link it (pkgs/kernel.nix).
  aurora-apfs-engine = final.callPackage ./pkgs/apfs-engine.nix {
    src = source "apfs";
    pin = pins.apfs;
  };
  linux-asahi = kernelPackages "kernel-aurora" ./kernel;
  # Keep m1n1.override { customLogo = ...; } available to installed systems.
  m1n1 = assert final.lib.assertMsg (auraMonitorFree -> kernelCtxrExecmem)
    "aura without the monitor needs a kernel built with CONFIG_ARM64_CTXR_EXECMEM=y";
    let
      stage1Pin = pins.aura.extra_sources.aura-stage1;
      stage1ReleasePin = pins.aura.extra_sources.aura-stage1-release;
    in
    import ./pkgs/aura.nix {
    inherit (final) lib rustPlatform buildPackages;
    inherit (prev) m1n1;
    inherit auraMonitorFree stage1Pin stage1ReleasePin;
    src = source "aura";
    stage1Src = final.fetchurl {
      name = "aura-stage1-${stage1Pin.commit}.tar.gz";
      url = stage1Pin.source_url;
      hash = stage1Pin.nix_hash;
    };
    stage1ReleaseZip = final.fetchurl {
      name = stage1ReleasePin.archive_file;
      url = stage1ReleasePin.source_url;
      hash = stage1ReleasePin.nix_hash;
    };
    pin = pins.aura;
    llvmPackages = kernelLLVM;
  };
  uboot-asahi = prev.uboot-asahi.overrideAttrs (_old: {
    src = source "uboot-aurora";
    version = pins.uboot-aurora.version;
    patches = [ ];
  });
  aurora-alsa-utils = (final.callPackage (final.path + "/pkgs/by-name/al/alsa-utils/package.nix") { }).overrideAttrs (old: {
    src = source "alsa-utils";
    version = pins.alsa-utils.version;
    patches = (old.patches or [ ]) ++ map stableFile [
      ./patches/alsactl-skip-locked-controls.patch
    ];
  });
  # loud_comp reports 7680 frames of latency at every FFT size while delaying
  # exactly the FFT size (1024 in every speaker graph): filter-chain then
  # published 7.5x that node's delay and AirPlay receivers ran ~150 ms early.
  # The patch (fedora-aurora#27, rebased on 1.2.37) reads the latency after the
  # new FFT rank is set. The install check runs every plugin the speaker graphs
  # use and compares its latency port with the measured impulse delay.
  lsp-plugins = prev.lsp-plugins.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/lsp-plugins/1000-loud_comp-report-the-latency-of-the-FFT-size-in-use.patch)
    ];
    nativeInstallCheckInputs = (old.nativeInstallCheckInputs or [ ]) ++ [ final.lilv final.pkg-config ];
    doInstallCheck = true;
    installCheckPhase = ''
      runHook preInstallCheck
      $CC -O2 -o lsp-latency-check ${stableFile ./patches/lsp-plugins/lsp-latency-check.c} $(pkg-config --cflags --libs lilv-0) -lm
      LV2_PATH=$out/lib/lv2 ./lsp-latency-check
      runHook postInstallCheck
    '';
  });
  asahi-audio = prev.asahi-audio.overrideAttrs (old: {
    src = source "aurora-audio";
    version = "${pins.aurora-audio.version}-aurora29";
    # speakerguardd v2 drives every Mac's speakers from the Mac's own tuning: no
    # speaker graph, speaker FIR or raw speaker volume lock is installed (the
    # same patch as fedora-aurora and alarm-aurora aurora-audio).
    patches = (old.patches or [ ]) ++ [
      (stableFile ./patches/0001-install-no-speaker-graphs.patch)
    ];
    postInstall = (old.postInstall or "") + ''
      echo ${pins.aurora-audio.commit} > "$out/.aurora-audio-commit"
      test ! -e "$out/share/wireplumber/scripts/device/asahi-keep-profile.lua"
      test -s "$out/share/wireplumber/scripts/device/asahi-jack-switch.lua"
      # MCA speaker PCMs wake on period interrupts: a chrony slew no longer
      # re-prepares the timer-scheduled sink (aurora-audio 4.1-14 on Fedora/ALARM).
      install -Dm644 ${stableFile ./patches/99-aurora-speaker-irq.conf} "$out/share/wireplumber/wireplumber.conf.d/99-aurora-speaker-irq.conf"
    '';
    # nixpkgs' fixup phase rewrites /usr paths to this output first.
    postFixup = (old.postFixup or "") + ''
      wp="$out/share/wireplumber/wireplumber.conf.d/99-asahi.conf"
      # No speaker graph, speaker FIR or speaker rule of the Asahi stack (ignore comments).
      test -z "$(find "$out/share/asahi-audio" \( -name 'graph*.json' -o -name '*.wav' \) -print)"
      if grep -Ev '^[[:space:]]*#' "$wp" | grep -Eq 'graph[^"/]*\.json|RawSpeakers|asahi-lock-volume'; then
        echo '99-asahi.conf still creates or locks a speaker path' >&2; exit 1
      fi
      test ! -e "$out/share/wireplumber/scripts/device/asahi-lock-volume.lua"
      grep -qF 'session.dont-restore-off-profile = true' "$wp"
      grep -qF 'event:get_properties () ["node.name"]' \
        "$out/share/wireplumber/scripts/device/asahi-jack-switch.lua"
      ! awk '/asahi-jack-switch-node-removed/,/\}:register \(\)/' \
        "$out/share/wireplumber/scripts/device/asahi-jack-switch.lua" \
        | grep -qF 'event:get_subject ().properties'
      # Every filter the rules create is installed: the microphone graphs.
      for f in $(grep -o "$out/share/asahi-audio/[^\"]*" "$wp"); do
        test -s "$f"
      done
      grep -qF 'node.description = "External Headphones"' "$wp"
      grep -qF 'Apple[JK][0-9][0-9][0-9][a-z]?Mic,0' "$wp"
      test -s "$out/share/wireplumber/scripts/device/asahi-headphone-law.lua"
      test -s "$out/share/wireplumber/scripts/lib/asahi-headphone-utils.lua"
      test -s "$out/share/wireplumber/scripts/default-nodes/aurora-network-sinks.lua"
      test -s "$out/share/wireplumber/scripts/default-nodes/aurora-raw-speakers.lua"
      test -s "$out/share/wireplumber/scripts/node/aurora-speaker-default.lua"
      grep -qF 'device.routes.default-sink-volume = 0.125' "$wp"
      test -s "$out/share/asahi-audio/j714/headphones.json"
      for board in j293 j313 j314 j316 j413 j415 j604 j614 j616 j700 j704 j714; do
        test -s "$out/share/asahi-audio/$board/mic.json"
      done
    '';
    # aurora-audio >= 4.1-18 removes the legacy speaker graphs for speakerguardd v2;
    # asahi-audio#36 drops asahi-keep-profile.lua and #44 adds asahi-jack-switch.lua.
    passthru = (old.passthru or { }) // { noSpeakerGraphs = true; };
  });
  # The Asahi speaker DSP for a user who sets aurora.speakers.stack =
  # "speakersafetyd": the speaker graphs, their FIRs and the raw speaker volume
  # lock, cut from the same asahi-audio tree with the four Plan A board rules
  # restored and checked per speaker PCM with aurora-speaker-stack's own check.
  # modules/audio.nix adds it to WirePlumber only for that opt-out.
  aurora-audio-legacy-speakers = final.stdenvNoCC.mkDerivation {
    pname = "aurora-audio-legacy-speakers";
    version = "${pins.aurora-audio.version}-aurora2";
    src = source "aurora-audio";
    patches = [ (stableFile ./patches/0002-legacy-speakers-restore-plan-a-boards.patch) ];
    nativeBuildInputs = [ final.python3 ];
    dontConfigure = true;
    dontBuild = true;
    installPhase = ''
      runHook preInstall
      make install DESTDIR="$PWD/full" PREFIX=/usr
      python3 -I ${./speaker-stack/gen-legacy-speakers.py} ${./speaker-stack/aurora-speaker-stack} full cut
      mkdir -p "$out/share"
      cp -a cut/usr/share/asahi-audio "$out/share/"
      install -Dm644 cut/usr/share/wireplumber/scripts/device/asahi-lock-volume.lua \
        "$out/share/wireplumber/scripts/device/asahi-lock-volume.lua"
      install -Dm644 cut/usr/share/aurora-audio/legacy-speakers/90-aurora-legacy-speakers.conf \
        "$out/share/wireplumber/wireplumber.conf.d/90-aurora-legacy-speakers.conf"
      # The fragment and the graphs point into this output.
      grep -rlZ /usr/share/asahi-audio "$out/share" | xargs -0 sed -i "s|/usr/share/asahi-audio|$out/share/asahi-audio|g"
      if grep -rq /usr/share "$out/share"; then echo 'a /usr/share path is left' >&2; exit 1; fi
      install -Dm644 LICENSE "$out/share/licenses/aurora-audio-legacy-speakers/LICENSE"
      runHook postInstall
    '';
    # WirePlumber's module puts these on the daemon's LV2_PATH.
    passthru.requiredLv2Packages = [ final.bankstown-lv2 final.lsp-plugins ];
    meta = {
      description = "Asahi speaker DSP for the speakersafetyd user opt-out";
      license = final.lib.licenses.mit;
      platforms = [ "aarch64-linux" ];
    };
  };
  # A VRR-capable output defaults to variable refresh rate: the variable
  # variant of the preferred mode becomes the preferred one, which new monitor
  # configurations use. Saved configurations still win. The same patch is in
  # fedora-aurora's mutter package (fedora-aurora PR 41).
  # A panel that scales PQ with its backlight reports PQ_REFERENCE_LUMINANCE;
  # in BT.2100 mode mutter then keeps that backlight as the brightness control
  # and puts its reference white at the reported PQ level (PQ 100 cd/m² on
  # Apple's EDR panels) instead of 203 cd/m².
  # A built-in panel in a variable refresh rate mode uses it on its whole
  # desktop, not only for fullscreen surfaces, so an idle desktop lets the
  # panel drop to its minimum rate.
  # The renderer drops the onscreens it queued for power save page flips when
  # it is disposed, before the Cogl display goes away, so gnome-shell does not
  # crash at shutdown while outputs are in power save.
  # Each stage view keeps its GL viewport within its own framebuffer, so a
  # scaled built-in panel next to several monitors is not squashed when the
  # stage is wider than GL's 16384 pixel viewport limit, a PCI GPU behind
  # the SoC's platform PCIe bridge (an eGPU) is not taken for the integrated
  # GPU, and unplugged secondary GPUs are removed and their DRM/GBM fds
  # released so hot-unplugging an eGPU does not leave stale devices or leak
  # driver references. The same patches are in fedora-aurora's mutter package.
  mutter = prev.mutter.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ map stableFile [
      ./patches/mutter-prefer-variable-refresh-rate.patch
      ./patches/mutter-pq-reference-luminance.patch
      ./patches/mutter-builtin-desktop-vrr.patch
      ./patches/mutter-power-save-onscreens-dispose.patch
      ./patches/mutter-linear-backlight-perceptual-scale.patch
      ./patches/mutter-drm-lease-ignore-outputs-without-a-monitor.patch
      ./patches/mutter-stage-viewport-within-view-framebuffer.patch
      ./patches/mutter-udev-pci-gpu-not-platform.patch
      ./patches/mutter-remove-unplugged-secondary-gpus.patch
    ];
  });
  # Apple DCP on macOS 27 firmware (T6041 external pipes, T8142) can expose
  # alpha-only primary planes (ARGB/ABGR without XRGB8888/XRGB2101010). Fall
  # back to supported alpha scanout formats when XRGB is missing so Hyprland
  # can modeset those outputs instead of looping on XR24 swapchain errors.
  # Same fix as omarchy-pkgs's pkgbuilds/hyprland/alpha-format-fallback.patch,
  # in its v0.57.2 form (formatToString moved to src/ipc/s1/Commands.cpp).
  hyprland = prev.hyprland.overrideAttrs (old: {
    patches = (old.patches or [ ]) ++ map stableFile [
      ./patches/hyprland-alpha-format-fallback.patch
    ];
  });
  # Firefox's RDD sandbox admits the media controller node of an allowed M2M
  # decoder and the four media/request ioctls libva-v4l2-request needs, so
  # VA-API decodes on the AVD with the sandbox on (Mozilla bug 2080696; the
  # same patch as fedora-aurora and alarm-aurora). nixpkgs' firefox wraps this
  # firefox-unwrapped, so programs.firefox gets it, and it rebuilds with every
  # nixpkgs Firefox update.
  #
  # Built without PGO and LTO, like Fedora's and Arch Linux ARM's aarch64
  # Firefox. On aarch64-linux nixpkgs builds Firefox twice for PGO (an
  # instrumented build, a profiling run, then a full-LTO rebuild); the
  # instrumented build alone took over four hours on a 4-core CI runner, so the
  # whole build never finished inside the runner's 6 hour job limit.
  firefox-unwrapped =
    (prev.firefox-unwrapped.override {
      enablePGO = false;
      enableLTO = false;
    }).overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [
        (stableFile ./patches/firefox-rdd-v4l2-request.patch)
        (stableFile ./patches/firefox-v4l2m2m-hw-encode.patch)
      ];
    });
  # Chromium on aarch64-linux: nixpkgs' chromium/common.nix sets
  # use_vaapi=false and use_v4l2_codec=true on aarch64, which disables VA-API
  # and falls back to software decode (or stalls/resets Apple AVD on HEVC if
  # forced onto V4L2VideoDecoder). Flip the GN flags in chromium.browser to
  # use_vaapi=true / use_v4l2_codec=false (matching upstream Chromium and
  # Debian arm64), and wrap chromium with Aurora's default VA-API feature
  # flags while preserving NIXOS_OZONE_WL's WaylandWindowDecorations and any
  # user commandLineArgs.
  chromium-browser-aurora =
    if final.stdenv.hostPlatform.isAarch64
    then prev.chromium.browser.overrideAttrs (old: {
      configurePhase = builtins.replaceStrings
        [ "use_vaapi=false" "use_v4l2_codec=true" ]
        [ "use_vaapi=true" "use_v4l2_codec=false" ]
        old.configurePhase;
    })
    else prev.chromium.browser;
  chromium = final.lib.makeOverridable (
    {
      commandLineArgs ? "",
      enableWideVine ? false,
      ...
    }@args:
    let
      vaapiFeatures = "AcceleratedVideoEncoder,AcceleratedVideoDecodeLinuxGL,ChromeOSHWVBREncoding,VaapiIgnoreDriverChecks";
      base = prev.chromium.override (args // {
        commandLineArgs = "";
        enableWideVine = false;
      });
      auroraBrowser =
        if base.browser == prev.chromium.browser
        then final.chromium-browser-aurora
        else if final.stdenv.hostPlatform.isAarch64
        then base.browser.overrideAttrs (old: {
          configurePhase = builtins.replaceStrings
            [ "use_vaapi=false" "use_v4l2_codec=true" ]
            [ "use_vaapi=true" "use_v4l2_codec=false" ]
            old.configurePhase;
        })
        else base.browser;
      auroraWV =
        if enableWideVine then
          final.runCommand (auroraBrowser.name + "-wv") { inherit (auroraBrowser) version; } ''
            mkdir -p $out
            cp -a ${auroraBrowser}/* $out/
            chmod u+w $out/libexec/chromium
            cp -a ${final.widevine-cdm}/share/google/chrome/WidevineCdm $out/libexec/chromium/
          ''
        else
          auroraBrowser;
      extraFlags =
        ''--add-flags "--enable-features=\''${NIXOS_OZONE_WL:+\''${WAYLAND_DISPLAY:+WaylandWindowDecorations,}}${vaapiFeatures}"''
        + final.lib.optionalString (commandLineArgs != "")
          " --add-flags ${final.lib.escapeShellArg commandLineArgs}";
    in
    base.overrideAttrs (old: {
      buildCommand =
        builtins.replaceStrings
          [
            "${base.browser}/libexec/chromium/chromium"
            "${base.browser.sandbox}"
            "'${base.browser}'/share/*"
            "--ozone-platform-hint=auto --enable-features=WaylandWindowDecorations --enable-wayland-ime=true"
            "--add-flags ''"
          ]
          [
            "${auroraWV}/libexec/chromium/chromium"
            "${auroraBrowser.sandbox}"
            "'${auroraWV}'/share/*"
            "--ozone-platform-hint=auto --enable-wayland-ime=true"
            extraFlags
          ]
          old.buildCommand;
      passthru = (old.passthru or { }) // {
        browser = auroraBrowser;
      };
    })
  ) (final.config.chromium or { });
  # nixpkgs exposes a symlink join here: overriding its src does not replace
  # the inner model derivation. Build the pinned models explicitly, then merge
  # them ahead of the native common UCM definitions.
  alsa-ucm-conf-asahi = final.callPackage ./pkgs/ucm.nix {
    src = source "alsa-ucm-conf-aurora";
    pin = pins.alsa-ucm-conf-aurora;
  };
  # speakerguardd v2 is the speaker stack: speakersafetyd is not installed.
  # nixos-apple-silicon's sound module (hardware.asahi.setupAsahiSound, which
  # also sets up PipeWire and WirePlumber with asahi-audio) adds this package's
  # unit and udev rule; an empty package leaves nothing of it to install, and
  # modules/platform.nix masks speakersafetyd.service.
  speakersafetyd = final.runCommand "speakersafetyd-not-shipped" {
    meta.description = "Empty: speakerguardd v2 is the speaker protection on Aurora";
  } "mkdir -p $out";
  # nixpkgs' own build, unchanged and installed by nothing here: kept so that a
  # user's explicit choice of speakersafetyd can still name it.
  speakersafetyd-nixpkgs = prev.speakersafetyd;
  # speakerguardd 1.0, the only speaker stack (packaged as speakerguardd-v2;
  # the 0.1 daemon is gone). modules/speakerguardd-v2.nix installs it, and the
  # Aurora platform always turns it on with aurora-speaker-upgrade.
  speakerguardd-v2 = let
    # The crates this package ships; the rig and benchmark crates stay out.
    crates = [ "-p" "sgv2-core" "-p" "sgv2-lv2" "-p" "sgv2-supervisor" "-p" "aurora-speaker-tuning" ];
    units = [ "speakerguardd.service" "speakerguardd-provision.service" "speakerguardd-selfcheck.service"
              "speakerguardd-switchtest.service" "speakerguardd-seat.service" "speakerguardd-seat.path" "speakerguardd-sleep.service" ];
    userUnits = [ "speakerguardd-session.service" "speakerguardd-graph.service" "speakerguardd-ready.service" ];
  in rustPackage "speakerguardd-v2" ./locks/speakerguardd-v2.Cargo.lock {
    cargoBuildFlags = crates;
    cargoTestFlags = crates;
    # RC8.2+ knows the dual-interface kernel (linux#1279: "Speaker Volume
    # Unlock" by default, v2's lease only after the root-only switch). A v2
    # older than speakerguardd#117/#131/#134 (e.g. 0.31) refuses on that kernel
    # and leaves the speakers silent (safe, at the kernel lock): the module
    # asserts this flag, and postPatch proves it from the sources.
    passthru.dualInterface = true;
    postPatch = ''
      grep -q "def interface" packaging/session/speakerguardd-gate || { echo "speakerguardd-v2: these sources do not know the dual-interface kernel (speakerguardd#117)"; exit 1; }
    '';
    # Provisioning, the gate, the self-check and the session helper are
    # Python; their shebangs are patched to this interpreter. The tools they
    # call come from the units' path (modules/speakerguardd-v2.nix), except
    # the gate's, which also runs as the older daemons' ExecCondition.
    buildInputs = [ final.python3 ];
    nativeCheckInputs = [ final.python3 ];
    # test_provision.py runs speakerguardd-provision directly (speakerguardd#341):
    # its #!/usr/bin/python3 does not exist in the build sandbox, so the
    # scripts point at this interpreter (the one postInstall patches in) first.
    postCheck = ''
      sed -i '1s@^#!/usr/bin/python3@#!${final.python3}/bin/python3@' \
        packaging/session/speakerguardd-provision packaging/session/speakerguardd-gate \
        packaging/session/speakerguardd-selfcheck packaging/session/speakerguardd-session
      python3 -I packaging/session/test_provision.py
      python3 -I packaging/session/test_wiring.py
      python3 -I packaging/session/test_verify.py
      python3 -I packaging/session/test_session.py
    '';
    postInstall = ''
      lx=$out/libexec/speakerguardd-v2
      mkdir -p $lx $out/lib/lv2/sgv2.lv2 $out/lib/systemd/system $out/lib/systemd/user
      mv $out/bin/speakerguardd $lx/speakerguardd
      mv $out/lib/libsgv2_lv2.so $out/lib/lv2/sgv2.lv2/libsgv2_lv2.so
      rm -f $out/lib/*.rlib $out/lib/*.a
      cp crates/sgv2-lv2/lv2/sgv2.lv2/*.ttl $out/lib/lv2/sgv2.lv2/
      # Every plugin the bundle names must be the library installed beside it.
      if grep -ho 'lv2:binary <[^>]*>' $out/lib/lv2/sgv2.lv2/*.ttl | grep -v '<libsgv2_lv2.so>'; then
        echo 'The sgv2 bundle names a library this package does not install' >&2; exit 1
      fi
      for f in speakerguardd-provision speakerguardd-gate speakerguardd-selfcheck speakerguardd-session; do
        install -Dm755 packaging/session/$f $lx/$f
        substituteInPlace $lx/$f --replace-quiet /usr/share/speakerguardd/ $out/share/speakerguardd/
      done
      install -Dm644 packaging/session/wiring.py packaging/session/gen.py -t $lx
      substituteInPlace $lx/gen.py --replace-fail /usr/share/speakerguardd/ $out/share/speakerguardd/
      substituteInPlace $lx/speakerguardd-gate $lx/speakerguardd-provision \
        --replace-fail 'default="aurora-speaker-tuning"' "default=\"$out/bin/aurora-speaker-tuning\""
      substituteInPlace $lx/speakerguardd-gate --replace-fail '["amixer",' '["${final.alsa-utils}/bin/amixer",'
      # PipeWire's context.exec starts `speakerguardd-session mic`, whose
      # chain is a second pipewire process: name it by store path, since the
      # user pipewire.service PATH need not hold a pipewire binary.
      substituteInPlace $lx/speakerguardd-session \
        --replace-fail 'default="pipewire"' 'default="${final.aurora-pipewire}/bin/pipewire"'
      patchShebangs --host $lx
      # The fleet gate's data (qualified boards per protection unit), unchanged
      # from upstream. Every per-board value is derived from the Mac's device
      # tree and tuning at run time (wiring.py); no machine table is shipped.
      install -Dm644 packaging/session/gate.json -t $out/share/speakerguardd
      # The macOS parity attestations speakerguardd-selfcheck verify reads
      # (speakerguardd#114); a missing file refuses every Mac.
      install -Dm644 packaging/session/parity.json -t $out/share/speakerguardd
      # The per-machine graphs, as reference data: provisioning generates the
      # machine's own from the self-check's record.
      install -Dm644 packaging/pipewire/sgv2-*.conf -t $out/share/speakerguardd/pipewire
      install -Dm644 packaging/wireplumber/60-sgv2-*.conf -t $out/share/speakerguardd/wireplumber
      install -Dm644 packaging/etc/speakerguardd.conf.example docs/NEW-PLATFORM.md -t $out/share/doc/speakerguardd-v2
      # The upstream units, under their own names so they install beside the
      # 0.1 unit, with the programs where this package installs them.
      rename() {
        sed -e "s@/usr/libexec/speakerguardd/@$lx/@g" -e "s@^ExecStart=/usr/bin/speakerguardd @ExecStart=$lx/speakerguardd @" \
            -e "s@/usr/share/speakerguardd/@$out/share/speakerguardd/@g" \
            -e 's@\bspeakerguardd\(-[a-z]\+\)\?\.\(service\|path\)\b@speakerguardd-v2\1.\2@g' "$1" > "$2"
      }
      for u in ${toString units}; do rename packaging/systemd/$u $out/lib/systemd/system/''${u/speakerguardd/speakerguardd-v2}; done
      for u in ${toString userUnits}; do rename packaging/systemd/$u $out/lib/systemd/user/''${u/speakerguardd/speakerguardd-v2}; done
      # Real-time limits for the user manager and for the programs that need them.
      install -Dm644 packaging/systemd/user@.service.d/50-speakerguardd-rt.conf -t $out/lib/systemd/system/user@.service.d
      for d in pipewire.service.d wireplumber.service.d; do
        install -Dm644 packaging/systemd/$d/50-speakerguardd-rt.conf -t $out/lib/systemd/user/$d
      done
      # The first desktop waits briefly while first-boot setup runs (speakerguardd#498).
      grep -qx "ExecStart=$lx/speakerguardd-provision wait-ready --timeout 30" $out/lib/systemd/user/speakerguardd-v2-ready.service
      sd=$out/lib/systemd/system
      grep -qx "ExecStart=$lx/speakerguardd \$SGV2_ARGS" $sd/speakerguardd-v2.service
      grep -qx 'Requires=speakerguardd-v2-provision.service speakerguardd-v2-selfcheck.service' $sd/speakerguardd-v2.service
      grep -qx 'Requires=speakerguardd-v2-provision.service' $sd/speakerguardd-v2-selfcheck.service
      grep -qx "ExecStart=$lx/speakerguardd-provision seat --unit speakerguardd-v2.service" $sd/speakerguardd-v2-seat.service
      grep -qx "ExecStartPost=$lx/speakerguardd-provision activate --graph-unit speakerguardd-v2-graph.service" $sd/speakerguardd-v2-selfcheck.service
      grep -qx "ExecStart=$lx/speakerguardd-provision sleep --unit speakerguardd-v2.service" $sd/speakerguardd-v2-sleep.service
      # The switch test runs after login, before the supervisor (speakerguardd#102).
      grep -qx 'Requires=speakerguardd-v2-switchtest.service' $sd/speakerguardd-v2.service
      grep -qx 'After=speakerguardd-v2-selfcheck.service systemd-user-sessions.service' $sd/speakerguardd-v2-switchtest.service
      grep -qx "ExecCondition=$lx/speakerguardd-selfcheck pending" $sd/speakerguardd-v2-switchtest.service
      grep -qx "ExecStopPost=$lx/speakerguardd-selfcheck pending --clear" $sd/speakerguardd-v2-switchtest.service
      grep -qx "ExecStop=$lx/speakerguardd-provision wake --unit speakerguardd-v2.service" $sd/speakerguardd-v2-sleep.service
      # The supervisor and the sleep hooks need a qualified board (gate v2);
      # provisioning, the seat follower and the silent self-check run first,
      # in the gate's prepare mode, and produce the records that qualify it.
      for u in speakerguardd-v2 speakerguardd-v2-sleep; do
        grep -qx "ExecCondition=$lx/speakerguardd-gate v2" $sd/$u.service
      done
      for u in speakerguardd-v2-provision speakerguardd-v2-selfcheck speakerguardd-v2-seat; do
        grep -qx "ExecCondition=$lx/speakerguardd-gate prepare" $sd/$u.service
      done
      if grep -Eq '^(OnFailure|OnSuccess)=|speakersafetyd|=speakerguardd\.service|/usr/' \
          $sd/speakerguardd-v2* $out/lib/systemd/user/speakerguardd-v2*; then
        echo 'A speakerguardd 1.0 unit chains to or names another daemon, or names a /usr path' >&2; exit 1
      fi
      install -Dm644 -t $out/share/licenses/speakerguardd-v2 LICENSE crates/aurora-speaker-tuning/LICENSE-aurora-audio-dsp
    '';
    meta = {
      description = "In-graph speaker protection for Apple Silicon Macs (speakerguardd 1.0)";
      homepage = "https://github.com/aurora-silicon/speakerguardd/tree/v2";
      # aurora-speaker-tuning is based on aurora-audio-dsp by saku, also MIT.
      license = final.lib.licenses.mit;
      platforms = [ "aarch64-linux" ];
      mainProgram = "aurora-speaker-tuning";
    };
  };
  bankstown-lv2 = prev.bankstown-lv2.overrideAttrs (_old: {
    src = source "bankstown";
    version = pins.bankstown.version;
    cargoDeps = final.rustPlatform.importCargoLock { lockFile = ./locks/bankstown.Cargo.lock; };
  });
  aurora-neo-platform-config = final.stdenvNoCC.mkDerivation {
    pname = "aurora-neo-platform-config";
    version = pins.aurora-neo-platform-config.version;
    src = source "aurora-neo-platform-config";
    dontBuild = true;
    doCheck = true;
    checkPhase = "sh tests/run.sh";
    installFlags = [ "PREFIX=$(out)" ];
    # Older pins install a board-specific palm override alongside Wi-Fi settings.
    postInstall = ''
      rm -f "$out/share/libinput/60-aurora-neo-j700.quirks"
    '';
  };
  # The logind lid policy for kernel-selected deep sleep: the files of
  # fedora-aurora's aurora-m5-platform-config (m5-platform/provenance.json),
  # with store paths.
  aurora-m5-platform-config = final.stdenvNoCC.mkDerivation {
    pname = "aurora-m5-platform-config";
    version = "1";
    src = ./m5-platform;
    dontBuild = true;
    doCheck = true;
    checkPhase = ''
      grep -Fxq 'RemainAfterExit=yes' aurora-m5-sleep-policy.service
      grep -Fq 'grep -Fq "[deep]" /sys/power/mem_sleep' aurora-m5-sleep-policy.service
      grep -Fxq 'HandleLidSwitchDocked=suspend' 90-aurora-m5-lid.conf
    '';
    installPhase = ''
      runHook preInstall
      share=$out/share/aurora-m5-platform-config
      install -Dm644 -t $share 90-aurora-m5-lid.conf
      install -Dm644 README.md $out/share/doc/aurora-m5-platform-config/README.md
      unit=$out/lib/systemd/system/aurora-m5-sleep-policy.service
      install -Dm644 aurora-m5-sleep-policy.service $unit
      substituteInPlace $unit \
        --replace-fail /usr/bin/sh ${final.bash}/bin/sh \
        --replace-fail /usr/bin/grep ${final.gnugrep}/bin/grep \
        --replace-fail /usr/bin/install ${final.coreutils}/bin/install \
        --replace-fail /usr/share/aurora-m5-platform-config $share \
        --replace-fail /usr/share/doc $out/share/doc
      runHook postInstall
    '';
  };
  # The camera denoise filter, a PipeWire user daemon. Backends load from the
  # package's own lib/aurora-camera-denoise: cdn-backend-ave.so (the video
  # encoder's temporal filter, the default where the kernel has it) and
  # cdn-backend-ane.so (the Neural Engine low-light stage) are built here.
  # aurora-camera-denoise-framing adds the OpenCV YuNet Center Stage framing
  # plugin and model. Settings come from /etc, which modules/camera-denoise.nix writes.
  aurora-camera-denoise = final.callPackage ./pkgs/camera-denoise.nix {
    src = source "camera-denoise";
    pin = pins.camera-denoise;
  };
  aurora-camera-denoise-framing = final.aurora-camera-denoise.override {
    enableFraming = true;
  };
  # The keyboard backlight that follows the ambient light sensor, a system
  # service. modules/kbd-light.nix enables it and writes its settings.
  aurora-kbd-light = final.callPackage ./pkgs/kbd-light.nix {
    src = source "kbd-light";
    pin = pins.kbd-light;
  };
  # Bring-up diagnostics, opt-in: modules/diag.nix installs it when
  # aurora.diag.enable is set.
  aurora-diag = final.callPackage ./pkgs/aurora-diag.nix {
    src = source "aurora-diag";
    pin = pins.aurora-diag;
  };
  # OpenSSH ecdsa-sk keys in the Secure Enclave (aurora-sep-userspace sk/):
  # the provider library, the udev rule giving the sep-key group /dev/sep-key
  # and its sysusers entry. modules/sep.nix installs it and makes the group.
  aurora-sep-sk = final.stdenv.mkDerivation {
    pname = "aurora-sep-sk";
    version = pins.aurora-sep-sk.version;
    src = source "aurora-sep-sk";
    sourceRoot = "${pins.aurora-sep-sk.archive_root}/sk";
    nativeBuildInputs = [ final.pkg-config ];
    buildInputs = [ final.openssl ];
    # The OpenSSH flow against software P-256 stand-ins: no root, no hardware.
    # Client tools only, as in the Fedora build: no sshd login in the sandbox.
    nativeCheckInputs = [
      (final.runCommand "openssh-client-tools" { } ''
        mkdir -p $out/bin
        for t in ssh ssh-keygen ssh-agent ssh-add; do ln -s ${final.openssh}/bin/$t $out/bin/$t; done
      '')
      final.gitMinimal
    ];
    makeFlags = [
      "PREFIX=${placeholder "out"}" "LIBDIR=${placeholder "out"}/lib"
      "UDEVRULESDIR=${placeholder "out"}/lib/udev/rules.d" "SYSUSERSDIR=${placeholder "out"}/lib/sysusers.d"
    ];
    doCheck = true;
    checkTarget = "check";
    postInstall = ''
      install -Dm644 ../docs/ssh-sk.md $out/share/doc/aurora-sep-sk/ssh-sk.md
    '';
    passthru.commit = pins.aurora-sep-sk.commit;
    meta = {
      description = "OpenSSH security-key provider for Secure Enclave keys";
      homepage = "https://github.com/aurora-silicon/aurora-sep-userspace";
      license = final.lib.licenses.mit;
      platforms = [ "aarch64-linux" ];
    };
  };
  # Secure Enclave LUKS2 unlock (aurora-sep-userspace luks/): aurora-sep-cryptenroll,
  # aurora-sep-fde (password-sealed volumes with owners), the cryptsetup token
  # plugin, pam_aurora_sep_fde and the initrd loader. modules/sep-luks.nix
  # installs it when asked.
  aurora-sep-luks = final.stdenv.mkDerivation {
    pname = "aurora-sep-luks";
    version = pins.aurora-sep-luks.version;
    src = source "aurora-sep-luks";
    sourceRoot = "${pins.aurora-sep-luks.archive_root}/luks";
    nativeBuildInputs = [ final.pkg-config ];
    buildInputs = [ final.cryptsetup final.json_c final.pam ];
    makeFlags = [
      "PREFIX=${placeholder "out"}"
      "TOKENDIR=${placeholder "out"}/lib/cryptsetup"
      "LIBEXECDIR=${placeholder "out"}/libexec"
      "PAMDIR=${placeholder "out"}/lib/security"
      # The default fde.conf; modules/sep-luks.nix links it to /etc/aurora-sep.
      "SYSCONFDIR=${placeholder "out"}/etc"
    ];
    # install-initrd adds the initrd loader and units that
    # aurora.sepLuks.initrd uses; the dracut/mkinitcpio parts are not needed.
    installTargets = [ "install" "install-initrd" ];
    # Kernel "user" keys stand in for the SEP. The test exits 77 when the
    # sandbox blocks the keyring. Kernels with af_alg_restrict refuse an
    # unprivileged ccm(aes) bind with ENOENT, which stops the test at its seal
    # step after the encoding checks have passed; that alone is not a failure
    # here. The LUKS2 file-image tests need root and run in
    # aurora-sep-userspace's CI. Any other failure fails the build.
    doCheck = true;
    checkPhase = ''
      runHook preCheck
      make test/test-seal
      status=0
      ./test/test-seal > test-seal.log 2>&1 || status=$?
      cat test-seal.log
      if [ "$status" = 1 ] && [ "$(grep -c '^FAIL' test-seal.log)" = 1 ] &&
         grep -qx 'seal failed: No such file or directory' test-seal.log; then
        echo "AF_ALG ccm(aes) is restricted in this build root; seal round trip not run"
      elif [ "$status" != 0 ] && [ "$status" != 77 ]; then
        exit 1
      fi
      runHook postCheck
    '';
    postInstall = ''
      for doc in luks-sep.md luks-sep-initrd.md luks-sep-owners.md; do
        install -Dm644 ../docs/$doc $out/share/doc/aurora-sep-luks/$doc
      done
      # pam_aurora_sep_fde is built only when pkg-config finds pam.
      test -e $out/lib/security/pam_aurora_sep_fde.so
    '';
    passthru.commit = pins.aurora-sep-luks.commit;
    meta = {
      description = "Unlock LUKS2 volumes with the Apple Secure Enclave";
      homepage = "https://github.com/aurora-silicon/aurora-sep-userspace";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-sep-cryptenroll";
      platforms = [ "aarch64-linux" ];
    };
  };
  # Touch ID as a FIDO2/U2F security key (aurora-sep-userspace fido/).
  # modules/fido.nix runs it with aurora.fido.enable; off by default.
  aurora-fido = let
    # jeepney: the per-user agent's D-Bus front-end (vault = user).
    py = final.python3.withPackages (ps: [ ps.cryptography ps.jeepney ]);
    notificationPath = final.lib.makeBinPath [ final.util-linux final.libnotify final.glib.bin ];
  in final.stdenv.mkDerivation {
    pname = "aurora-fido";
    version = pins.aurora-fido.version;
    src = source "aurora-fido";
    sourceRoot = "${pins.aurora-fido.archive_root}/fido";
    nativeBuildInputs = [ final.pkg-config final.makeWrapper py ];
    buildInputs = [ final.json_c ];
    makeFlags = [
      "PREFIX=${placeholder "out"}"
      "LIBEXECDIR=${placeholder "out"}/libexec/aurora-fido"
      "SYSCONFDIR=${placeholder "out"}/etc"
      "PYTHON=${py.interpreter}"
    ];
    # Unit tests: software stand-ins, no root, no hardware.
    doCheck = true;
    checkTarget = "check";
    postPatch = ''
      # The notifier sanitizes PATH before dropping into the user's session.
      substituteInPlace aurora_fido/touchid.py \
        --replace-fail '"PATH": "/usr/bin:/bin"' '"PATH": "${notificationPath}"'
    '';
    postInstall = ''
      for f in $out/bin/aurora-fido $out/libexec/aurora-fido/aurora-fidod \
               $out/libexec/aurora-fido/aurora-passkeyd; do
        substituteInPlace $f --replace-fail "#!/usr/bin/python3 -I" "#!${py.interpreter} -I"
      done
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      runHook preInstallCheck
      ${py.interpreter} - "$out" <<'PY'
      import os
      import subprocess
      import sys

      sys.path.insert(0, os.path.join(sys.argv[1], "lib/aurora-fido"))
      from aurora_fido.touchid import Notifier

      # Exercise the sanitized subprocess environment, not the build's PATH.
      env = Notifier()._env(os.getuid())
      for helper in ("setpriv", "notify-send", "gdbus"):
          subprocess.run(
              [helper, "--help"],
              env=env,
              check=True,
              stdout=subprocess.DEVNULL,
          )
      PY
      runHook postInstallCheck
    '';
    passthru.commit = pins.aurora-fido.commit;
    meta = {
      description = "Touch ID as a FIDO2/U2F security key (opt in)";
      homepage = "https://github.com/aurora-silicon/aurora-sep-userspace";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-fido";
      platforms = [ "aarch64-linux" ];
    };
  };
  # AirDrop over the Wi-Fi firmware's own AWDL (awdl0): the omdrop-awdl
  # helpers and the omdrop-plugin receiver. The kernel's brcmfmac already has
  # the AWDL interface (aurora-silicon/linux#24, #183, #213). Same contents and
  # patches as fedora-aurora's and alarm-aurora's omdrop-awdl; modules/awdl.nix
  # installs it with aurora.awdl.enable, off by default.
  omdrop-awdl = let
    py = final.python3.withPackages (ps: [ ps.ifaddr ps.libarchive-c ps.pillow ps.dbus-python ps.pygobject3 ps.zeroconf ]);
    plugin = let pin = pins.omdrop-awdl.extra_sources.omdrop-plugin; in final.fetchurl {
      name = "omdrop-plugin-${pin.commit}.tar.gz";
      url = pin.source_url;
      inherit (pin) sha256;
    };
    runtimePath = final.lib.makeBinPath [ py final.bash final.coreutils final.iproute2 final.iputils
      final.iw final.openssl final.procps final.util-linux final.gawk final.gnugrep final.gnused
      final.networkmanager final.systemd final.kmod final.findutils ];
  in final.stdenvNoCC.mkDerivation {
    pname = "omdrop-awdl";
    version = pins.omdrop-awdl.version;
    src = source "omdrop-awdl";
    sourceRoot = pins.omdrop-awdl.archive_root;
    patches = [
      # awdl-up: accept NetworkManager's per-network cloned MAC once connected.
      (stableFile ./patches/omdrop-awdl-0.10.5-stable-cloned-mac.patch)
      # AWDL windows follow the Wi-Fi link's 5 GHz channel, as macOS schedules them.
      (stableFile ./patches/omdrop-awdl-0.10.5-follow-infra-channel.patch)
      # Set AWDL's 5 GHz social channel (default 149), or macOS will not route to us.
      (stableFile ./patches/omdrop-awdl-0.10.5-5ghz-social-channel.patch)
    ];
    nativeBuildInputs = [ final.makeWrapper py ];
    postUnpack = ''
      tar -xzf ${plugin} -C "$NIX_BUILD_TOP"
    '';
    dontBuild = true;
    installPhase = ''
      runHook preInstall
      lib=$out/libexec/omdrop
      install -d $lib/radio
      for f in userspace/*; do
        [ -f "$f" ] || continue
        install -m 755 "$f" $lib/
      done
      chmod 644 $lib/*_*.py $lib/*.sh
      install -m 755 userspace/radio/* $lib/radio/
      install -Dm644 packaging/awdl0.service $out/lib/systemd/system/awdl0.service
      install -Dm644 packaging/awdl-warmup.service $out/lib/systemd/system/awdl-warmup.service
      install -Dm755 packaging/omdrop-awdl-sleep $out/lib/systemd/system-sleep/omdrop-awdl
      install -Dm644 packaging/org.omarchy.omdrop.policy $out/share/polkit-1/actions/org.omarchy.omdrop.policy
      install -Dm644 README.md $out/share/doc/omdrop-awdl/README.md
      r=$NIX_BUILD_TOP/${pins.omdrop-awdl.extra_sources.omdrop-plugin.archive_root}
      v=$out/share/omdrop/receiver
      for f in airdrop-serve.py contacts.py debugdump.py identity.py lifecycle.py safeplist.py; do
        install -Dm644 $r/bin/$f $v/bin/$f
      done
      chmod 755 $v/bin/airdrop-serve.py
      install -Dm644 -t $v/bin/apple-ca $r/bin/apple-ca/*.pem
      # Apple's public root, which airdrop-serve.py loads at start (Contacts Only checks).
      install -Dm644 $r/share/certs/apple_root_ca.pem $v/share/certs/apple_root_ca.pem
      install -Dm644 $r/README.md $v/README.md
      install -Dm644 $r/share/airdrop-receiver.service $out/lib/systemd/user/airdrop-receiver.service
      # The receiver writes its identity into ~/.omdrop, which ProtectHome=read-only
      # keeps it from creating, so create both writable paths before the sandbox.
      sed -i -e "s#@PLUGIN_DIR@#$v#g" -e "s#/usr/bin/python3#${py.interpreter}#g" \
        -e '0,/^ExecStartPre=/s##ExecStartPre=+${final.coreutils}/bin/mkdir -p -m 0700 %h/.omdrop\nExecStartPre=+${final.coreutils}/bin/mkdir -p %h/Downloads\n&#' \
        $out/lib/systemd/user/airdrop-receiver.service
      # Store paths in place of the FHS ones; /usr/lib/omdrop-core is another package.
      find $lib $out/lib/systemd $out/share/polkit-1 -type f -exec \
        sed -i -E "s#/usr/lib/omdrop([/\"<' ]|\$)#$lib\1#g" {} +
      sed -i -e "s#/usr/bin/timeout #${final.coreutils}/bin/timeout #" $out/lib/systemd/system/awdl0.service
      runHook postInstall
    '';
    postFixup = ''
      patchShebangs $out/libexec/omdrop $out/share/omdrop $out/lib/systemd/system-sleep
      for f in $out/libexec/omdrop/awdl-up $out/libexec/omdrop/awdl-warmup $out/libexec/omdrop/omdrop-discoverable \
               $out/libexec/omdrop/send-to-peer $out/lib/systemd/system-sleep/omdrop-awdl; do
        wrapProgram $f --prefix PATH : ${runtimePath}
      done
    '';
    doInstallCheck = true;
    installCheckPhase = ''
      grep -q stable-ssid $out/libexec/omdrop/.awdl-up-wrapped
      grep -q '^follow_infra()' $out/libexec/omdrop/.awdl-up-wrapped
      grep -q awdl_osoc_chan $out/libexec/omdrop/omdrop-broadcom.sh
      test -s $out/share/omdrop/receiver/share/certs/apple_root_ca.pem
      if grep -rIl '/usr/lib/omdrop[/" ]' $out/libexec $out/lib $out/share/polkit-1; then exit 1; fi
      if grep -q '@PLUGIN_DIR@' $out/lib/systemd/user/airdrop-receiver.service; then exit 1; fi
      ${py.interpreter} -c 'import sys; sys.path.insert(0, "'$out'/libexec/omdrop"); import awdl_plist, awdl_identity'
    '';
    passthru.commit = pins.omdrop-awdl.commit;
    meta = {
      description = "AirDrop over firmware-native AWDL on Apple Silicon Macs (opt in)";
      homepage = "https://github.com/netmojo-systems/omdrop-awdl";
      license = with final.lib.licenses; [ gpl2Only mit ];
      platforms = [ "aarch64-linux" ];
    };
  };
  # Inspects the Linux side of the SEP and xART state and starts Touch ID over
  # (aurora-xart reset-touchid). modules/sep.nix installs it.
  aurora-xart = final.stdenvNoCC.mkDerivation {
    pname = "aurora-xart";
    version = pins.aurora-xart.version;
    src = source "aurora-xart";
    nativeBuildInputs = [ final.python3 ];
    dontBuild = true;
    doCheck = true;
    checkPhase = ''
      runHook preCheck
      make check PYTHON=${final.python3.interpreter}
      runHook postCheck
    '';
    installPhase = ''
      runHook preInstall
      make install DESTDIR=$out PREFIX=
      substituteInPlace $out/bin/aurora-xart \
        --replace-fail "#!/usr/bin/python3 -I" "#!${final.python3.interpreter} -I"
      runHook postInstall
    '';
    passthru.commit = pins.aurora-xart.commit;
    meta = {
      description = "Inspect and manage the Linux side of the Secure Enclave and xART state";
      homepage = "https://github.com/aurora-silicon/aurora-xart";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-xart";
      platforms = [ "aarch64-linux" ];
    };
  };
  # Trial-then-commit Stage 2 updates (modules/installed.nix): fedora-aurora's
  # updater logic with its NixOS adapter.
  aurora-stage2 = final.callPackage ./stage2/package.nix { };
  # APFS inspection (apfuse) and boot-stub upgrade tools (aurora-stub,
  # aurora-upgrade, aurora-esp-check, Recovery shell helpers).
  aurora-stub-tools = let
    installerPin = pins.aurora-stub-tools.extra_sources.aurora-installer;
    installerSrc = final.fetchurl {
      name = "aurora-installer-${installerPin.commit}.tar.gz";
      url = installerPin.source_url;
      hash = installerPin.nix_hash;
    };
    runtimePath = final.lib.makeBinPath [
      final.util-linux
      final.curl
      final.aurora-bless
      final.aurora-nvram
      final.cryptsetup
      final.e2fsprogs
      final.openssl
      final.systemd
      final.coreutils
      final.bash
      final.zstd
    ];
  in rustPackage "aurora-stub-tools" ./locks/aurora-stub-tools.Cargo.lock {
    cargoBuildFlags = [ "-p" "aurora-stub" "-p" "apfuse-cli" ];
    cargoTestFlags = [ "-p" "apfuse-cli" ];
    nativeBuildInputs = [ final.python3 final.makeWrapper final.zstd ];
    # Bind trust roots, OpenSSL, and Nix store normalized file mode (0444)
    # immutably at compile time; never read trust roots from caller env.
    preBuild = ''
      substituteInPlace crates/aurora-stub/src/stage1_catalog.rs \
        --replace-fail 'Path::new("/usr/share/aurora-stub/keys/stage1-metadata")' \
          "Path::new(\"$out/share/aurora-stub/keys/stage1-metadata\")"
      grep -Fq "Path::new(\"$out/share/aurora-stub/keys/stage1-metadata\")" crates/aurora-stub/src/stage1_catalog.rs
      substituteInPlace crates/aurora-stub/src/stage1_catalog/hybrid.rs \
        --replace-fail 'Command::new("/usr/bin/openssl")' \
          'Command::new("${final.lib.getExe final.openssl}")' \
        --replace-fail 'meta.mode() & 0o7777 != 0o644' \
          'meta.mode() & 0o7777 != 0o444'
    '';
    postCheck = ''
      cargo test --locked -p aurora-stub -- stage1_catalog::
      installer="$NIX_BUILD_TOP/aurora-installer-src"
      mkdir -p "$installer"
      tar -xzf ${installerSrc} -C "$installer" --strip-components=1
      substituteInPlace "$installer/tests/test_stage1_owner_enrol.py" \
        --replace-fail '#!/usr/bin/env python3' '#!${final.python3.interpreter}'
      make -C "$installer/tools/upgrade" check PYTHON=${final.python3.interpreter}
    '';
    postInstall = ''
      unit="$out/lib/systemd/system/aurora-stub-finish.service"
      install -Dm0644 crates/aurora-stub/systemd/aurora-stub-finish.service "$unit"
      substituteInPlace "$unit" --replace-fail /usr/bin/aurora-stub "$out/bin/aurora-stub"
      printf 'enable aurora-stub-finish.service\n' > "$NIX_BUILD_TOP/85-aurora-upgrade.preset"
      install -Dm0644 "$NIX_BUILD_TOP/85-aurora-upgrade.preset" "$out/lib/systemd/system-preset/85-aurora-upgrade.preset"
      install -Dm0444 \
        crates/aurora-stub/data/stage1-metadata/root-ed25519.der \
        crates/aurora-stub/data/stage1-metadata/root-mldsa87.der \
        crates/aurora-stub/data/stage1-metadata/root-pins.sha384 \
        crates/aurora-stub/data/stage1-metadata/beta.pub \
        crates/aurora-stub/data/stage1-metadata/beta-mldsa65.der \
        crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.txt \
        crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.root-ed25519.sig \
        crates/aurora-stub/data/stage1-metadata/beta-subkey-cert.root-mldsa87.sig \
        crates/aurora-stub/data/stage1-metadata/revoked-subkeys.txt \
        crates/aurora-stub/data/stage1-metadata/revoked-subkeys.root-ed25519.sig \
        crates/aurora-stub/data/stage1-metadata/revoked-subkeys.root-mldsa87.sig \
        -t "$out/share/aurora-stub/keys/stage1-metadata"
      installer="$NIX_BUILD_TOP/aurora-installer-src"
      if [ ! -d "$installer" ]; then
        mkdir -p "$installer"
        tar -xzf ${installerSrc} -C "$installer" --strip-components=1
      fi
      make -C "$installer/tools/upgrade" install DESTDIR="$out" PREFIX=""
      substituteInPlace "$out/bin/aurora-upgrade" \
        --replace-fail "#!/usr/bin/env python3" "#!${final.python3.interpreter}"
      substituteInPlace "$out/bin/aurora-esp-check" \
        --replace-fail "#!/usr/bin/env python3" "#!${final.python3.interpreter}"
      install -Dm0644 \
        LICENSES/MIT.txt \
        LICENSES/GPL-2.0.txt \
        LICENSES/BSD-3-Clause-lzfse.txt \
        LICENSES/Unicode-3.0.txt \
        -t "$out/share/licenses/aurora-stub-tools"
      install -Dm0644 "$installer/tools/upgrade/README.md" "$out/share/doc/aurora-stub-tools/README.aurora-upgrade.md"
      install -Dm0644 docs/upgrade-stub.md "$out/share/doc/aurora-stub-tools/upgrade-stub.md"
    '';
    postFixup = ''
      # Recovery helpers execute inside macOS 1TR where /nix/store does not exist;
      # restore plain #!/bin/sh after fixupPhase patchShebangs and verify byte equality.
      installer="$NIX_BUILD_TOP/aurora-installer-src"
      for name in aurora-stage1-enrol.sh aurora-auth-pty.sh; do
        helper="$out/lib/aurora/$name"
        sed -i '1s|^#!.*|#!/bin/sh|' "$helper"
        cmp "$installer/tools/upgrade/$name" "$helper"
      done
      # Suffix runtime dependencies so explicit caller PATH overrides win while
      # absolute-path invocations with minimal PATH resolve all sibling and system tools.
      wrapProgram "$out/bin/aurora-upgrade" --suffix PATH : "$out/bin:${runtimePath}"
      wrapProgram "$out/bin/aurora-stub" --suffix PATH : "$out/bin:${runtimePath}"
      # Consumer checks. Every one fails the build with a message: nothing
      # relies on errexit seeing through "&&" lists or "!" negations.
      fail() { echo "aurora-stub-tools: $*" >&2; exit 1; }
      # Run a packaged program with a minimal PATH, so the wrapper has to
      # supply every tool it needs. $1 is the exit status the program must
      # return, $2 a fixed string its output must contain, the rest the
      # command. aurora-stub and apfuse print their usage and exit 2 for
      # --help (Error::Usage, then usage()); the Python tools exit 0.
      probe() {
        want=$1; banner=$2; shift 2
        [ -x "$1" ] || fail "$1 is missing or not executable"
        rc=0
        output=$(env -i PATH=/nonexistent "$@" 2>&1) || rc=$?
        [ "$rc" -eq "$want" ] || fail "$* exited $rc, expected $want: $output"
        case "$output" in
          *"$banner"*) ;;
          *) fail "$* did not print \"$banner\": $output" ;;
        esac
      }
      probe 0 "usage: aurora-upgrade" "$out/bin/aurora-upgrade" --help
      probe 0 "usage:" "$out/bin/aurora-esp-check" --help
      probe 2 "usage: aurora-stub <command>" "$out/bin/aurora-stub" --help
      probe 2 "usage: apfuse <command>" "$out/bin/apfuse" --help
      # The trust files: the eleven public files, each a regular file with
      # mode 0444 (fixupPhase adds u+w to 0644 before postFixup; verify no
      # execute or group/other write bits were set and restore 0444 so Nix
      # canonicalizes every store file to exact 0444).
      keydir="$out/share/aurora-stub/keys/stage1-metadata"
      count=0
      for keyfile in "$keydir"/*; do
        if [ ! -f "$keyfile" ]; then fail "$keyfile is not a regular file"; fi
        if [ -L "$keyfile" ]; then fail "$keyfile is a symlink"; fi
        mode=$(stat -c '%a' "$keyfile")
        case "$mode" in
          444|644) ;;
          *) fail "$keyfile has mode $mode, expected 444 or 644" ;;
        esac
        chmod 0444 "$keyfile"
        mode=$(stat -c '%a' "$keyfile")
        if [ "$mode" != 444 ]; then fail "$keyfile has mode $mode after chmod, expected 444"; fi
        count=$((count + 1))
      done
      if [ "$count" -ne 11 ]; then fail "expected 11 trust files in $keydir, found $count"; fi
      # The compiled helper names store paths, not the FHS ones.
      stub="$out/bin/.aurora-stub-wrapped"
      if grep -qa "/usr/share/aurora-stub/keys/stage1-metadata" "$stub"; then
        fail "aurora-stub still names the FHS trust directory"
      fi
      if grep -qa "/usr/bin/openssl" "$stub"; then
        fail "aurora-stub still names /usr/bin/openssl"
      fi
      if ! grep -qa "$keydir" "$stub"; then
        fail "aurora-stub does not name the store trust directory $keydir"
      fi
      if ! grep -qa "${final.lib.getExe final.openssl}" "$stub"; then
        fail "aurora-stub does not name ${final.lib.getExe final.openssl}"
      fi
    '';
    passthru = {
      commit = pins.aurora-stub-tools.commit;
      installerCommit = installerPin.commit;
    };
    meta = {
      description = "Aurora Silicon APFS and boot-stub upgrade tools";
      homepage = "https://github.com/aurora-silicon/apfs";
      license = with final.lib.licenses; [ mit gpl2Only ];
      mainProgram = "aurora-stub";
      platforms = [ "aarch64-linux" ];
    };
  };
  aurora-bless = rustPackage "aurora-bless" ./locks/aurora-bless.Cargo.lock {
    cargoBuildFlags = [ "-p" "aurora-bless" ];
    cargoTestFlags = [ "-p" "aurora-bless" "-p" "apple-nvram" "-p" "aurora-nvram" ];
  };
  # NVRAM reader/writer from the aurora-bless workspace; parses the NVRAM v3
  # stores of current Macs. asahi-nvram stays as a name for old scripts.
  aurora-nvram = rustPackage "aurora-bless" ./locks/aurora-bless.Cargo.lock {
    pname = "aurora-nvram";
    cargoBuildFlags = [ "-p" "aurora-nvram" ];
    cargoTestFlags = [ "-p" "aurora-nvram" ];
    postInstall = ''
      ln -s aurora-nvram $out/bin/asahi-nvram
      install -Dm644 aurora-nvram/README.md NEO.md -t $out/share/doc/aurora-nvram
      install -Dm644 LICENSE $out/share/licenses/aurora-nvram/LICENSE
    '';
    passthru.commit = pins.aurora-bless.commit;
    meta = {
      description = "Read and write NVRAM variables on Apple Silicon Macs";
      homepage = "https://github.com/aurora-silicon/aurora-bless";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-nvram";
      platforms = [ "aarch64-linux" ];
    };
  };
  # Bluetooth pairings made in macOS, copied into BlueZ's storage
  # (modules/btsync.nix), from the aurora-bless workspace.
  aurora-btsync = rustPackage "aurora-bless" ./locks/aurora-bless.Cargo.lock {
    pname = "aurora-btsync";
    nativeBuildInputs = [ final.pkg-config ];
    buildInputs = [ final.dbus ];
    cargoBuildFlags = [ "-p" "aurora-btsync" ];
    cargoTestFlags = [ "-p" "aurora-btsync" ];
    postInstall = ''
      ln -s aurora-btsync $out/bin/asahi-btsync
      unit=$out/lib/systemd/system/aurora-btsync.service
      install -Dm644 aurora-btsync/etc/systemd/system/aurora-btsync.service $unit
      substituteInPlace $unit --replace-fail /usr/bin/aurora-btsync $out/bin/aurora-btsync
      resolve=$out/lib/systemd/system/aurora-btsync-resolve.service
      install -Dm644 aurora-btsync/etc/systemd/system/aurora-btsync-resolve.service $resolve
      substituteInPlace $resolve --replace-fail /usr/bin/aurora-btsync $out/bin/aurora-btsync
      connect=$out/lib/systemd/system/aurora-btsync-connect.service
      install -Dm644 aurora-btsync/etc/systemd/system/aurora-btsync-connect.service $connect
      substituteInPlace $connect --replace-fail /usr/bin/aurora-btsync $out/bin/aurora-btsync
      ln -s aurora-btsync.service $out/lib/systemd/system/asahi-btsync.service
      install -Dm644 aurora-btsync/etc/udev/rules.d/96-aurora-btsync.rules $out/lib/udev/rules.d/96-aurora-btsync.rules
      install -Dm644 aurora-btsync/README.md -t $out/share/doc/aurora-btsync
      install -Dm644 LICENSE $out/share/licenses/aurora-btsync/LICENSE
    '';
    passthru.commit = pins.aurora-bless.commit;
    meta = {
      description = "Use the Bluetooth pairings made in macOS on Linux";
      homepage = "https://github.com/aurora-silicon/aurora-bless";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-btsync";
      platforms = [ "aarch64-linux" ];
    };
  };
  # Wi-Fi networks saved in macOS, added to NetworkManager
  # (modules/wifisync.nix), from the aurora-bless workspace.
  aurora-wifisync = rustPackage "aurora-bless" ./locks/aurora-bless.Cargo.lock {
    pname = "aurora-wifisync";
    nativeBuildInputs = [ final.pkg-config ];
    buildInputs = [ final.dbus ];
    cargoBuildFlags = [ "-p" "aurora-wifisync" ];
    cargoTestFlags = [ "-p" "aurora-wifisync" ];
    postInstall = ''
      unit=$out/lib/systemd/system/aurora-wifisync.service
      install -Dm644 aurora-wifisync/etc/systemd/system/aurora-wifisync.service $unit
      substituteInPlace $unit --replace-fail /usr/bin/aurora-wifisync $out/bin/aurora-wifisync
      install -Dm644 aurora-wifisync/etc/udev/rules.d/96-aurora-wifisync.rules $out/lib/udev/rules.d/96-aurora-wifisync.rules
      install -Dm644 aurora-wifisync/README.md -t $out/share/doc/aurora-wifisync
      install -Dm644 LICENSE $out/share/licenses/aurora-wifisync/LICENSE
    '';
    passthru.commit = pins.aurora-bless.commit;
    meta = {
      description = "Join the Wi-Fi networks saved in macOS on Linux";
      homepage = "https://github.com/aurora-silicon/aurora-bless";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-wifisync";
      platforms = [ "aarch64-linux" ];
    };
  };
  # The built-in panel's brightness shared with the boot loader through NVRAM
  # backlight-nits (modules/panel-nits.nix), from the aurora-bless workspace.
  aurora-panel-nits = rustPackage "aurora-bless" ./locks/aurora-bless.Cargo.lock {
    pname = "aurora-panel-nits";
    cargoBuildFlags = [ "-p" "aurora-panel-nits" ];
    cargoTestFlags = [ "-p" "aurora-panel-nits" ];
    postInstall = ''
      dropin="$out/lib/systemd/system/systemd-backlight@backlight:apple-panel-bl.service.d"
      install -Dm644 aurora-panel-nits/systemd/aurora-panel-nits.service $out/lib/systemd/system/aurora-panel-nits.service
      install -Dm644 aurora-panel-nits/systemd/50-aurora-panel-nits.conf "$dropin/50-aurora-panel-nits.conf"
      install -Dm644 aurora-panel-nits/systemd/90-aurora-panel-nits.rules $out/lib/udev/rules.d/90-aurora-panel-nits.rules
      substituteInPlace $out/lib/systemd/system/aurora-panel-nits.service "$dropin/50-aurora-panel-nits.conf" \
        --replace-fail /usr/bin/aurora-panel-nits $out/bin/aurora-panel-nits
    '';
    passthru.commit = pins.aurora-bless.commit;
    meta = {
      description = "Built-in panel brightness shared with the boot loader through NVRAM";
      homepage = "https://github.com/aurora-silicon/aurora-bless";
      license = final.lib.licenses.mit;
      mainProgram = "aurora-panel-nits";
      platforms = [ "aarch64-linux" ];
    };
  };
} // graphicsPackages "mesa-aurora" final.aurora-rusticl
