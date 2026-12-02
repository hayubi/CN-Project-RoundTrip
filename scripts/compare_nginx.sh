#!/usr/bin/env bash
# compare_nginx.sh - optional advanced feature: compare our socket server with Nginx.
#
# Our server  : 10.0.3.10:8080  (src/server.py)
# Nginx       : 10.0.3.10:8081  (same www/ folder, ETag + Last-Modified on, keep-alive on)
#
# For every RTT and run it measures, against BOTH servers:
#   page load time  - non-persistent and persistent (src/loader.py)
#   requests/second - persistent, 10 clients (src/bench.py)
#
# Output: results/nginx_compare.jsonl, results/nginx_bench.jsonl
# Then:   python3 analysis/compare_nginx.py
#
# Usage:  sudo ./scripts/compare_nginx.sh            (RTT 20 100 200, 3 runs)
#         sudo RTTS="100" RUNS=1 ./scripts/compare_nginx.sh   (quick test)
set -uo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PY=$(command -v python3)
RTTS="${RTTS:-20 100 200}"
RUNS="${RUNS:-3}"
BENCH_S="${BENCH_S:-5}"
NO_NETEM="${NO_NETEM:-0}"

[ "$(id -u)" -eq 0 ] || { echo "run with sudo"; exit 1; }
command -v nginx >/dev/null || { echo "nginx missing: sudo apt install -y nginx"; exit 1; }
ip netns list | grep -qw server || { echo "topology is not up: sudo ./scripts/topology.sh up"; exit 1; }

mkdir -p results/logs
CONF=/tmp/cs3001-nginx.conf
cat > "$CONF" <<EOF
worker_processes 2;
pid /tmp/cs3001-nginx.pid;
error_log /tmp/cs3001-nginx-error.log;
events { worker_connections 1024; }
http {
    include /etc/nginx/mime.types;
    access_log off;
    sendfile on;
    tcp_nodelay on;
    keepalive_timeout 15;
    keepalive_requests 1000;
    server {
        listen 10.0.3.10:8081;
        root $ROOT/www;
        add_header Cache-Control "no-cache";
    }
}
EOF

stop_all() {
  for p in $(ip netns pids server); do kill "$p" 2>/dev/null; done
  sleep 0.5
  for p in $(ip netns pids server); do kill -9 "$p" 2>/dev/null; done
}
trap 'stop_all; [ "$NO_NETEM" = 1 ] || ./scripts/netem.sh clear >/dev/null' EXIT

# www must be readable by nginx's worker user
chmod o+x "$HOME" "$ROOT" 2>/dev/null; chmod -R o+rX "$ROOT/www"
"$PY" src/make_site.py --out www >/dev/null

stop_all
ip netns exec server "$PY" src/server.py --host 10.0.3.10 --port 8080 --root www --quiet \
   --log results/logs/compare_server.log </dev/null >/dev/null 2>&1 &
ip netns exec server nginx -c "$CONF" || { echo "nginx failed to start, see /tmp/cs3001-nginx-error.log"; exit 1; }
sleep 1
for port in 8080 8081; do
  code=$(ip netns exec client curl -s --noproxy '*' -o /dev/null -w '%{http_code}' http://10.0.3.10:$port/index.html)
  [ "$code" = 200 ] || { echo "server on port $port did not answer (got $code)"; exit 1; }
done
echo "our server :8080 and nginx :8081 are up"
ip netns exec client curl -s --noproxy '*' -I http://10.0.3.10:8081/index.html | grep -iE "^(server|etag|last-modified|connection)"

STAMP=$(date +%Y%m%d-%H%M%S)
for f in results/nginx_compare.jsonl results/nginx_bench.jsonl; do [ -f "$f" ] && mv "$f" "$f.bak-$STAMP"; done

for rtt in $RTTS; do
  [ "$NO_NETEM" = 1 ] || ./scripts/netem.sh set "$rtt" >/dev/null
  sleep 0.5
  echo; echo "=== RTT $rtt ms ==="
  for run in $(seq 1 "$RUNS"); do
    for port in 8080 8081; do
      name=$([ $port = 8080 ] && echo ours || echo nginx)
      for mode in nonpersistent persistent; do
        ip netns exec client "$PY" src/loader.py --url http://10.0.3.10:$port/index.html --mode $mode \
          --tag rtt_ms=$rtt --tag run=$run --tag server=$name --out results/nginx_compare.jsonl 2>/dev/null \
          | "$PY" -c "import sys,json; r=json.loads(sys.stdin.readline()); print(f'  rtt={$rtt:>3} run=$run {\"$name\":<6} {\"$mode\":<14} {r[\"page_load_ms\"]:>9.1f} ms  conns={r[\"tcp_connections\"]}')"
      done
      ip netns exec client "$PY" src/bench.py --url http://10.0.3.10:$port/images/img01.png --mode persistent \
        -c 10 -d "$BENCH_S" --tag rtt_ms=$rtt --tag run=$run --tag server=$name --out results/nginx_bench.jsonl \
        | "$PY" -c "import sys,json; r=json.loads(sys.stdin.readline()); print(f'  rtt={$rtt:>3} run=$run {\"$name\":<6} bench          {r[\"req_per_s\"]:>9.1f} req/s  errors={r[\"errors\"]}')"
    done
  done
done

# no-delay throughput test: shows raw server speed (CPU), where Python vs C differs most
[ "$NO_NETEM" = 1 ] || ./scripts/netem.sh clear >/dev/null
echo; echo "=== no added delay (raw server speed) ==="
for run in $(seq 1 "$RUNS"); do
  for port in 8080 8081; do
    name=$([ $port = 8080 ] && echo ours || echo nginx)
    ip netns exec client "$PY" src/bench.py --url http://10.0.3.10:$port/images/img01.png --mode persistent \
      -c 10 -d "$BENCH_S" --tag rtt_ms=0 --tag run=$run --tag server=$name --out results/nginx_bench.jsonl \
      | "$PY" -c "import sys,json; r=json.loads(sys.stdin.readline()); print(f'  rtt=  0 run=$run {\"$name\":<6} bench          {r[\"req_per_s\"]:>9.1f} req/s  errors={r[\"errors\"]}')"
  done
done

echo; echo "done. next: python3 analysis/compare_nginx.py"
