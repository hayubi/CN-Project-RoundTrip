#!/usr/bin/env python3
"""
proxy.py - caching HTTP/1.1 proxy with conditional GET, written on raw sockets.

How a GET is handled (X-Cache header tells the client which case happened):
  MISS         not in cache -> full GET to origin, store the 200 response
  REVALIDATED  in cache, stale -> conditional GET (If-Modified-Since +
               If-None-Match) to origin; origin says 304 -> serve our copy
  UPDATED      in cache, stale -> conditional GET; origin says 200 (the object
               changed) -> replace our copy and serve the new one
  HIT          in cache and still fresh (origin sent Cache-Control: max-age>0)
               -> served without contacting the origin at all

The default origin server sends "Cache-Control: no-cache", so every repeat
request is revalidated with a conditional GET, as in Kurose & Ross 2.2.6.

Client side: persistent connections (keep-alive) to the proxy.
Origin side: each client connection keeps its own persistent connection to
the origin and reuses it (disable with --no-upstream-keepalive).

Control endpoints (send to the proxy in origin-form, e.g. curl http://10.0.2.10:8888/__proxy/stats):
  /__proxy/stats   JSON counters: hit ratio, bytes saved by 304, ...
  /__proxy/reset   clear the cache AND the counters
  /__proxy/flush   clear the cache only
  /__proxy/resetstats  zero the counters, keep the cache
  /__proxy/cache   list cached URLs

Usage:
  python3 proxy.py --host 10.0.2.10 --port 8888 --default-origin 10.0.3.10:8080
  curl -x http://10.0.2.10:8888 http://10.0.3.10:8080/index.html
"""

import argparse
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from httpcommon import (Conn, ConnectionClosed, HTTPError, Headers, Request,  # noqa: E402
                        Response, REASONS, connect, http_date, parse_http_date,
                        read_request, read_response, split_url, wants_keep_alive)

PROXY_NAME = "cs3001-proxy"
HOP_BY_HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authenticate",
              "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}


def strip_hop_by_hop(headers):
    h = Headers()
    extra = {t.strip().lower() for t in (headers.get("Connection") or "").split(",")}
    for k, v in headers.items:
        if k.lower() not in HOP_BY_HOP and k.lower() not in extra:
            h.add(k, v)
    return h


def max_age(headers):
    cc = (headers.get("Cache-Control") or "").lower()
    if "no-cache" in cc:
        return 0
    m = re.search(r"max-age\s*=\s*(\d+)", cc)
    return int(m.group(1)) if m else 0


def cacheable(resp):
    cc = (resp.headers.get("Cache-Control") or "").lower()
    return resp.status == 200 and "no-store" not in cc and "private" not in cc


class Entry:
    __slots__ = ("url", "headers", "body", "last_modified", "etag", "stored", "fresh_until")

    def __init__(self, url, headers, body):
        self.url = url
        self.headers = headers
        self.body = body
        self.last_modified = headers.get("Last-Modified")
        self.etag = headers.get("ETag")
        self.stored = time.time()
        self.fresh_until = self.stored + max_age(headers)


