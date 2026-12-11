#!/usr/bin/env bash
# Install the Stage 2 on this Mac's ESP the way update-m1n1 does on ALARM and
# Fedora: only when it changes, and as a trial when Stage 1 can run one.
# Every Mac uses the combined m1n1/boot.bin until aura has no monitor. Then a
# Mac that boots a Mach-O Stage 1 uses m1n1/boot-ctxr.bin with only its board's
# device trees, and its m1n1/boot.bin is never touched. Stage 1 is never
# written. This script refuses (leaving the ESP as it was) when the input does
# not match its recorded digest or the ESP is not the mounted FAT partition this
# Mac booted from. A Mach-O Mac whose board has no file in this build only gets
# a warning.
#
# The write itself is aurora-stage2 install (stage2/nixos_stage2.py, the
# fedora-aurora updater's trial logic): with aura Stage 1 1.0.0b4 or later it
# arms <name>.next as a one-shot aura-try trial that aurora-stage2-commit makes
# live after a good boot; otherwise it replaces the file and keeps the previous
# one as .old. Either way it first refuses device trees whose DT ABI generation
# a configuration GRUB lists cannot boot.
#
#   install-stage2.sh [--boot-file boot.bin|boot-ctxr.bin] STAGE2_DIR ESP_MOUNTPOINT [TOPLEVEL]
#
# --boot-file (aurora.stage2.bootFile) names the m1n1/ file the enrolled Stage 1
# loads when it is not the packaged one, such as an older Mach-O install that
# still loads boot.bin. The board's image is the same either way. boot-ctxr.bin
# needs a CTXR selection; aurora-stage2 refuses the name unless the file exists,
# Stage 1 trials (so the previous image stays live until the trial commits) and
# this boot shows Stage 1 loaded it.
#
# STAGE2_DIR holds boot.bin and its .sha256 from the checked build, aura.bin and
# dtb-abi. With aura's monitor gone it also holds monitor-free and
# ctxr/boot-ctxr-<board>.bin with their .sha256. TOPLEVEL is the configuration
# being installed.
set -euo pipefail

refuse() {
  echo "aurora-install-stage2: $*; the ESP Stage 2 was left unchanged" >&2
  exit 1
}

boot_file=''
boot_file_given=0
while [[ ${1:-} == --* ]]; do
  case $1 in
    --boot-file)
      [[ $# -ge 2 ]] || refuse '--boot-file needs a filename'
      boot_file=$2
      boot_file_given=1
      shift 2
      ;;
    --)
      shift
      break
      ;;
    *) refuse "unknown option $1" ;;
  esac
done
# Given at all, it must name one of the two files; empty is not the default.
if ((boot_file_given)); then
  case $boot_file in
    boot.bin|boot-ctxr.bin) ;;
    *) refuse "invalid Stage 2 boot filename: '$boot_file'" ;;
  esac
fi

source_dir=${1:-}
esp=${2:-}
toplevel=${3:-}
# Where the booted Stage 2 records the partition UUID of its ESP.
device_tree_chosen=${AURORA_DEVICE_TREE_CHOSEN:-/proc/device-tree/chosen}
device_tree_esp=${AURORA_DEVICE_TREE_ESP:-}
device_tree_compatible=${AURORA_DEVICE_TREE_COMPATIBLE:-/proc/device-tree/compatible}

