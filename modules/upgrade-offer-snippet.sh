# Read-only, deferrable Aurora Linux boot-stub upgrade reminder.
# Silent on non-Apple hardware, when deferred, or when already on 27.2 + b23.
aurora_upgrade_offer_check() {
  case "$-" in
    *i*) ;;
    *) return 0 ;;
  esac
  chosen="${AURORA_OFFER_CHOSEN_DIR:-/proc/device-tree/chosen}"
  state_dir="${AURORA_OFFER_STATE_DIR:-/var/lib/aurora-stub}"
  user_defer="${AURORA_OFFER_USER_DEFER:-${HOME:+$HOME/.config/aurora/offer-deferred}}"
  if [ -e "$state_dir/offer-deferred" ] || { [ -n "$user_defer" ] && [ -e "$user_defer" ]; }; then
    return 0
  fi
  os_fw=""
  for f in "asahi,os-fw-version" "os-fw-version"; do
    if [ -r "$chosen/$f" ]; then
      os_fw=$(tr -d '\0\r\n' < "$chosen/$f" 2>/dev/null)
      [ -n "$os_fw" ] && break
    fi
  done
  [ -n "$os_fw" ] || return 0
  sys_fw=""
  for f in "asahi,system-fw-version" "system-fw-version"; do
    if [ -r "$chosen/$f" ]; then
      sys_fw=$(tr -d '\0\r\n' < "$chosen/$f" 2>/dev/null)
      [ -n "$sys_fw" ] && break
    fi
  done
  s1_ver=""
  for f in "aurora,aura-stage1-version" "aura-stage1-version" "m1n1-stage1-version"; do
    if [ -r "$chosen/$f" ]; then
      s1_ver=$(tr -d '\0\r\n' < "$chosen/$f" 2>/dev/null)
      [ -n "$s1_ver" ] && break
    fi
  done
  # Compare dotted numeric version $1 >= $2 (major.minor).
  fw_ge() {
    a1=$(printf '%s' "$1" | cut -d. -f1); a2=$(printf '%s' "$1" | cut -d. -f2)
    b1=$(printf '%s' "$2" | cut -d. -f1); b2=$(printf '%s' "$2" | cut -d. -f2)
    [ -n "$a2" ] || a2=0; [ -n "$b2" ] || b2=0
    case "$a1$a2$b1$b2" in *[!0-9]*) return 1 ;; esac
    [ "$a1" -gt "$b1" ] || { [ "$a1" -eq "$b1" ] && [ "$a2" -ge "$b2" ]; }
  }
  if fw_ge "$os_fw" "27.2"; then
    case "$s1_ver" in
      *1.0.0b2[3-9]*|*1.0.0b[3-9][0-9]*|*1.0.0-rc*|*1.0.0|*1.[1-9]*|*[2-9].*) return 0 ;;
    esac
    printf '\nAurora Linux Stage 1 upgrade available (%s -> Aura v1.0.0b23 beta Stage 1 & Stage 2; stub firmware %s).\n' "${s1_ver:-unknown}" "$os_fw"
    printf 'Nothing runs automatically. When ready, run:\n  sudo aurora-stub upgrade-aura\n'
    printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
    return 0
  fi
  if [ -n "$sys_fw" ] && ! fw_ge "$sys_fw" "27.2"; then
    printf '\nAurora Linux boot upgrade to macOS 27.2 + Aura v1.0.0b23 (beta pair) needs macOS system firmware 27.2+ (currently %s).\n' "$sys_fw"
    printf 'Update macOS first, then run: sudo aurora-stub upgrade-stub\n\n'
    return 0
  fi
  printf '\nAurora Linux boot upgrade available (macOS %s -> 27.2 + Aura v1.0.0b23 beta Stage 1 & Stage 2).\n' "$os_fw"
  printf 'This one-shot upgrade updates your boot stub firmware and Stage 1 in a single Recovery visit.\n'
  printf 'Nothing runs automatically. When ready, run:\n  sudo aurora-stub upgrade-stub\n'
  printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
}
aurora_upgrade_offer_check
unset -f aurora_upgrade_offer_check
