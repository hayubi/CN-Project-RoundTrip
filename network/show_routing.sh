#!/usr/bin/env bash
# show_routing.sh - CLO-3 evidence: routing tables of both routers (and hosts),
# a traceroute across the topology, and ping RTTs. Output is printed and saved
# to evidence/routing_and_traceroute.txt
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p evidence
out=evidence/routing_and_traceroute.txt
{
  echo "# Generated $(date '+%Y-%m-%d %H:%M:%S')"
  for n in r1 r2 client proxy server; do
    echo; echo "===== routing table: $n ====="
    ip -n "$n" route show
  done
  echo; echo "===== interfaces ====="
  for n in client proxy server r1 r2; do ip -n "$n" -br addr | grep -v '^lo' | sed "s/^/$n  /"; done
  echo; echo "===== netem on the R1-R2 link ====="
  ip netns exec r1 tc qdisc show dev eth2; ip netns exec r2 tc qdisc show dev eth0
  echo; echo "===== traceroute client -> server (10.0.3.10) ====="
  ip netns exec client traceroute -n -q 3 -w 2 10.0.3.10
  echo; echo "===== traceroute client -> proxy (10.0.2.10) ====="
  ip netns exec client traceroute -n -q 3 -w 2 10.0.2.10
  echo; echo "===== traceroute proxy -> server ====="
  ip netns exec proxy traceroute -n -q 3 -w 2 10.0.3.10
  echo; echo "===== ping client -> server ====="
  ip netns exec client ping -c 5 -i 0.2 10.0.3.10 | tail -2
  echo; echo "===== ping client -> proxy ====="
  ip netns exec client ping -c 5 -i 0.2 10.0.2.10 | tail -2
} 2>&1 | tee "$out"
echo; echo "saved to $out"