read_esp_value() {
  local path=$1 val=''
  [[ -f $path && -r $path ]] || return 1
  IFS= read -r -d '' val < "$path" || true
  val=${val#"${val%%[![:space:]]*}"}
  val=${val%"${val##*[![:space:]]}"}
  [[ -n $val ]] || return 1
  printf '%s\n' "${val,,}"
}

read_esp_uuid() {
  local val
  val=$(read_esp_value "$1") || return 1
  [[ $val =~ ^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$ ]] || return 1
  printf '%s\n' "$val"
}

# The board of a Mac that boots a Mach-O Stage 1, nothing on any other machine.
# The chips are the installer's: AuraStage1Format.usesMachO.
macho_board() {
  [[ -r $device_tree_compatible ]] || return 0
  local entry first=''
  while IFS= read -r -d '' entry; do
    [[ -n $first ]] || first=${entry#apple,}
    case $entry in
      apple,t81[3-9a-f]?|apple,t8[2-9a-f]??|apple,t60[4-9a-f]?|apple,t6[1-9a-f]??)
        echo "$first"
        return 0
        ;;
    esac
  done < "$device_tree_compatible"
}

[[ -n $source_dir && -n $esp ]] || refuse 'usage: install-stage2.sh STAGE2_DIR ESP_MOUNTPOINT'
board=''
if [[ -e $source_dir/monitor-free ]]; then
  board=$(macho_board)
fi
if [[ -n $board ]]; then
  source=$source_dir/ctxr/boot-ctxr-$board.bin
  name=boot-ctxr.bin
  if [[ ! -s $source || ! -f $source.sha256 ]]; then
    echo "aurora-install-stage2: warning: this build has no Stage 2 for $board, so m1n1/${boot_file:-boot-ctxr.bin} was left unchanged" >&2
    exit 0
  fi
else
  [[ $boot_file != boot-ctxr.bin ]] ||
    refuse '--boot-file boot-ctxr.bin needs a CTXR selection (an aura without the monitor on a Mach-O Mac), and this Mac has none'
  source=$source_dir/boot.bin
  name=boot.bin
  [[ -f $source && -s $source && -f $source.sha256 ]] || refuse "missing Stage 2 input $source"
fi
# The same board image, written where the enrolled Stage 1 loads it.
name=${boot_file:-$name}
expected=$(<"$source.sha256")
[[ $expected =~ ^[0-9a-f]{64}$ ]] || refuse 'invalid Stage 2 digest record'
[[ $(sha256sum "$source" | cut -d' ' -f1) == "$expected" ]] || refuse 'the Stage 2 input does not match its digest'

mountpoint -q "$esp" || refuse "$esp is not mounted"
# The last entry is the file system on top at the mount point.
[[ $(findmnt -n -o FSTYPE --mountpoint "$esp" | tail -n 1) == vfat ]] || refuse "$esp is not a FAT ESP"
device=$(findmnt -n -o SOURCE --mountpoint "$esp" | tail -n 1)
booted=''
have_dt_esp=0
if [[ -n $device_tree_esp ]]; then
  if [[ -r $device_tree_esp ]]; then
    have_dt_esp=1
    booted=$(read_esp_value "$device_tree_esp" || true)
  fi
else
  # LEGACY-ASAHI(2027-02-28): aura before the rename writes only the asahi, name.
  aurora_esp=$device_tree_chosen/aurora,efi-system-partition
  asahi_esp=$device_tree_chosen/asahi,efi-system-partition
  if [[ -r $aurora_esp || -r $asahi_esp ]]; then
    have_dt_esp=1
    booted=$(read_esp_uuid "$aurora_esp" || read_esp_uuid "$asahi_esp" || read_esp_value "$asahi_esp" || true)
  fi
fi
if (( have_dt_esp )); then
  mounted=$(lsblk -n -d -o PARTUUID "$device" | tr '[:upper:]' '[:lower:]')
  [[ -n $booted && $booted == "$mounted" ]] || refuse "$esp ($mounted) is not the ESP this Mac booted from ($booted)"
fi
[[ -d $esp/m1n1 ]] || refuse "$esp has no m1n1 directory"

export AURORA_STAGE2_DIR=$source_dir AURORA_STAGE2_SOURCE=$source AURORA_STAGE2_SHA256=$expected
export AURORA_TOPLEVEL=$toplevel AURORA_DEVICE_TREE_COMPATIBLE=$device_tree_compatible
export TARGET=$esp/m1n1/$name ESP_ROOT=$esp ESP_DEVICE=$device ESP_FSTYPE=vfat
helper_args=()
[[ -z $boot_file ]] || helper_args=(--boot-file "$boot_file")
exec "${AURORA_STAGE2_HELPER:-aurora-stage2}" "${helper_args[@]}" install
