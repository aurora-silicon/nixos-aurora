#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
read_esp_uuid() {
  local path=$1 val=''
  [[ -f $path && -r $path ]] || return 1
  IFS= read -r -d '' val < "$path" || true
  val=${val#"${val%%[![:space:]]*}"}
  val=${val%"${val##*[![:space:]]}"}
  [[ $val =~ ^[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}$ ]] || return 1
  printf '%s\n' "${val,,}"
}

chosen_dir=${AURORA_DEVICE_TREE_CHOSEN:-/sys/firmware/devicetree/base/chosen}
uuid=''
if [[ -n ${AURORA_EFI_PROPERTY:-} ]]; then
  if [ ! -r "$AURORA_EFI_PROPERTY" ]; then exit 0; fi
  uuid=$(read_esp_uuid "$AURORA_EFI_PROPERTY") || {
    echo 'Invalid Apple EFI partition identity' >&2; exit 1;
  }
else
  # LEGACY-ASAHI(2027-02-28): aura before the rename writes only the asahi, name.
  aurora_prop=$chosen_dir/aurora,efi-system-partition
  asahi_prop=$chosen_dir/asahi,efi-system-partition
  if ! uuid=$(read_esp_uuid "$aurora_prop"); then
    if ! uuid=$(read_esp_uuid "$asahi_prop"); then
      if [[ -r $aurora_prop || -r $asahi_prop ]]; then
        echo 'Invalid Apple EFI partition identity' >&2; exit 1
      fi
      exit 0
    fi
  fi
fi
device=${AURORA_PARTUUID_ROOT:-/dev/disk/by-partuuid}/$uuid
destination=${AURORA_FIRMWARE_DESTINATION:-/run/aurora-firmware}
complete=$destination/.vendorfw-extracted
# A signed boot binds the archive: the UKI's command line, which its
# signature covers, carries aurora.vendorfw=sha256:<digest>, or
# aurora.vendorfw=none when no archive was trusted (modules/secure-boot.nix).
# The ESP is outside that signature, so an archive that does not match is
# never used. A boot without the parameter is not signed (GRUB, image boots)
# and takes the archive as it is. A parameter with an empty value is a
# malformed one, not a missing one.
bound=
expected=
words=()
read -r -a words < "${AURORA_KERNEL_CMDLINE:-/proc/cmdline}" || true
for word in "${words[@]}"; do
  case $word in aurora.vendorfw=*) bound=1; expected=${word#aurora.vendorfw=} ;; esac
done
mkdir -p "$destination"
if [ ! -s "$destination/vendorfw/.vendorfw.manifest" ] || [ ! -f "$complete" ]; then
  # A failed initrd extraction can leave files that trigger driver probes.
  # Discard them before the retry can return with no archive on the ESP.
  rm -f "$complete"
  rm -rf -- "$destination/vendorfw"
  udevadm wait --timeout=60 "$device"
  # The installed system mounts the ESP read-write, and the kernel
  # refuses a second, read-only mount of it, so a retry there reads it
  # in place.
  esp=$(findmnt --noheadings --first-only --output TARGET --source "$device" || true)
  mounted=
  copy=$destination/.vendorfw.cpio
  trap 'rm -f "$copy"; if [ -n "$mounted" ]; then umount "$esp"; fi' EXIT
  if [ -z "$esp" ]; then
    esp=${AURORA_ESP_MOUNT:-/run/aurora-esp}
    mkdir -p "$esp"
    mount -t vfat -o ro "$device" "$esp"
    mounted=1
  fi
  archive=$esp/vendorfw/firmware.cpio
  if [ ! -s "$archive" ]; then
    # Nothing to hand off; peripherals are still admitted.
    echo '<4>Aurora: the ESP has no vendor firmware; admitting peripherals without it' >&2
    exit 0
  fi
  if [ -n "$bound" ]; then
    if [[ ! "$expected" =~ ^sha256:[0-9a-f]{64}$ ]]; then
      echo "<3>Aurora: this signed boot trusts no vendor firmware archive (aurora.vendorfw=$expected); not using the one on the ESP" >&2
      exit 1
    fi
    # Check, then extract, the same bytes: a private copy, not the ESP file
    # read a second time.
    rm -f "$copy"
    cp -- "$archive" "$copy"
    actual=$(sha256sum < "$copy")
    if [ "sha256:${actual%% *}" != "$expected" ]; then
      echo '<3>Aurora: the vendor firmware on the ESP does not match the digest in this signed boot; not using it' >&2
      exit 1
    fi
    archive=$copy
  fi
  # The archive can write its manifest before a later entry fails. Only our
  # separate marker proves that cpio finished successfully.
  (cd "$destination"; cpio --quiet --extract --unconditional --no-absolute-filenames < "$archive")
  touch "$complete"
fi