class Cache:
    """In-memory LRU cache, optionally mirrored to disk so cached pages survive restarts."""

    def __init__(self, max_bytes, cache_dir=None):
        self.max_bytes = max_bytes
        self.dir = cache_dir
        self.lock = threading.Lock()
        self.items = OrderedDict()
        self.size = 0
        if self.dir:
            os.makedirs(self.dir, exist_ok=True)
            self._load()

    def _path(self, url):
        return os.path.join(self.dir, hashlib.sha1(url.encode()).hexdigest())

    def _load(self):
        for name in os.listdir(self.dir):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.dir, name)) as f:
                    meta = json.load(f)
                with open(os.path.join(self.dir, name[:-5] + ".body"), "rb") as f:
                    body = f.read()
                e = Entry(meta["url"], Headers(meta["headers"]), body)
                e.stored, e.fresh_until = meta["stored"], meta["fresh_until"]
                self.items[e.url] = e
                self.size += len(body)
            except Exception:
                continue

    def get(self, url):
        with self.lock:
            e = self.items.get(url)
            if e:
                self.items.move_to_end(url)
            return e

    def put(self, e):
        with self.lock:
            old = self.items.pop(e.url, None)
            if old:
                self.size -= len(old.body)
            self.items[e.url] = e
            self.size += len(e.body)
            while self.size > self.max_bytes and len(self.items) > 1:
                _, ev = self.items.popitem(last=False)
                self.size -= len(ev.body)
                self._unlink(ev.url)
        if self.dir:
            base = self._path(e.url)
            with open(base + ".body", "wb") as f:
                f.write(e.body)
            with open(base + ".json", "w") as f:
                json.dump({"url": e.url, "headers": e.headers.items, "stored": e.stored,
                           "fresh_until": e.fresh_until}, f)

    def touch(self, e, new_headers):
        """After a 304: refresh validators/freshness from the 304's headers."""
        with self.lock:
            for k in ("Date", "ETag", "Last-Modified", "Cache-Control", "Expires"):
                v = new_headers.get(k)
                if v is not None:
                    e.headers.set(k, v)
            e.last_modified = e.headers.get("Last-Modified")
            e.etag = e.headers.get("ETag")
            e.fresh_until = time.time() + max_age(e.headers)

    def remove(self, url):
        with self.lock:
            e = self.items.pop(url, None)
            if e:
                self.size -= len(e.body)
        if e:
            self._unlink(url)

    def _unlink(self, url):
        if self.dir:
            for ext in (".body", ".json"):
                try:
                    os.remove(self._path(url) + ext)
                except OSError:
                    pass

    def clear(self):
        with self.lock:
            urls = list(self.items)
            self.items.clear()
            self.size = 0
        for u in urls:
            self._unlink(u)

    def listing(self):
        with self.lock:
            return [{"url": e.url, "bytes": len(e.body), "last_modified": e.last_modified,
                     "etag": e.etag, "fresh_for_s": round(max(0, e.fresh_until - time.time()), 1)}
                    for e in self.items.values()]


class Stats:
    FIELDS = ("requests", "get_requests", "hit_fresh", "revalidated_304", "updated_200", "miss",
              "uncacheable", "origin_requests", "origin_connections", "client_connections",
              "bytes_from_origin", "bytes_to_clients", "bytes_saved_by_304", "bytes_saved_by_fresh")

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        with self.lock:
            for f in self.FIELDS:
                setattr(self, f, 0)

    def add(self, **kw):
        with self.lock:
            for k, v in kw.items():
                setattr(self, k, getattr(self, k) + v)

    def snapshot(self):
        with self.lock:
            d = {f: getattr(self, f) for f in self.FIELDS}
        hits = d["hit_fresh"] + d["revalidated_304"]
        d["cache_hit_ratio"] = round(hits / d["get_requests"], 4) if d["get_requests"] else 0.0
        served_from_cache = d["bytes_saved_by_304"] + d["bytes_saved_by_fresh"]
        total = served_from_cache + d["bytes_from_origin"]
        d["byte_hit_ratio"] = round(served_from_cache / total, 4) if total else 0.0
        return d


