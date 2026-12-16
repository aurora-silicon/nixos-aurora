#!/bin/sh
# Restore only the per-device search path after NixOS udev activation, and
# ensure the standard /lib/firmware fallback points to the active system
# firmware tree before udev coldplug probes PCI/USB drivers such as tg3. A
# switch must not repeat firmware extraction or probe any running device.
set -eu
parameter=${1:-/sys/module/firmware_class/parameters/path}
vendor=${2:-/run/aurora-firmware/vendorfw}
fallback=${3:-/lib/firmware}
system_firmware=${4:-/run/current-system/firmware}

if [ -d "$system_firmware" ] && [ ! -e "$fallback" ] && [ ! -L "$fallback" ]; then
  parent=${fallback%/*}
  if [ -n "$parent" ] && [ "$parent" != "$fallback" ] && [ ! -d "$parent" ]; then
    mkdir -p "$parent"
  fi
  ln -s "$system_firmware" "$fallback"
fi

# During image assembly and before the boot handoff there is no per-device
# tree. Leave NixOS's store firmware path until the runtime loader is ready.
if [ -e "$parameter" ] && [ -d "$vendor" ]; then
  printf '%s' "$vendor" > "$parameter"
fi
