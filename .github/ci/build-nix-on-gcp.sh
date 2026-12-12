#!/usr/bin/env bash
set -euo pipefail

package=${1:?package required}
case "$package" in
  aura|docker|fex|firefox|fprintd|kernel|kernel-edge|kwin|lavapipe|lavapipe-edge|libfprint|libva-v4l2-request-avd|mesa|mesa-edge|mutter|pipewire|plymouth|rusticl|rusticl-edge) ;;
  *) exit 2 ;;
esac

disk=/var/lib/aurora-ci
mountpoint -q "$disk"
test "$(uname -m)" = aarch64
test "$(nproc)" = 32
test "$(podman info --format '{{.Host.Security.Rootless}}')" = true

# Multi-arch manifest list digest for docker.io/nixos/nix (linux/arm64: 2fbc8fac...).
digest=746280551ddc1c72177d1a597c05eacac86dfaa18d5d649bf86411278bcd5470
image="docker.io/nixos/nix@sha256:$digest"

nix_root="$disk/toolchains/nix-store"
nix_cache="$disk/toolchains/nix-cache"
mkdir -p "$nix_cache"

nix_config=$'experimental-features = nix-command flakes\nextra-substituters = https://aurorasilicon.org/nixos-aurora/cache\nextra-trusted-public-keys = aurora-nixos-1:ZxmPNEWsrzgXai+W+dlTE8cachb1xaatfXKK8X8go14='

# Several runner jobs can share this VM's persistent Nix store. Builds hold
# the store lock shared. Seeding and garbage collection take it exclusively:
# Nix names temporary GC roots by PID, and every container reuses the same
# PIDs, so a collection beside another job's build could delete its inputs.
exec 9>"$disk/toolchains/.nix-store.lock"
stale_store() {
  [[ ! -f "$nix_root/.image-digest" || "$(cat "$nix_root/.image-digest")" != "$digest" || ! -f "$nix_root/var/nix/db/db.sqlite" ]]
}
low_space() {
  (( $(df --output=avail -B1 "$disk/toolchains" | tail -1) < 64424509440 ))
}
if stale_store; then
  if ! flock -x -w 3600 9; then
    echo 'Other jobs held the shared Nix store for an hour; it was not reseeded.' >&2
    exit 1
  fi
  if stale_store; then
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
fi
if low_space && flock -x -w 1800 9 && low_space; then
  podman run --rm --pull=missing --security-opt=no-new-privileges \
    --http-proxy=false --platform linux/arm64 \
    -v "$nix_root:/nix" -e "NIX_CONFIG=$nix_config" \
    "$image" nix store gc --max 42949672960
fi
# Converts an exclusive lock, or waits for another job's seeding or collection.
flock -s 9

build_tmp=$(mktemp -d "$disk/toolchains/nixos-build.XXXXXX")
chmod 1777 "$build_tmp"
cleanup() {
  podman unshare rm -rf "$build_tmp" 2>/dev/null || rm -rf "$build_tmp"
}
trap cleanup EXIT

rm -rf build.json closure.json cache

podman run --rm --pull=missing --security-opt=no-new-privileges \
  --http-proxy=false --platform linux/arm64 \
  -v "$PWD:/src" -w /src \
  -v "$nix_root:/nix" \
  -v "$nix_cache:/root/.cache/nix" \
  -v "$build_tmp:/tmp" \
  -e "PACKAGE=$package" \
  -e "EXPORT_CACHE=${EXPORT_CACHE:-1}" \
  -e "NIX_CONFIG=$nix_config" \
  "$image" bash -euo pipefail -c '
    git config --global --add safe.directory /src
    nix shell --inputs-from . nixpkgs#python3 nixpkgs#jq -c bash -euo pipefail -c '\''
      python3 scripts/prefetch-sources.py "$PACKAGE"
      printf "Building NixOS package %s with 32 cores\n" "$PACKAGE"
      nix build --no-link --max-jobs 1 --cores 32 --print-build-logs --json ".#packages.aarch64-linux.${PACKAGE}^*" > build.json
      mapfile -t outputs < <(jq -r ".[].outputs[]" build.json)
      nix path-info --json --recursive "${outputs[@]}" > closure.json
      nix store verify --recursive "${outputs[@]}"
      if [[ ${EXPORT_CACHE:-1} == 1 ]]; then
        bash scripts/export-cache "$PWD/cache" "${outputs[@]}"
        nix store verify --store "file://$PWD/cache" --all --no-trust
      fi
    '\''
  '
