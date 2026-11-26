#!/usr/bin/env python3
"""
loader.py - load a web page (base HTML + every embedded object) over raw sockets
and measure it. This is our "browser" for the experiments.

Modes:
  nonpersistent  HTTP/1.0, one new TCP connection per object, objects fetched
                 one after another (textbook: 2 RTT per object)
  persistent     HTTP/1.1 keep-alive, one TCP connection, one request at a time
                 (textbook: 1 RTT per object after the first)
  pipelined      HTTP/1.1 keep-alive, all object requests sent back-to-back
  proxy          like 'persistent', but through the caching proxy (absolute-form URLs)

Each run prints one JSON line with: page load time, TCP connections opened,
handshake times, bytes received, status-code counts and X-Cache counts.

Usage:
  python3 loader.py --url http://10.0.3.10:8080/index.html --mode persistent
  python3 loader.py --url http://10.0.3.10:8080/index.html --mode proxy --proxy 10.0.2.10:8888
  python3 loader.py ... --tag rtt=100 --tag run=2 --out ../results/raw.jsonl
"""

import argparse
import json
import os
import re
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from httpcommon import Conn, Headers, Request, connect, read_response, split_url  # noqa: E402

UA = "CS3001-Loader/1.0"
OBJ_RE = re.compile(r"""<(?:img|script|link)\b[^>]*?(?:src|href)\s*=\s*["']([^"']+)["']""", re.I)


class Meter:
    def __init__(self):
        self.connections = 0
        self.handshakes = []
        self.bytes_in = 0
        self.status = {}
        self.xcache = {}
        self.objects = []

    def record(self, url, resp, t_start, t_end):
        self.status[str(resp.status)] = self.status.get(str(resp.status), 0) + 1
        tag = resp.headers.get("X-Cache")
        if tag:
            self.xcache[tag] = self.xcache.get(tag, 0) + 1
        self.objects.append({"url": url, "status": resp.status, "bytes": len(resp.body),
                             "ms": round((t_end - t_start) * 1000, 2), "x_cache": tag})


def make_request(url, host, port, path, version, keep, via_proxy):
    h = Headers([("Host", f"{host}:{port}"), ("User-Agent", UA), ("Accept", "*/*")])
    h.set("Connection", "keep-alive" if keep else "close")
    target = url if via_proxy else path
    return Request("GET", target, version, h)


def resolve_objects(base_url, html):
    host, port, _ = split_url(base_url)
    out = []
    for ref in OBJ_RE.findall(html):
        if ref.startswith("http://"):
            out.append(ref)
        elif ref.startswith("/"):
            out.append(f"http://{host}:{port}{ref}")
        else:
            base_dir = base_url.rsplit("/", 1)[0]
            out.append(f"{base_dir}/{ref}")
    return out


def open_conn(addr, meter):
    sock, hs = connect(addr[0], addr[1])
    meter.connections += 1
    meter.handshakes.append(hs)
    return Conn(sock)


def fetch_nonpersistent(url, meter, proxy=None):
    host, port, path = split_url(url)
    addr = proxy or (host, port)
    t0 = time.perf_counter()
    c = open_conn(addr, meter)
    try:
        c.send(make_request(url, host, port, path, "HTTP/1.0", False, proxy is not None).encode())
        resp = read_response(c)
    finally:
        c.sock.close()
    meter.bytes_in += c.bytes_in
    meter.record(url, resp, t0, time.perf_counter())
    return resp


def load_page(base_url, mode, proxy=None, parallel=1):
    meter = Meter()
    t_start = time.perf_counter()

    if mode == "nonpersistent":
        base = fetch_nonpersistent(base_url, meter, proxy)
        objs = resolve_objects(base_url, base.body.decode("utf-8", "replace"))
        if parallel > 1:
            with ThreadPoolExecutor(max_workers=parallel) as ex:
                list(ex.map(lambda u: fetch_nonpersistent(u, meter, proxy), objs))
        else:
            for u in objs:
                fetch_nonpersistent(u, meter, proxy)
    else:
        via_proxy = mode == "proxy"
        host, port, path = split_url(base_url)
        addr = proxy if via_proxy else (host, port)
        c = open_conn(addr, meter)
        try:
            t0 = time.perf_counter()
            c.send(make_request(base_url, host, port, path, "HTTP/1.1", True, via_proxy).encode())
            base = read_response(c)
            meter.record(base_url, base, t0, time.perf_counter())
            objs = resolve_objects(base_url, base.body.decode("utf-8", "replace"))
            if mode == "pipelined":
                t0 = time.perf_counter()
                batch = b"".join(make_request(u, *split_url(u)[:3], "HTTP/1.1", True, False).encode()
                                 for u in objs)
                c.send(batch)
                for u in objs:
                    r = read_response(c)
                    meter.record(u, r, t0, time.perf_counter())
            else:
                for u in objs:
                    oh, op, opath = split_url(u)
                    t0 = time.perf_counter()
                    c.send(make_request(u, oh, op, opath, "HTTP/1.1", True, via_proxy).encode())
                    r = read_response(c)
                    meter.record(u, r, t0, time.perf_counter())
        finally:
            c.sock.close()
        meter.bytes_in += c.bytes_in

    plt_s = time.perf_counter() - t_start
    return {
        "mode": mode,
        "url": base_url,
        "objects": len(meter.objects) - 1,
        "page_load_ms": round(plt_s * 1000, 2),
        "tcp_connections": meter.connections,
        "handshake_ms_mean": round(1000 * sum(meter.handshakes) / len(meter.handshakes), 3),
        "bytes_received": meter.bytes_in,
        "status_counts": meter.status,
        "x_cache_counts": meter.xcache,
        "per_object": meter.objects,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def main():
    p = argparse.ArgumentParser(description="Raw-socket page loader / measurement client")
    p.add_argument("--url", default="http://10.0.3.10:8080/index.html")
    p.add_argument("--mode", choices=["nonpersistent", "persistent", "pipelined", "proxy"],
                   default="persistent")
    p.add_argument("--proxy", default="10.0.2.10:8888", help="host:port of the caching proxy")
    p.add_argument("--parallel", type=int, default=1,
                   help="parallel connections for nonpersistent mode (default 1 = serial, as in the textbook)")
    p.add_argument("--tag", action="append", default=[], help="key=value added to the JSON record")
    p.add_argument("--out", help="append the JSON record to this file")
    p.add_argument("--per-object", action="store_true", help="keep per-object timings in the output")
    a = p.parse_args()

    proxy = None
    if a.mode == "proxy":
        ph, _, pp = a.proxy.partition(":")
        proxy = (ph, int(pp or 8888))
    rec = load_page(a.url, a.mode, proxy, a.parallel)
    for t in a.tag:
        k, _, v = t.partition("=")
        try:
            v = float(v) if "." in v else int(v)
        except ValueError:
            pass
        rec[k] = v
    if not a.per_object:
        rec.pop("per_object")
    line = json.dumps(rec)
    if a.out:
        with open(a.out, "a") as f:
            f.write(line + "\n")
    print(line)
    print(f"# {a.mode}: {rec['page_load_ms']} ms, {rec['tcp_connections']} TCP connection(s), "
          f"{rec['objects']} objects, {rec['bytes_received']} B, status={rec['status_counts']}"
          + (f", x-cache={rec['x_cache_counts']}" if rec["x_cache_counts"] else ""), file=sys.stderr)


if __name__ == "__main__":
    main()
