#!/bin/bash
# SPDX-License-Identifier: MIT
# Prioritize Apple GPU driver loading ahead of the real-root udev coldplug
# queue and wait (bounded) for its DRM render node before a graphical display
# manager starts a compositor.
set -euo pipefail
shopt -s nullglob

sysfs=${AURORA_GPU_SYSFS:-/sys}
dev_root=${AURORA_GPU_DEV:-/dev}
cmdline=${AURORA_GPU_CMDLINE:-/proc/cmdline}
timeout_s=${AURORA_GPU_TIMEOUT:-25}
poll_s=${AURORA_GPU_POLL_INTERVAL:-0.05}
modprobe_bin=${AURORA_GPU_MODPROBE:-modprobe}
udevadm_bin=${AURORA_GPU_UDEVADM:-udevadm}

parse_centiseconds() {
  local raw=${1:-} whole=0 frac=0
  if [[ $raw =~ ^([0-9]+)(\.([0-9]+))?$ ]]; then
    whole=${BASH_REMATCH[1]}
    frac=${BASH_REMATCH[3]:-0}
    frac="${frac}00"
    frac=${frac:0:2}
    printf '%d\n' $(( 10#$whole * 100 + 10#$frac ))
    return 0
  fi
  return 1
}

now_centiseconds() {
  local up_s up_cs _
  IFS='. ' read -r up_s up_cs _ < /proc/uptime
  up_cs="${up_cs}00"
  up_cs=${up_cs:0:2}
  printf '%d\n' $(( 10#$up_s * 100 + 10#$up_cs ))
}

collect_blacklist() {
  local key name _ word list item
  local -a words=() items=()
  if command -v "$modprobe_bin" >/dev/null 2>&1; then
    while read -r key name _; do
      [[ $key == blacklist && -n $name ]] && printf '%s\n' "${name//-/_}"
    done < <("$modprobe_bin" -c 2>/dev/null || true)
  fi
  if [[ -r $cmdline ]]; then
    read -r -a words < "$cmdline" || true
    for word in "${words[@]}"; do
      case "$word" in
        modprobe.blacklist=*|rd.driver.blacklist=*|module_blacklist=*)
          list=${word#*=}
          [[ -n $list ]] || continue
          IFS=',' read -r -a items <<< "$list"
          for item in "${items[@]}"; do
            [[ -n $item ]] && printf '%s\n' "${item//-/_}"
          done
          ;;
      esac
    done
  fi
}

find_render_node() {
  local dev r
  for dev in "$@"; do
    for r in "$dev"/drm/renderD*; do
      [[ -e $r ]] || continue
      printf '%s\n' "${r##*/}"
      return 0
    done
  done
  return 1
}

# Only wait when an enabled Apple GPU platform device exists in sysfs.
# Disabled DT nodes (status = "disabled") and non-Apple hosts / VMs have no
# matching platform device and return immediately.
gpu_devs=()
gpu_aliases=()
for dev in "$sysfs"/bus/platform/devices/*; do
  [[ -r $dev/modalias ]] || continue
  IFS= read -r alias < "$dev/modalias" || continue
  case "$alias" in
    *Capple,agx-*|*Cgpu,t6050|*Cgpu,t6050C*)
      gpu_devs+=("$dev")
      gpu_aliases+=("$alias")
      ;;
  esac
done

(( ${#gpu_devs[@]} > 0 )) || exit 0

blacklist=" $(collect_blacklist | tr '\n' ' ') "

eligible_devs=()
for i in "${!gpu_devs[@]}"; do
  dev=${gpu_devs[$i]}
  alias=${gpu_aliases[$i]}
  if [[ -e $dev/driver ]]; then
    eligible_devs+=("$dev")
    continue
  fi
  resolved=()
  if command -v "$modprobe_bin" >/dev/null 2>&1; then
    while IFS= read -r mod; do
      [[ -n $mod ]] && resolved+=("${mod//-/_}")
    done < <("$modprobe_bin" -R "$alias" 2>/dev/null || true)
  fi
  if (( ${#resolved[@]} > 0 )); then
    any_allowed=0
    for mod in "${resolved[@]}"; do
      if [[ $blacklist != *" $mod "* ]]; then
        any_allowed=1
        break
      fi
    done
    if (( ! any_allowed )); then
      continue
    fi
    eligible_devs+=("$dev")
    # Load the GPU driver directly instead of waiting behind the real-root
    # systemd-udev-trigger coldplug queue.
    "$modprobe_bin" -b "$alias" >/dev/null 2>&1 &
  else
    # Built-in GPU driver (or environment without depmod aliases): still wait.
    eligible_devs+=("$dev")
  fi
done

(( ${#eligible_devs[@]} > 0 )) || exit 0

if ! timeout_cs=$(parse_centiseconds "$timeout_s"); then
  timeout_s=25
  timeout_cs=2500
fi

start_cs=$(now_centiseconds)
deadline_cs=$(( start_cs + timeout_cs ))

while :; do
  if render_name=$(find_render_node "${eligible_devs[@]}"); then
    now_cs=$(now_centiseconds)
    rem_cs=$(( deadline_cs - now_cs ))
    rem_s=$(( (rem_cs + 99) / 100 ))
    (( rem_s >= 1 )) || rem_s=1
    if command -v "$udevadm_bin" >/dev/null 2>&1; then
      if "$udevadm_bin" wait --timeout="$rem_s" "$dev_root/dri/$render_name" 2>/dev/null; then
        exit 0
      fi
    fi
    if [[ -e $dev_root/dri/$render_name ]]; then
      exit 0
    fi
  fi

  now_cs=$(now_centiseconds)
  if (( now_cs >= deadline_cs )); then
    printf 'aurora-gpu-ready: timed out after %ss waiting for Apple GPU render node; continuing boot\n' "$timeout_s" >&2
    exit 0
  fi
  sleep "$poll_s"
done
