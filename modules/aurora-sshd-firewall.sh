#!/bin/bash
# Open or close NixOS firewall rules for OpenSSH while sshd.service is active.
# Invoked by aurora-sshd-firewall.service and firewall reload hooks so SSH ports
# stay closed until sshd is started.
set -euo pipefail
export PATH="${AURORA_SSHD_FIREWALL_PATH:-/usr/sbin:/usr/bin}"

backend=""
if [ "${1:-}" = "--backend" ] && [ $# -ge 2 ]; then
	backend=$2
	shift 2
fi

action=${1:-}
if [ -z "$action" ]; then
	echo "usage: aurora-sshd-firewall [--backend iptables|nftables|firewalld] <open|close|sync> <port>..." >&2
	exit 2
fi
shift

if [ $# -eq 0 ]; then
	exit 0
fi

for port in "$@"; do
	case $port in
	''|*[!0-9]*)
		echo "aurora-sshd-firewall: invalid port: $port" >&2
		exit 2
		;;
	esac
	if [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
		echo "aurora-sshd-firewall: invalid port: $port" >&2
		exit 2
	fi
done

if [ "$action" = "sync" ]; then
	if systemctl is-active --quiet sshd.service 2>/dev/null; then
		action="open"
	else
		exit 0
	fi
fi

if [ "$action" != "open" ] && [ "$action" != "close" ]; then
	echo "aurora-sshd-firewall: unknown action: $action" >&2
	exit 2
fi

if [ -z "$backend" ]; then
	if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
		backend="firewalld"
	elif command -v nft >/dev/null 2>&1 && nft list set inet nixos-fw temp-ports >/dev/null 2>&1; then
		backend="nftables"
	elif command -v iptables >/dev/null 2>&1; then
		backend="iptables"
	else
		exit 0
	fi
fi

iptables_apply() {
	local ipt=$1 port=$2
	command -v "$ipt" >/dev/null 2>&1 || return 0
	"$ipt" -w -nL nixos-fw >/dev/null 2>&1 || return 0
	if [ "$action" = "open" ]; then
		if ! "$ipt" -w -C nixos-fw -p tcp --dport "$port" -j nixos-fw-accept 2>/dev/null; then
			"$ipt" -w -I nixos-fw -p tcp --dport "$port" -j nixos-fw-accept
		fi
	else
		while "$ipt" -w -D nixos-fw -p tcp --dport "$port" -j nixos-fw-accept 2>/dev/null; do
			:
		done
	fi
}

nftables_apply() {
	local port=$1
	command -v nft >/dev/null 2>&1 || return 0
	nft list set inet nixos-fw temp-ports >/dev/null 2>&1 || return 0
	if [ "$action" = "open" ]; then
		nft add element inet nixos-fw temp-ports "{ tcp . $port }"
	else
		nft delete element inet nixos-fw temp-ports "{ tcp . $port }" 2>/dev/null || true
	fi
}

firewalld_apply() {
	local port=$1
	command -v firewall-cmd >/dev/null 2>&1 || return 0
	firewall-cmd --state >/dev/null 2>&1 || return 0
	if [ "$action" = "open" ]; then
		firewall-cmd --quiet --add-port="${port}/tcp"
	else
		firewall-cmd --quiet --remove-port="${port}/tcp" 2>/dev/null || true
	fi
}

case $backend in
iptables)
	for port in "$@"; do
		iptables_apply iptables "$port"
		iptables_apply ip6tables "$port"
	done
	;;
nftables)
	for port in "$@"; do
		nftables_apply "$port"
	done
	;;
firewalld)
	for port in "$@"; do
		firewalld_apply "$port"
	done
	;;
*)
	echo "aurora-sshd-firewall: unknown backend: $backend" >&2
	exit 2
	;;
esac
