#!/usr/bin/env python3
"""
bench.py - requests-per-second benchmark on raw sockets (our own small 'ab').

C worker threads repeatedly GET one URL for D seconds, either reusing one
persistent connection each, or opening a new connection per request.

Usage:
  python3 bench.py --url http://10.0.3.10:8080/images/img01.png --mode persistent -c 10 -d 10
  python3 bench.py --url http://10.0.3.10:8080/images/img01.png --mode nonpersistent -c 10 -d 10
  python3 bench.py ... --proxy 10.0.2.10:8888        # through the caching proxy

(ApacheBench gives a cross-check: ab -k -c 10 -t 10 http://10.0.3.10:8080/images/img01.png)
"""

import argparse
import json
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from httpcommon import Conn, Headers, Request, connect, read_response, split_url  # noqa: E402


def worker(url, mode, proxy, deadline, lat, errors, conns, lock):
    host, port, path = split_url(url)
    addr = proxy or (host, port)
    target = url if proxy else path
    persistent = mode == "persistent"
    h = Headers([("Host", f"{host}:{port}"), ("User-Agent", "CS3001-Bench/1.0"),
                 ("Connection", "keep-alive" if persistent else "close")])
    req = Request("GET", target, "HTTP/1.1", h).encode()
    c = None
    local_lat, local_err, local_conns = [], 0, 0
    while time.perf_counter() < deadline:
        t0 = time.perf_counter()
        try:
            if c is None:
                s, _ = connect(*addr)
                c = Conn(s)
                local_conns += 1
            c.send(req)
            r = read_response(c)
            if r.status >= 400:
                local_err += 1
            local_lat.append(time.perf_counter() - t0)
            if not persistent or (r.headers.get("Connection") or "").lower() == "close":
                c.sock.close()
                c = None
        except Exception:
            local_err += 1
            if c:
                c.sock.close()
            c = None
    if c:
        c.sock.close()
    with lock:
        lat.extend(local_lat)
        errors[0] += local_err
        conns[0] += local_conns


def run(url, mode, concurrency, duration, proxy=None):
    lat, errors, conns, lock = [], [0], [0], threading.Lock()
    deadline = time.perf_counter() + duration
    threads = [threading.Thread(target=worker, args=(url, mode, proxy, deadline, lat, errors, conns, lock))
               for _ in range(concurrency)]
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0
    lat.sort()
    pct = lambda q: round(1000 * lat[min(len(lat) - 1, int(q * len(lat)))], 2) if lat else None
    return {
        "mode": mode, "url": url, "via_proxy": proxy is not None,
        "concurrency": concurrency, "duration_s": round(elapsed, 2),
        "requests": len(lat), "errors": errors[0], "tcp_connections": conns[0],
        "req_per_s": round(len(lat) / elapsed, 1),
        "latency_ms_mean": round(1000 * statistics.mean(lat), 2) if lat else None,
        "latency_ms_p50": pct(0.50), "latency_ms_p95": pct(0.95),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://10.0.3.10:8080/images/img01.png")
    p.add_argument("--mode", choices=["persistent", "nonpersistent"], default="persistent")
    p.add_argument("-c", "--concurrency", type=int, default=10)
    p.add_argument("-d", "--duration", type=float, default=10)
    p.add_argument("--proxy", default=None, help="host:port to send requests through")
    p.add_argument("--tag", action="append", default=[])
    p.add_argument("--out")
    a = p.parse_args()
    proxy = None
    if a.proxy:
        ph, _, pp = a.proxy.partition(":")
        proxy = (ph, int(pp))
    rec = run(a.url, a.mode, a.concurrency, a.duration, proxy)
    for t in a.tag:
        k, _, v = t.partition("=")
        try:
            v = float(v) if "." in v else int(v)
        except ValueError:
            pass
        rec[k] = v
    line = json.dumps(rec)
    if a.out:
        with open(a.out, "a") as f:
            f.write(line + "\n")
    print(line)


if __name__ == "__main__":
    main()
