#!/usr/bin/env bash
set -euo pipefail

desktop=${1:?desktop required}
case "$desktop" in
  minimal|kde|gnome) ;;
  *) exit 2 ;;
esac

disk=/var/lib/aurora-ci
mountpoint -q "$disk"
test -w "$disk"
test "$(uname -m)" = aarch64
test "$(nproc)" = 32
test "$(podman info --format '{{.Host.Security.Rootless}}')" = true
test -n "${GH_TOKEN:-}"

# Multi-arch manifest list digest for docker.io/nixos/nix (linux/arm64: 2fbc8fac...).
digest=746280551ddc1c72177d1a597c05eacac86dfaa18d5d649bf86411278bcd5470
image="docker.io/nixos/nix@sha256:$digest"

nix_root="$disk/toolchains/nix-store"
nix_cache="$disk/toolchains/nix-cache"
mkdir -p "$disk/toolchains" "$disk/tmp" "$nix_cache"

# Serialize one-time seeding of the persistent Nix store from the pinned image.
exec 9>"$disk/toolchains/.nix-store.lock"
flock -x 9
if [[ ! -f "$nix_root/.image-digest" || "$(cat "$nix_root/.image-digest")" != "$digest" || ! -f "$nix_root/var/nix/db/db.sqlite" ]]; then
  if [[ -e "$nix_root" ]]; then
    podman unshare rm -rf "$nix_root"
  fi
  mkdir -p "$nix_root"
  podman run --rm --pull=missing --security-opt=no-new-privileges \
    --http-proxy=false --platform linux/arm64 \
    -v "$nix_root:/persist-nix" \
    "$image" sh -eu -c 'cp -a /nix/. /persist-nix/'
  printf '%s\n' "$digest" > "$nix_root/.image-digest"
fi
flock -u 9
exec 9>&-

build_tmp=$(mktemp -d "$disk/tmp/nixos-image-closures.XXXXXX")
chmod 1777 "$build_tmp"
cleanup() {
  podman unshare rm -rf "$build_tmp" 2>/dev/null || rm -rf "$build_tmp"
}
trap cleanup EXIT

rm -rf build-import.json closure-manifest.json closure-cache system installer aura grub result-stage2

nix_config=$'experimental-features = nix-command flakes\nextra-substituters = https://aurorasilicon.org/nixos-aurora/cache\nextra-trusted-public-keys = aurora-nixos-1:ZxmPNEWsrzgXai+W+dlTE8cachb1xaatfXKK8X8go14='

podman run --rm --pull=missing --security-opt=no-new-privileges \
  --http-proxy=false --platform linux/arm64 \
  -v "$PWD:/src" -w /src \
  -v "$nix_root:/nix" \
  -v "$nix_cache:/root/.cache/nix" \
  -v "$build_tmp:/tmp" \
  -e "DESKTOP=$desktop" \
  -e "GH_TOKEN=$GH_TOKEN" \
  -e "NIX_CONFIG=$nix_config" \
  "$image" bash -euo pipefail -c '
    git config --global --add safe.directory /src
    avail=$(df --output=avail -B1 /nix | tail -1)
    if (( avail < 32212254720 )); then
      nix store gc --max-freed 21474836480
    fi
    nix shell --inputs-from . nixpkgs#python3 nixpkgs#jq nixpkgs#gh -c bash -euo pipefail -c '\''
      python3 scripts/import-build-cache.py --output build-import.json \
        --packages fex-mesa flatpak-gl kernel mesa audio ucm aura avd-fw alsa-utils graphics lavapipe rusticl
      python3 scripts/prefetch-sources.py --jobs 8
      printf "Building NixOS %s image closures with 32 cores (max-jobs=4, cores=8)\n" "$DESKTOP"
      nix build --cores 8 --max-jobs 4 --print-build-logs --out-link system ".#nixosConfigurations.aurora-$DESKTOP.config.system.build.toplevel"
      nix build --cores 8 --max-jobs 4 --out-link installer ".#nixosConfigurations.aurora-$DESKTOP.config.system.build.nixos-install"
      nix build --cores 8 --max-jobs 4 --out-link aura .#aura
      nix build --cores 8 --max-jobs 4 --out-link grub ".#nixosConfigurations.aurora-$DESKTOP.pkgs.grub2_efi"
      nix build --cores 8 --max-jobs 4 --print-build-logs --out-link result-stage2 .#checks.aarch64-linux.stage2
      python3 scripts/verify-image-closure.py --proof build-import.json ./system ./installer ./aura ./grub ./result-stage2
      python3 scripts/dbus-service-names.py ./system
      # Run all checks that do not require uid-range (flatpak-sandbox runs in the hosted assembly job).
      mapfile -t checks < <(nix eval --json .#checks.aarch64-linux --apply "c: builtins.filter (n: n != \"flatpak-sandbox\") (builtins.attrNames c)" | jq -r ".[] | \".#checks.aarch64-linux.\" + .")
      nix build --no-link --max-jobs 4 --cores 8 --print-build-logs "${checks[@]}"
      python3 scripts/image_closures.py export \
        --desktop "$DESKTOP" \
        --proof build-import.json \
        --cache-dir "$PWD/closure-cache" \
        --manifest "$PWD/closure-manifest.json" \
        --system ./system \
        --installer ./installer \
        --aura ./aura \
        --grub ./grub \
        --stage2 ./result-stage2
    '\''
  '