class Proxy:
    def __init__(self, args):
        self.args = args
        self.cache = Cache(args.cache_mb * 1024 * 1024, args.cache_dir)
        self.stats = Stats()
        self.log_lock = threading.Lock()
        self.logfile = open(args.log, "a") if args.log else None
        dh, _, dp = args.default_origin.partition(":")
        self.default_origin = (dh, int(dp or 80))

    def log(self, msg):
        line = f"{time.strftime('%H:%M:%S')}.{int(time.time()*1000)%1000:03d} {msg}"
        with self.log_lock:
            if not self.args.quiet:
                print(line, flush=True)
            if self.logfile:
                self.logfile.write(line + "\n")
                self.logfile.flush()

    def serve_forever(self):
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind((self.args.host, self.args.port))
        ls.listen(256)
        self.log(f"proxy listening on {self.args.host}:{self.args.port}  default origin="
                 f"{self.default_origin[0]}:{self.default_origin[1]}  upstream keep-alive="
                 f"{not self.args.no_upstream_keepalive}  cache={self.args.cache_mb} MB"
                 f"{'  dir=' + self.args.cache_dir if self.args.cache_dir else ''}")
        pool = ThreadPoolExecutor(max_workers=self.args.workers)
        try:
            while True:
                sock, addr = ls.accept()
                pool.submit(self.handle_client, sock, addr)
        except KeyboardInterrupt:
            self.log("shutting down")
        finally:
            ls.close()
            pool.shutdown(wait=False, cancel_futures=True)

    # --------------------------------------------------------------- client side
    def handle_client(self, sock, addr):
        self.stats.add(client_connections=1)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(self.args.keepalive_timeout)
        conn = Conn(sock)
        upstream = {}   # (host, port) -> Conn, reused across this client's requests
        try:
            while True:
                try:
                    req = read_request(conn)
                except (ConnectionClosed, socket.timeout):
                    break
                except HTTPError as e:
                    self.reply(conn, req_version="HTTP/1.1", resp=self.error(e.status, str(e)),
                               keep=False, head=False)
                    break
                keep = wants_keep_alive(req.version, req.headers)
                try:
                    resp, tag = self.handle_request(req, upstream)
                except HTTPError as e:
                    resp, tag = self.error(e.status, str(e)), "ERROR"
                except socket.timeout:
                    resp, tag = self.error(504, "origin timed out"), "ERROR"
                except OSError as e:
                    resp, tag = self.error(502, f"origin unreachable: {e}"), "ERROR"
                resp.headers.set("X-Cache", tag)
                self.reply(conn, req.version, resp, keep, head=(req.method == "HEAD"))
                self.log(f"{addr[0]}:{addr[1]} {req.method} {req.target} -> {resp.status} "
                         f"[{tag}] {len(resp.body)}B")
                if not keep:
                    break
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            for u in upstream.values():
                u.sock.close()
            sock.close()

    def reply(self, conn, req_version, resp, keep, head):
        h = resp.headers
        h.set("Date", http_date())
        h.set("Via", f"1.1 {PROXY_NAME}")
        if resp.status != 304:
            h.set("Content-Length", len(resp.body))
        h.set("Connection", "keep-alive" if keep else "close")
        resp.version = "HTTP/1.1" if req_version == "HTTP/1.1" else "HTTP/1.0"
        data = resp.encode(include_body=not head)
        conn.send(data)
        self.stats.add(bytes_to_clients=len(data))

    def error(self, status, detail):
        body = f"<h1>{status} {REASONS.get(status, '')}</h1><p>{detail}</p><em>{PROXY_NAME}</em>".encode()
        return Response("HTTP/1.1", status, REASONS.get(status, ""),
                        Headers([("Content-Type", "text/html; charset=utf-8")]), body)

    def json(self, obj):
        body = (json.dumps(obj, indent=2) + "\n").encode()
        return Response("HTTP/1.1", 200, "OK", Headers([("Content-Type", "application/json"),
                                                         ("Cache-Control", "no-store")]), body)

    # ------------------------------------------------------------- request logic
    def target_url(self, req):
        if req.target.startswith("http://"):
            host, port, path = split_url(req.target)
        elif req.target.startswith("/"):
            # origin-form: browser pointed straight at the proxy -> default origin
            host, port = self.default_origin
            path = req.target
        else:
            raise HTTPError(400, f"unsupported request target {req.target!r}")
        return host, port, path, f"http://{host}:{port}{path}"

    def handle_request(self, req, upstream):
        self.stats.add(requests=1)
        if req.target.startswith("/__proxy/"):
            cmd = req.target.split("/")[2].split("?")[0]
            if cmd == "stats":
                return self.json(self.stats.snapshot()), "CONTROL"
            if cmd == "reset":
                self.cache.clear()
                self.stats.reset()
                return self.json({"reset": True}), "CONTROL"
            if cmd == "flush":
                self.cache.clear()
                return self.json({"flushed": True}), "CONTROL"
            if cmd == "resetstats":
                self.stats.reset()
                return self.json({"stats_reset": True}), "CONTROL"
            if cmd == "cache":
                return self.json(self.cache.listing()), "CONTROL"
            return self.error(404, "unknown control command"), "CONTROL"

        host, port, path, url = self.target_url(req)

        if req.method != "GET":
            self.stats.add(uncacheable=1)
            if req.method == "POST":
                self.cache.remove(url)
            resp = self.forward(req, host, port, path, upstream, Headers())
            return self.to_client(resp), "PASS"

        self.stats.add(get_requests=1)
        entry = self.cache.get(url)

        if entry and time.time() < entry.fresh_until:
            self.stats.add(hit_fresh=1, bytes_saved_by_fresh=len(entry.body))
            return self.from_cache(entry, req), "HIT"

        if entry:
            cond = Headers()
            if entry.last_modified:
                cond.set("If-Modified-Since", entry.last_modified)
            if entry.etag:
                cond.set("If-None-Match", entry.etag)
            resp = self.forward(req, host, port, path, upstream, cond, strip_conditional=True)
            if resp.status == 304:
                self.cache.touch(entry, resp.headers)
                self.stats.add(revalidated_304=1, bytes_saved_by_304=len(entry.body))
                return self.from_cache(entry, req), "REVALIDATED"
            if cacheable(resp):
                e = Entry(url, strip_hop_by_hop(resp.headers), resp.body)
                self.cache.put(e)
                self.stats.add(updated_200=1)
                return self.from_cache(e, req), "UPDATED"
            self.cache.remove(url)
            self.stats.add(uncacheable=1)
            return self.to_client(resp), "PASS"

        resp = self.forward(req, host, port, path, upstream, Headers(), strip_conditional=True)
        self.stats.add(miss=1)
        if cacheable(resp):
            e = Entry(url, strip_hop_by_hop(resp.headers), resp.body)
            self.cache.put(e)
            return self.from_cache(e, req), "MISS"
        return self.to_client(resp), "MISS"

    def from_cache(self, entry, req):
        """Build the client response from a cache entry, honouring the client's own
        conditional headers (a browser that already has the object gets a 304)."""
        h = entry.headers.copy()
        h.set("Age", int(time.time() - entry.stored))
        inm = req.headers.get("If-None-Match")
        ims = req.headers.get("If-Modified-Since")
        if inm is not None and entry.etag and entry.etag in [t.strip() for t in inm.split(",")]:
            return Response("HTTP/1.1", 304, "Not Modified", h, b"")
        if inm is None and ims is not None and entry.last_modified:
            a, b = parse_http_date(entry.last_modified), parse_http_date(ims)
            if a is not None and b is not None and a <= b:
                return Response("HTTP/1.1", 304, "Not Modified", h, b"")
        return Response("HTTP/1.1", 200, "OK", h, entry.body)

    def to_client(self, resp):
        return Response("HTTP/1.1", resp.status, resp.reason, strip_hop_by_hop(resp.headers), resp.body)

    # --------------------------------------------------------------- origin side
    def forward(self, req, host, port, path, upstream, extra, strip_conditional=False):
        h = strip_hop_by_hop(req.headers)
        if strip_conditional:
            h.remove("If-Modified-Since")
            h.remove("If-None-Match")
        h.set("Host", f"{host}:{port}" if port != 80 else host)
        for k, v in extra.items:
            h.set(k, v)
        via = req.headers.get("Via")
        h.set("Via", (via + ", " if via else "") + f"1.1 {PROXY_NAME}")
        keep = not self.args.no_upstream_keepalive
        h.set("Connection", "keep-alive" if keep else "close")
        if req.body:
            h.set("Content-Length", len(req.body))
        out = Request(req.method, path, "HTTP/1.1", h, req.body).encode()

        key = (host, port)
        for attempt in (1, 2):
            reused = key in upstream
            if not reused:
                sock, _ = connect(host, port, timeout=self.args.origin_timeout)
                upstream[key] = Conn(sock)
                self.stats.add(origin_connections=1)
            uc = upstream[key]
            try:
                uc.send(out)
                resp = read_response(uc, req.method)
                break
            except (ConnectionClosed, ConnectionResetError, BrokenPipeError, HTTPError):
                # the origin closed an idle persistent connection: reconnect once
                uc.sock.close()
                del upstream[key]
                if not reused or attempt == 2 or req.method not in ("GET", "HEAD"):
                    raise HTTPError(502, "origin closed the connection")
        self.stats.add(origin_requests=1, bytes_from_origin=len(resp.body))
        if not keep or not wants_keep_alive(resp.version, resp.headers):
            upstream.pop(key).sock.close()
        return resp


def main():
    p = argparse.ArgumentParser(description="Caching HTTP proxy with conditional GET")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8888)
    p.add_argument("--default-origin", default="10.0.3.10:8080",
                   help="origin used for origin-form requests (browser pointed at the proxy)")
    p.add_argument("--workers", type=int, default=64)
    p.add_argument("--keepalive-timeout", type=float, default=15.0)
    p.add_argument("--origin-timeout", type=float, default=30.0)
    p.add_argument("--cache-mb", type=int, default=64)
    p.add_argument("--cache-dir", default=None, help="mirror cached objects to this directory")
    p.add_argument("--no-upstream-keepalive", action="store_true",
                   help="open a new origin connection for every request")
    p.add_argument("--log", default=None)
    p.add_argument("--quiet", action="store_true")
    Proxy(p.parse_args()).serve_forever()


if __name__ == "__main__":
    main()
