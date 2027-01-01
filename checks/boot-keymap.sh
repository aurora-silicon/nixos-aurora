# boot-keymap.sh AURORA-FIRSTBOOT AURORA-INITRD-ROOT
# The keyboard of the disk password prompt, for each system in the boot menu, after
# the owner declares a layout. Runs both programs on temporary files; only
# loadkeys is a stand-in, because a build has no console.
set -euo pipefail
firstboot=$1 initrd_root=$2
t=$(mktemp -d)
trap 'rm -rf "$t"' EXIT
mkdir -p "$t/boot/omarchy" "$t/run" "$t/state"
touch "$t/NIXOS"
printf '%s\n' format=1 root_uuid=11111111-2222-4333-8444-555555555555 \
  boot_uuid=66666666-7777-4888-9999-aaaaaaaaaaaa root_subvolume=root > "$t/image-layout"
echo phase=configured > "$t/boot/omarchy/encrypt.state"
printf '#!%s\nfor note; do :; done\ncp "$note" "%s/loaded"\n' "$BASH" "$t" > "$t/loadkeys"
chmod +x "$t/loadkeys"
failed=0

sync_keymap() { # what aurora-initrd-keymap.service runs after a keyboard change
  env AURORA_BOOT_DIR="$t/boot" AURORA_RUN_DIR="$t/run" AURORA_FIRSTBOOT_STATE="$t/state" \
    AURORA_NIXOS_MARKER="$t/NIXOS" AURORA_DEBIAN_MARKER="$t/none" AURORA_X11_KEYBOARD_CONF="$t/none" \
    AURORA_VCONSOLE_CONF="$t/chosen" AURORA_DECLARED_KEYBOARD="$t/declared" \
    "$BASH" "$firstboot" --sync-initrd-keymap
}
prompt() { # WANTED KEYMAP DECLARED-IN-INITRD WHAT
  local got=own
  rm -f "$t/loaded" "$t/initrd-declared"
  echo "KEYMAP=$2" > "$t/initrd-vconsole"
  [[ $3 == no ]] || echo layout=x > "$t/initrd-declared"
  AURORA_IMAGE_LAYOUT=$t/image-layout AURORA_VCONSOLE_CONF=$t/initrd-vconsole \
    AURORA_DECLARED_KEYBOARD=$t/initrd-declared AURORA_LOADKEYS=$t/loadkeys \
    "$BASH" -c 'source "$1"; BOOT_MNT=$2; aurora_load_boot_keymap' _ "$initrd_root" "$t/boot" >/dev/null
  if [[ -f $t/loaded ]]; then
    # Key 21 is y on a US keyboard and z on a German one.
    if grep -qE '^keycode +21 = \+?(z|U\+007a)( |$)' "$t/loaded"; then got=german; else got=other; fi
  fi
  if [[ $got == "$1" ]]; then echo "ok: $4: $got"; else echo "FAILED: $4: $got, expected $1"; failed=1; fi
}

echo XKBLAYOUT=de > "$t/chosen"
sync_keymap
prompt german us no "German chosen in the first setup"
printf 'layout=de\nvariant=\n' > "$t/declared"
sync_keymap
prompt german us no "German declared, a system from before (older one, or the default after a test)"
prompt own /nix/store/x-xkb-console-keymap yes "German declared, the new system"
prompt own us yes "declared with a US console"
rm "$t/declared"
sync_keymap
prompt german us no "the declaration is gone again"
echo XKBLAYOUT=us > "$t/chosen"
sync_keymap
prompt own us no "US chosen later"
exit "$failed"
