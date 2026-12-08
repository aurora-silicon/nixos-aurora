{ pkgs, nixpkgs, makeSystem }:
let
  inherit (nixpkgs) lib;
  kde = (makeSystem "kde").config;
  gnome = (makeSystem "gnome").config;
  minimal = (makeSystem "minimal").config;
  off = ((makeSystem "kde").extendModules {
    modules = [ { aurora.cec.enable = false; } ];
  }).config;
  watch = kde.systemd.services."aurora-cec@";
  sleep = kde.systemd.services.aurora-cec-sleep;
  package = pkgs.aurora-cec;
  fakeCecCtl = pkgs.writeShellScript "fake-cec-ctl" ''
    for arg in "$@"; do
      case "$arg" in
        -x) echo "1.0.0.0"; exit 0 ;;
        -l) echo "4"; exit 0 ;;
        --give-system-audio-mode-status) echo "sys-aud-status: off"; exit 0 ;;
        --give-device-power-status) echo "pwr-state: on (0x00)"; exit 0 ;;
      esac
    done
    exit 0
  '';
in assert lib.assertMsg (lib.all (c: c.aurora.cec.enable
       && lib.elem package c.environment.systemPackages
       && lib.elem package c.services.udev.packages
       && (c.systemd.services ? "aurora-cec@")
       && (c.systemd.services ? aurora-cec-sleep)
       && c.systemd.units."aurora-cec-sleep.service".enable
       && c.systemd.services.aurora-cec-sleep.wantedBy == [ "sleep.target" ]) [ kde gnome minimal ])
     "aurora-cec must be enabled with its udev rule and units across all profiles";
   assert lib.assertMsg (!off.aurora.cec.enable
       && !(lib.elem package off.environment.systemPackages)
       && !(lib.elem package off.services.udev.packages)
       && !(off.systemd.services ? "aurora-cec@")
       && !(off.systemd.services ? aurora-cec-sleep))
     "aurora.cec.enable = false must omit the package, udev rule, and units";
   assert lib.assertMsg (watch.bindsTo == [ "dev-%i.device" ]
       && watch.after == [ "dev-%i.device" ]
       && watch.serviceConfig.ExecStart == "${package}/bin/aurora-cec watch %I"
       && watch.serviceConfig.Type == "simple"
       && watch.serviceConfig.Restart == "on-failure")
     "aurora-cec@ must match the upstream watcher unit";
   assert lib.assertMsg (sleep.before == [ "sleep.target" ]
       && sleep.unitConfig.ConditionPathExistsGlob == "/dev/cec*"
       && sleep.unitConfig.StopWhenUnneeded
       && sleep.serviceConfig.ExecStart == "${package}/bin/aurora-cec suspend"
       && sleep.serviceConfig.ExecStop == "${kde.systemd.package}/bin/systemctl --no-block restart aurora-cec@*.service"
       && sleep.serviceConfig.RemainAfterExit)
     "aurora-cec-sleep must match the upstream sleep hook unit";
   pkgs.runCommand "aurora-cec-check" { } ''
     watch_unit=${kde.systemd.units."aurora-cec@.service".unit}/aurora-cec@.service
     sleep_unit=${kde.systemd.units."aurora-cec-sleep.service".unit}/aurora-cec-sleep.service
     rules=${package}/lib/udev/rules.d/70-aurora-cec.rules

     test -x ${package}/bin/aurora-cec
     test -f ${package}/share/doc/aurora-cec/README.md
     test ! -e ${package}/lib/systemd

     grep -Fx 'BindsTo=dev-%i.device' "$watch_unit"
     grep -Fx 'ExecStart=${package}/bin/aurora-cec watch %I' "$watch_unit"
     grep -Fx 'ConditionPathExistsGlob=/dev/cec*' "$sleep_unit"
     grep -Fx 'Before=sleep.target' "$sleep_unit"
     grep -Fx 'StopWhenUnneeded=true' "$sleep_unit"
     grep -Fx 'ExecStart=${package}/bin/aurora-cec suspend' "$sleep_unit"
     grep -Fx 'ExecStop=${kde.systemd.package}/bin/systemctl --no-block restart aurora-cec@*.service' "$sleep_unit"

     grep -Fq 'DRIVERS=="apple-dcp"' "$rules"
     grep -Fq 'TAG+="uaccess"' "$rules"
     grep -Fq 'ENV{SYSTEMD_WANTS}+="aurora-cec@%k.service"' "$rules"

     # Exercise the wrapped CLI against a fake apple-dcp sysfs and stand-in cec-ctl.
     work=$(mktemp -d)
     mkdir -p "$work/sys/devices/platform/dcp/cec0" \
              "$work/sys/bus/cec/devices" \
              "$work/sys/bus/platform/drivers/apple-dcp" \
              "$work/dev"
     ln -s ../../../devices/platform/dcp/cec0 "$work/sys/bus/cec/devices/cec0"
     ln -s ../../../bus/platform/drivers/apple-dcp "$work/sys/devices/platform/dcp/driver"
     touch "$work/dev/cec0"

     status_out=$(AURORA_CEC_SYSFS="$work/sys" AURORA_CEC_DEV="$work/dev" AURORA_CEC_CTL="${fakeCecCtl}" \
       ${package}/bin/aurora-cec status)
     printf '%s\n' "$status_out" | grep -Fx 'cec0: PA=1.0.0.0 LA=4 tv_power=on (0x00) audio_la=0'

     # Mixed Apple DCP cec0 + USB cec1: default selection must still pick cec0
     # while explicit USB selection stays rejected.
     mkdir -p "$work/sys/devices/platform/usb/cec1" \
              "$work/sys/bus/platform/drivers/pulse8-cec"
     ln -s ../../../devices/platform/usb/cec1 "$work/sys/bus/cec/devices/cec1"
     ln -s ../../../bus/platform/drivers/pulse8-cec "$work/sys/devices/platform/usb/driver"
     touch "$work/dev/cec1"

     mixed_out=$(AURORA_CEC_SYSFS="$work/sys" AURORA_CEC_DEV="$work/dev" AURORA_CEC_CTL="${fakeCecCtl}" \
       ${package}/bin/aurora-cec status)
     printf '%s\n' "$mixed_out" | grep -Fx 'cec0: PA=1.0.0.0 LA=4 tv_power=on (0x00) audio_la=0'
     if AURORA_CEC_SYSFS="$work/sys" AURORA_CEC_DEV="$work/dev" AURORA_CEC_CTL="${fakeCecCtl}" \
       ${package}/bin/aurora-cec status cec1 2>/dev/null; then
       echo "expected explicit USB cec1 selection to fail" >&2
       exit 1
     fi
     touch "$out"
   ''
