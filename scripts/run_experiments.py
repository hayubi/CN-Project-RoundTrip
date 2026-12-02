#!/usr/bin/env python3
"""
run_experiments.py - run the full measurement matrix on the namespace topology.

For every RTT (default 20, 100, 200 ms) and every run (default 3):
  nonpersistent        HTTP/1.0, new TCP connection per object
  persistent           HTTP/1.1 keep-alive, one request at a time
  pipelined            HTTP/1.1 keep-alive, requests sent back-to-back
  proxy_cold           through the proxy with an empty cache (all MISS)
  proxy_warm           second visit, nothing changed (conditional GET -> 304)
  proxy_after_update   K objects changed on the server (304 for the rest, 200 for K)
Then, with the server sending Cache-Control: max-age=300 (fresh cache):
  proxy_fresh          second visit served from cache without contacting the server
Plus a requests/second benchmark (persistent, nonpersistent, via proxy).

Output: results/raw.jsonl, results/bench.jsonl, results/logs/*.log
Then run:  python3 analysis/analyze.py

Usage (topology must be up):  sudo python3 scripts/run_experiments.py
Quick check:                  sudo python3 scripts/run_experiments.py --rtts 20 --runs 1 --bench-duration 2
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
WWW = os.path.join(ROOT, "www")
PY = sys.executable

SERVER = "10.0.3.10:8080"
PROXY = "10.0.2.10:8888"
PAGE = f"http://{SERVER}/index.html"


def sh(cmd, check=True, capture=True):
    r = subprocess.run(cmd, shell=True, text=True, capture_output=capture)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed: {cmd}\n{r.stdout}\n{r.stderr}")
    return r.stdout if capture else ""


def ns(name, cmd, **kw):
    return sh(f"ip netns exec {name} {cmd}", **kw)


class Services:
    def __init__(self, logdir):
        self.logdir = logdir
        self.procs = []

    def start(self, max_age=0):
        self.stop()
        tag = f"maxage{max_age}"
        srv = ["ip", "netns", "exec", "server", PY, f"{SRC}/server.py", "--host", "10.0.3.10",
               "--port", "8080", "--root", WWW, "--quiet", "--max-age", str(max_age),
               "--log", f"{self.logdir}/server_{tag}.log"]
        prx = ["ip", "netns", "exec", "proxy", PY, f"{SRC}/proxy.py", "--host", "10.0.2.10",
               "--port", "8888", "--default-origin", SERVER, "--quiet",
               "--log", f"{self.logdir}/proxy_{tag}.log"]
        quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.procs = [subprocess.Popen(srv, **quiet), subprocess.Popen(prx, **quiet)]
        for _ in range(50):
            ok = subprocess.run(f"ip netns exec client curl -s --noproxy '*' -o /dev/null "
                                f"http://{SERVER}/__stats && ip netns exec client curl -s --noproxy '*' "
                                f"-o /dev/null http://{PROXY}/__proxy/stats", shell=True).returncode == 0
            if ok:
                return
            time.sleep(0.2)
        raise RuntimeError("server/proxy did not start; see results/logs")

    def stop(self):
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs = []
        # anything still running inside the server/proxy namespaces is ours: stop it
        kill_namespace_processes("server", "proxy")
        time.sleep(0.3)


def kill_namespace_processes(*names):
    for n in names:
        pids = sh(f"ip netns pids {n}", check=False).split()
        for sig in ("TERM", "KILL"):
            for pid in pids:
                subprocess.run(["kill", f"-{sig}", pid], stderr=subprocess.DEVNULL)
            if sig == "TERM" and pids:
                time.sleep(0.5)
                pids = sh(f"ip netns pids {n}", check=False).split()


def proxy_ctl(cmd):
    out = ns("client", f"curl -s --noproxy '*' http://{PROXY}/__proxy/{cmd}")
    return json.loads(out)


def set_rtt(rtt, rate, no_netem):
    if no_netem:
        return
    sh(f"bash {ROOT}/scripts/netem.sh set {rtt} {rate}")


def measured_rtt(dst="10.0.3.10"):
    out = ns("client", f"ping -c 5 -i 0.2 -q {dst}", check=False)
    m = re.search(r"= [\d.]+/([\d.]+)/", out)
    return float(m.group(1)) if m else None


def load(mode, extra_tags, out):
    proxy_arg = f"--proxy {PROXY}" if mode == "proxy" else ""
    line = ns("client", f"{PY} {SRC}/loader.py --url {PAGE} --mode {mode} {proxy_arg}")
    rec = json.loads(line.splitlines()[0])
    rec.update(extra_tags)
    with open(out, "a") as f:
        f.write(json.dumps(rec) + "\n")
    return rec


def page_scenarios(args, rtt, run, rtt_meas, raw):
    base = {"rtt_ms": rtt, "rtt_measured_ms": rtt_meas, "run": run}
    sh(f"{PY} {SRC}/make_site.py --out {WWW}")            # fresh, unmodified site
    for mode in ("nonpersistent", "persistent", "pipelined"):
        r = load(mode, {**base, "scenario": mode}, raw)
        print(f"  rtt={rtt:>3} run={run} {mode:<20} {r['page_load_ms']:>9.1f} ms  conns={r['tcp_connections']}")

    proxy_ctl("reset")
    for scenario in ("proxy_cold", "proxy_warm", "proxy_after_update"):
        if scenario == "proxy_after_update":
            time.sleep(1.1)   # Last-Modified has 1 s resolution
            sh(f"{PY} {SRC}/make_site.py --out {WWW} --touch {args.touch}")
        proxy_ctl("resetstats")
        rec = load("proxy", {**base, "scenario": scenario}, raw)
        st = proxy_ctl("stats")
        # attach the proxy's view of this page load to the record
        rec_extra = {f"proxy_{k}": v for k, v in st.items()}
        _rewrite_last(raw, rec_extra)
        print(f"  rtt={rtt:>3} run={run} {scenario:<20} {rec['page_load_ms']:>9.1f} ms  "
              f"x-cache={rec['x_cache_counts']}  hit={st['cache_hit_ratio']:.2f}  "
              f"saved={st['bytes_saved_by_304']}B")


def fresh_scenarios(args, rtt, run, rtt_meas, raw):
    base = {"rtt_ms": rtt, "rtt_measured_ms": rtt_meas, "run": run}
    proxy_ctl("reset")
    load_quiet = load("proxy", {**base, "scenario": "_fresh_prime"}, os.devnull)  # fill the cache
    proxy_ctl("resetstats")
    rec = load("proxy", {**base, "scenario": "proxy_fresh"}, raw)
    st = proxy_ctl("stats")
    _rewrite_last(raw, {f"proxy_{k}": v for k, v in st.items()})
    print(f"  rtt={rtt:>3} run={run} {'proxy_fresh':<20} {rec['page_load_ms']:>9.1f} ms  "
          f"x-cache={rec['x_cache_counts']}  (prime load {load_quiet['page_load_ms']:.0f} ms)")


def _rewrite_last(path, extra):
    with open(path) as f:
        lines = f.read().splitlines()
    rec = json.loads(lines[-1])
    rec.update(extra)
    lines[-1] = json.dumps(rec)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def bench(args, rtt, run, rtt_meas, out):
    url = f"http://{SERVER}/images/img01.png"
    for label, extra in (("persistent", "--mode persistent"),
                         ("nonpersistent", "--mode nonpersistent"),
                         ("proxy_persistent", f"--mode persistent --proxy {PROXY}")):
        line = ns("client", f"{PY} {SRC}/bench.py --url {url} {extra} -c {args.bench_concurrency} "
                            f"-d {args.bench_duration}")
        rec = json.loads(line.splitlines()[0])
        rec.update({"rtt_ms": rtt, "rtt_measured_ms": rtt_meas, "run": run, "scenario": label})
        with open(out, "a") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"  rtt={rtt:>3} run={run} bench {label:<17} {rec['req_per_s']:>8.1f} req/s  "
              f"p50={rec['latency_ms_p50']} ms")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rtts", type=int, nargs="+", default=[20, 100, 200])
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--rate", default="0", help="optional rate limit on R1-R2, e.g. 10mbit")
    p.add_argument("--touch", type=int, default=5, help="objects changed before proxy_after_update")
    p.add_argument("--bench-duration", type=float, default=5)
    p.add_argument("--bench-concurrency", type=int, default=10)
    p.add_argument("--skip-bench", action="store_true")
    p.add_argument("--skip-fresh", action="store_true")
    p.add_argument("--no-netem", action="store_true", help="debug only: do not touch tc")
    p.add_argument("--outdir", default=os.path.join(ROOT, "results"))
    args = p.parse_args()

    if os.geteuid() != 0:
        sys.exit("run with sudo (namespaces and tc need root)")
    if subprocess.run("ip netns list | grep -qw r1", shell=True).returncode != 0:
        sys.exit("topology is not up: sudo ./scripts/topology.sh up")
    if not args.no_netem:
        try:
            sh(f"bash {ROOT}/scripts/netem.sh set 20")
        except RuntimeError as e:
            sys.exit(f"tc netem is not available in this kernel:\n{e}\n"
                     "On WSL2 update the kernel (wsl --update) or use an Ubuntu VM.")

    os.makedirs(args.outdir, exist_ok=True)
    logdir = os.path.join(args.outdir, "logs")
    os.makedirs(logdir, exist_ok=True)
    raw = os.path.join(args.outdir, "raw.jsonl")
    bout = os.path.join(args.outdir, "bench.jsonl")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for f in (raw, bout):
        if os.path.exists(f):
            shutil.move(f, f"{f}.bak-{stamp}")

    meta = {"started": stamp, "rtts": args.rtts, "runs": args.runs, "rate": args.rate,
            "touch": args.touch, "kernel": sh("uname -r").strip(),
            "python": sys.version.split()[0]}
    with open(os.path.join(args.outdir, "run_meta.json"), "w") as f:
        json.dump(meta, f, indent=2)

    svc = Services(logdir)
    try:
        svc.start(max_age=0)
        for rtt in args.rtts:
            set_rtt(rtt, args.rate, args.no_netem)
            time.sleep(0.5)
            rtt_meas = measured_rtt()
            print(f"\n=== RTT set {rtt} ms, measured client->server {rtt_meas} ms ===")
            for run in range(1, args.runs + 1):
                page_scenarios(args, rtt, run, rtt_meas, raw)
            if not args.skip_bench:
                for run in range(1, args.runs + 1):
                    bench(args, rtt, run, rtt_meas, bout)

        if not args.skip_fresh:
            print("\n=== fresh-cache pass (server sends Cache-Control: max-age=300) ===")
            sh(f"{PY} {SRC}/make_site.py --out {WWW}")
            svc.start(max_age=300)
            for rtt in args.rtts:
                set_rtt(rtt, args.rate, args.no_netem)
                time.sleep(0.5)
                rtt_meas = measured_rtt()
                for run in range(1, args.runs + 1):
                    fresh_scenarios(args, rtt, run, rtt_meas, raw)
    finally:
        svc.stop()
        sh(f"{PY} {SRC}/make_site.py --out {WWW}")
        if not args.no_netem:
            sh(f"bash {ROOT}/scripts/netem.sh clear", check=False)
    print(f"\nraw results: {raw}\nbench results: {bout}\nnext: python3 analysis/analyze.py")


if __name__ == "__main__":
    main()
