# Read-only, deferrable Aurora Linux boot-stub and Stage 1/2 upgrade reminder.
# Runs in a subshell so no helper functions or variables leak into login shells.
# Silent on non-Apple hardware, when deferred, or when 27.2 + b23 S1 & S2 match.
(
  if [ "${AURORA_OFFER_FORCE:-0}" != "1" ]; then
    case "$-" in
      *i*) ;;
      *) exit 0 ;;
    esac
  fi

  state_dir="${AURORA_OFFER_STATE_DIR:-/var/lib/aurora-stub}"
  user_defer="${AURORA_OFFER_USER_DEFER:-${HOME:+$HOME/.config/aurora/offer-deferred}}"
  now=$(date +%s 2>/dev/null || echo 0)
  for dfile in "$state_dir/offer-deferred" "$user_defer"; do
    [ -n "$dfile" ] && [ -e "$dfile" ] || continue
    val=$(tr -d '\r\n' < "$dfile" 2>/dev/null || true)
    case "$val" in
      ""|deferred|forever) exit 0 ;;
      *[!0-9]*) exit 0 ;;
      *) [ "$val" -gt "$now" ] 2>/dev/null && exit 0 ;;
    esac
  done

  if [ -z "${AURORA_OFFER_CHOSEN_DIR:-}" ] \
      && [ -z "${AURORA_OFFER_STATE_DIR:-}" ] \
      && [ -z "${AURORA_OFFER_USER_DEFER:-}" ] \
      && command -v aurora-stub >/dev/null 2>&1; then
    if aurora-stub offer --quiet 2>/dev/null; then
      exit 0
    fi
  fi

  chosen="${AURORA_OFFER_CHOSEN_DIR:-/proc/device-tree/chosen}"
  read_dt() {
    for key in "$@"; do
      if [ -r "$chosen/$key" ]; then
        val=$(tr -d '\0\r\n' < "$chosen/$key" 2>/dev/null || true)
        if [ -n "$val" ]; then
          printf '%s' "$val"
          return 0
        fi
      fi
    done
    return 1
  }

  os_fw=$(read_dt "aurora,os-fw-version" "asahi,os-fw-version" "os-fw-version" || true)
  [ -n "$os_fw" ] || exit 0
  sys_fw=$(read_dt "aurora,system-fw-version" "asahi,system-fw-version" "system-fw-version" || true)
  auth_s1=$(read_dt "aura,stage1-version" || true)
  aura_s1=$(read_dt "aurora,aura-stage1-version" "aura-stage1-version" || true)
  m1n1_s1=$(read_dt "asahi,m1n1-stage1-version" "m1n1-stage1-version" || true)
  aura_s2=$(read_dt "aurora,aura-stage2-version" "aura,stage2-version" "aura-stage2-version" || true)
  m1n1_s2=$(read_dt "asahi,m1n1-stage2-version" "m1n1-stage2-version" || true)

  fw_ge() {
    a1="${1%%.*}"
    case "$1" in
      *.*) a2="${1#*.}"; a2="${a2%%.*}" ;;
      *) a2=0 ;;
    esac
    b1="${2%%.*}"
    case "$2" in
      *.*) b2="${2#*.}"; b2="${b2%%.*}" ;;
      *) b2=0 ;;
    esac
    case "$a1$a2$b1$b2" in ""|*[!0-9]*) return 1 ;; esac
    [ "$a1" -gt "$b1" ] || { [ "$a1" -eq "$b1" ] && [ "$a2" -ge "$b2" ]; }
  }

  aura_ge_b23() {
    v="$1"
    auth="$2"
    [ -n "$v" ] || return 1
    case "$v" in
      aura-*) auth=1; v="${v#aura-}" ;;
      "aura "*) auth=1; v="${v#aura }" ;;
      aura[0-9v]*) auth=1; v="${v#aura}" ;;
    esac
    v="${v#v}"
    case "$v" in
      1.0.0b[0-9]*)
        rest="${v#1.0.0b}"
        num="${rest%%[!0-9]*}"
        [ -n "$num" ] && [ "$num" -ge 23 ]
        return $?
        ;;
      1.0.0|1.0.0-rc[0-9]*|1.0.0-g*|1.0.0-[0-9]*-g*|1.0.0-dirty)
        return 0
        ;;
      1.0.[1-9]*|1.[1-9]*|[2-9].*)
        [ "$auth" = "1" ]
        return $?
        ;;
      *) return 1 ;;
    esac
  }

  is_nixos=0
  if [ -r /etc/os-release ] && grep -q '^ID=nixos$' /etc/os-release 2>/dev/null; then
    is_nixos=1
  fi

  if ! fw_ge "$os_fw" "27.2"; then
    if [ -n "$sys_fw" ] && ! fw_ge "$sys_fw" "27.2"; then
      printf '\nAurora Linux boot upgrade to macOS 27.2 + Aura v1.0.0b23 (beta pair) needs macOS system firmware 27.2+ (currently %s).\n' "$sys_fw"
      printf 'Update macOS first, then run: sudo aurora-stub upgrade-stub --version beta\n'
      printf 'Using --version beta keeps your configured channel unchanged; Stage 2 may arm independently on regular updates.\n'
      printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
      exit 0
    fi
    printf '\nAurora Linux boot upgrade available (macOS %s -> 27.2 + Aura v1.0.0b23 beta Stage 1 & Stage 2).\n' "$os_fw"
    printf 'This one-shot upgrade updates your boot stub firmware and Stage 1 in a single Recovery visit.\n'
    printf 'Nothing runs automatically; using --version beta keeps your configured channel unchanged, and Stage 2 may arm independently on regular updates. When ready, run:\n  sudo aurora-stub upgrade-stub --version beta\n'
    printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
    exit 0
  fi

  s1_shown="${auth_s1:-${aura_s1:-${m1n1_s1:-unknown}}}"
  if [ -n "$auth_s1" ]; then
    s1_ok=0; aura_ge_b23 "$auth_s1" 1 && s1_ok=1
  elif [ -n "$aura_s1" ]; then
    s1_ok=0; aura_ge_b23 "$aura_s1" 0 && s1_ok=1
  elif [ -n "$m1n1_s1" ]; then
    s1_ok=0; aura_ge_b23 "$m1n1_s1" 0 && s1_ok=1
  else
    s1_ok=0
  fi

  if [ "$s1_ok" -ne 1 ]; then
    printf '\nAurora Linux Stage 1 upgrade available (%s -> Aura v1.0.0b23 beta Stage 1 & Stage 2; stub firmware %s).\n' "$s1_shown" "$os_fw"
    printf 'Nothing runs automatically; using --version beta keeps your configured channel unchanged, and Stage 2 may arm independently on regular updates. When ready, run:\n  sudo aurora-stub upgrade-aura --version beta\n'
    printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
    exit 0
  fi

  s2_shown="${aura_s2:-$m1n1_s2}"
  if [ -z "$s2_shown" ]; then
    printf '\nAurora Linux Stage 2 version is unavailable (Stage 1 is %s; expected Aura v1.0.0b23 beta pair).\n' "$s1_shown"
    printf 'The running Stage 2 version cannot be determined from device tree. Inspect your boot configuration.\n'
    printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
    exit 0
  fi

  if [ -n "$aura_s2" ]; then
    s2_ok=0; aura_ge_b23 "$aura_s2" 1 && s2_ok=1
  else
    s2_ok=0; aura_ge_b23 "$m1n1_s2" 0 && s2_ok=1
  fi

  if [ "$s2_ok" -ne 1 ]; then
    printf '\nAurora Linux Stage 2 update needed (Stage 1 is %s, Stage 2 is %s — expected Aura v1.0.0b23 beta pair).\n' "$s1_shown" "$s2_shown"
    if [ "$is_nixos" -eq 1 ]; then
      printf 'On managed systems run sudo aurora-update, or update your custom flake input before switching (a plain switch can reuse the old lock).\n'
      printf 'Only restart if the updater confirms it armed a next-boot trial; let any running trial finish and check journalctl -u aurora-stage2-commit.service.\n'
    else
      printf 'update-aura refreshes Stage 2 from installed packages; make sure updated boot packages are installed before running it.\n'
      printf 'Only restart after the updater confirms it armed a next-boot trial; let any running trial finish and check journalctl -u aurora-stage2-commit.service.\n'
    fi
    printf 'To defer this reminder: mkdir -p ~/.config/aurora && touch ~/.config/aurora/offer-deferred\n\n'
    exit 0
  fi
)
