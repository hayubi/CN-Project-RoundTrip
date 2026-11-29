#!/usr/bin/env bash
# netem.sh - set the RTT (and optionally rate/loss) of the R1<->R2 link.
#
# Half the RTT is added on each direction (R1 eth2 egress and R2 eth0 egress),
# so a packet crossing the link and its reply together see the full RTT.
#
# Usage:
#   sudo ./scripts/netem.sh set 100              # 100 ms RTT
#   sudo ./scripts/netem.sh set 100 10mbit       # + 10 Mbit/s rate limit
#   sudo ./scripts/netem.sh set 100 0 2%         # + 2% loss each way (rate 0 = unlimited)
#   sudo ./scripts/netem.sh clear | show
set -euo pipefail

apply() {   # apply <ns> <dev> <one-way-ms> <rate> <loss>
  local args="delay ${3}ms"
  [ "$4" != "0" ] && args="$args rate $4"
  [ "$5" != "0" ] && args="$args loss $5"
  ip netns exec "$1" tc qdisc replace dev "$2" root netem $args
}

case "${1:-}" in
  set)
    rtt="${2:?RTT in ms}"; rate="${3:-0}"; loss="${4:-0}"
    half=$(python3 -c "print(${rtt}/2)")
    apply r1 eth2 "$half" "$rate" "$loss"
    apply r2 eth0 "$half" "$rate" "$loss"
    echo "R1<->R2: RTT ${rtt} ms (${half} ms each way), rate=${rate}, loss=${loss}"
    ;;
  clear)
    ip netns exec r1 tc qdisc del dev eth2 root 2>/dev/null || true
    ip netns exec r2 tc qdisc del dev eth0 root 2>/dev/null || true
    echo "R1<->R2: impairments cleared"
    ;;
  show)
    echo "r1 eth2:"; ip netns exec r1 tc qdisc show dev eth2
    echo "r2 eth0:"; ip netns exec r2 tc qdisc show dev eth0
    ;;
  *) echo "usage: $0 set <rtt_ms> [rate] [loss] | clear | show"; exit 1 ;;
esac
