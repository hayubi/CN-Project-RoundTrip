#!/usr/bin/env bash
# topology.sh - build the CLO-3 routed baseline with Linux network namespaces.
#
#   client 10.0.1.10 --LAN-A-- R1 --10.0.12.0/30-- R2 --LAN-C-- server 10.0.3.10:8080
#                              |
#                            LAN-B
#                              |
#                     proxy 10.0.2.10:8888
#
# 2 routers, 4 subnets, static routing. Delay is added later by netem.sh on the
# R1<->R2 link only, so client->proxy is fast and anything reaching the server
# crosses the slow link.
#
# Usage: sudo ./scripts/topology.sh up | down | status
set -euo pipefail

NS=(client proxy server r1 r2)

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }; }

# link <nsA> <ifA> <nsB> <ifB>
link() {
  ip link add tmpA type veth peer name tmpB
  ip link set tmpA netns "$1"; ip link set tmpB netns "$3"
  ip -n "$1" link set tmpA name "$2"; ip -n "$3" link set tmpB name "$4"
  ip -n "$1" link set "$2" up;        ip -n "$3" link set "$4" up
}

addr() { ip -n "$1" addr add "$3" dev "$2"; }

offloads_off() {
  # so Wireshark shows correct TCP checksums instead of "maybe caused by offload"
  command -v ethtool >/dev/null || return 0
  ip netns exec "$1" ethtool -K "$2" tx off rx off tso off gso off gro off >/dev/null 2>&1 || true
}

up() {
  need_root
  for n in "${NS[@]}"; do
    ip netns add "$n"
    ip -n "$n" link set lo up
  done

  link client eth0 r1 eth0      # LAN-A 10.0.1.0/24
  link proxy  eth0 r1 eth1      # LAN-B 10.0.2.0/24
  link r1     eth2 r2 eth0      # R1-R2 10.0.12.0/30
  link server eth0 r2 eth1      # LAN-C 10.0.3.0/24

  addr client eth0 10.0.1.10/24;  addr r1 eth0 10.0.1.1/24
  addr proxy  eth0 10.0.2.10/24;  addr r1 eth1 10.0.2.1/24
  addr r1     eth2 10.0.12.1/30;  addr r2 eth0 10.0.12.2/30
  addr server eth0 10.0.3.10/24;  addr r2 eth1 10.0.3.1/24

  # hosts: default route to their router
  ip -n client route add default via 10.0.1.1
  ip -n proxy  route add default via 10.0.2.1
  ip -n server route add default via 10.0.3.1

  # routers: ip forwarding + static routes to the remote subnets
  ip netns exec r1 sysctl -qw net.ipv4.ip_forward=1
  ip netns exec r2 sysctl -qw net.ipv4.ip_forward=1
  ip -n r1 route add 10.0.3.0/24 via 10.0.12.2
  ip -n r2 route add 10.0.1.0/24 via 10.0.12.1
  ip -n r2 route add 10.0.2.0/24 via 10.0.12.1

  for pair in client:eth0 proxy:eth0 server:eth0 r1:eth0 r1:eth1 r1:eth2 r2:eth0 r2:eth1; do
    offloads_off "${pair%%:*}" "${pair##*:}"
  done
  echo "topology up. Test: sudo ip netns exec client ping -c 3 10.0.3.10"
}

down() {
  need_root
  for n in "${NS[@]}"; do ip netns del "$n" 2>/dev/null || true; done
  echo "topology removed"
}

status() {
  for n in "${NS[@]}"; do
    echo "=== $n ==="
    ip -n "$n" -br addr 2>/dev/null | grep -v '^lo' || echo "(namespace missing)"
  done
}

case "${1:-}" in
  up) up ;;
  down) down ;;
  status) status ;;
  *) echo "usage: $0 up|down|status"; exit 1 ;;
esac
