#!/usr/bin/env bash
# pi.sh — find and SSH to the Raspberry Pi, even when its IP changes.
#
#   ./pi.sh                 interactive session (auto-reconnects if the link drops)
#   ./pi.sh <command...>    run a command on the Pi and exit
#   ./pi.sh --find          print the Pi's current IP and exit
#   ./pi.sh --check <ip>    is <ip> the Pi? (compares its SSH host key)
#   ./pi.sh --refresh-known [CARD_ROOT]
#                           re-learn the host keys (after a reflash); CARD_ROOT
#                           is a mounted SD card, e.g. /run/media/$USER/rootfs
#
# Discovery: cached last IP -> rpi.local (mDNS) -> parallel sweep of the local
# /24s. Hosts are identified by the Pi's SSH host key, not by IP or MAC, so a
# new DHCP lease is harmless.
#
# Prerequisite: the Pi's host keys in ~/.ssh/pi_known_hosts (already imported).
# Portmaster: the "Ssh" app needs LAN access, otherwise every probe and login
# fails with "No route to host" (Portmaster's REJECT, not a network fault).
#
# Env: PI_USER, PI_PORT, PI_HOST, PI_ALIAS, PI_RETRY_DELAY, PI_NO_RECONNECT=1

set -u

PI_USER=${PI_USER:-pi}
PI_PORT=${PI_PORT:-22}
PI_HOST=${PI_HOST:-rpi}
ALIAS=${PI_ALIAS:-rpi}
DELAY=${PI_RETRY_DELAY:-3}

STATE_DIR=${XDG_CACHE_HOME:-$HOME/.cache}/pi.sh
LAST_IP=$STATE_DIR/last-ip
KNOWN=$HOME/.ssh/pi_known_hosts
TRUST_NEXT=$STATE_DIR/trust-next

mkdir -p "$STATE_DIR" "$HOME/.ssh"
export PI_USER PI_PORT ALIAS KNOWN

ssh_opts=(
  -p "$PI_PORT"
  -o ConnectTimeout=4
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=3
  -o TCPKeepAlive=yes
  -o ControlMaster=auto
  -o ControlPath="$HOME/.ssh/pi-%r@%h:%p"
  -o ControlPersist=10m
)

usage() { sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; }

# Returns 0 when $1 answers with the Pi's host key. We skip authentication
# (PreferredAuthentications=none); a host-key match shows up as
# "Permission denied", a mismatch as "Host key verification failed".
probe() {
  local out
  out=$(timeout 4 ssh -p "$PI_PORT" -o ConnectTimeout=1 -o BatchMode=yes \
        -o PreferredAuthentications=none -o StrictHostKeyChecking=yes \
        -o HostKeyAlias="$ALIAS" -o UserKnownHostsFile="$KNOWN" \
        -o ControlMaster=no -o ControlPath=none -o LogLevel=ERROR \
        "$PI_USER@$1" true 2>&1)
  case $out in *"Permission denied"*) return 0 ;; esac
  return 1
}
export -f probe

# All addresses on every global IPv4 subnet of this machine.
sweep() {
  local net
  for net in $(ip -o -4 addr show scope global | awk '{print $4}' | cut -d/ -f1 |
               sed -E 's/\.[0-9]+$//' | sort -u); do
    printf '%s\n' "$net".{1..254}
  done
}

find_pi() {
  local ip tmp
  if [ -s "$LAST_IP" ]; then
    ip=$(<"$LAST_IP")
    probe "$ip" && { printf '%s\n' "$ip"; return 0; }
  fi
  ip=$(timeout 2 getent hosts "$PI_HOST.local" 2>/dev/null | awk '{print $1; exit}')
  if [ -n "$ip" ] && probe "$ip"; then printf '%s\n' "$ip"; return 0; fi

  tmp=$(mktemp)
  sweep | xargs -P 64 -n 1 bash -c 'probe "$0" && echo "$0"' >"$tmp" 2>/dev/null
  ip=$(head -n1 "$tmp" 2>/dev/null)
  rm -f "$tmp"
  if [ -n "$ip" ]; then printf '%s\n' "$ip"; return 0; fi
  return 1
}

import_keys() {  # $1 = root of a mounted SD card
  local f
  : >"$KNOWN.tmp"
  for f in "$1"/etc/ssh/ssh_host_*_key.pub; do
    [ -f "$f" ] || continue
    awk -v a="$ALIAS" '{print a, $1, $2}' "$f" >>"$KNOWN.tmp"
  done
  if [ -s "$KNOWN.tmp" ]; then
    mv "$KNOWN.tmp" "$KNOWN"
    chmod 600 "$KNOWN"
    echo "imported $(wc -l <"$KNOWN") host key(s) for alias '$ALIAS'"
  else
    rm -f "$KNOWN.tmp"
    echo "pi.sh: no host keys found under $1/etc/ssh" >&2
    return 1
  fi
}

connect() {  # $1 = ip, rest = remote command
  local ip=$1 trust=()
  shift
  if [ -f "$TRUST_NEXT" ]; then
    trust=(-o StrictHostKeyChecking=accept-new)
    rm -f "$TRUST_NEXT"
  fi
  ssh "${ssh_opts[@]}" "${trust[@]}" \
      -o HostKeyAlias="$ALIAS" -o UserKnownHostsFile="$KNOWN" \
      "$PI_USER@$ip" "$@"
}

case ${1:-} in
  -h|--help) usage; exit 0 ;;
  --find)
    ip=$(find_pi) || { echo "pi.sh: Pi not found" >&2; exit 1; }
    printf '%s\n' "$ip"; exit 0 ;;
  --check)
    [ $# -ge 2 ] || { echo "usage: pi.sh --check <ip>" >&2; exit 2; }
    if probe "$2"; then echo "$2 speaks the Pi's host key"; else echo "$2 is not the Pi"; exit 1; fi
    exit 0 ;;
  --refresh-known)
    root=${2:-${PI_CARD_ROOT:-}}
    if [ -n "$root" ]; then import_keys "$root"; exit $?; fi
    mkdir -p "$STATE_DIR"; : >"$TRUST_NEXT"
    echo "Next connection will trust and store the host key it sees."
    exit 0 ;;
esac

trap 'exit 130' INT TERM
first=1
while :; do
  if ! ip=$(find_pi); then
    echo "pi.sh: Pi not found on the LAN (retrying in ${DELAY}s, Ctrl-C stops)" >&2
    [ -n "${PI_NO_RECONNECT:-}" ] && exit 1
    sleep "$DELAY"
    continue
  fi
  printf '%s\n' "$ip" >"$LAST_IP"
  [ "$first" = 1 ] || echo "pi.sh: connected to $ip" >&2
  first=0
  connect "$ip" "$@"; rc=$?
  [ "$rc" -eq 0 ] && exit 0
  [ -n "${PI_NO_RECONNECT:-}" ] && exit "$rc"
  echo "pi.sh: session ended (ssh rc=$rc), reconnecting in ${DELAY}s..." >&2
  sleep "$DELAY"
done
