#!/usr/bin/env python3
"""
server.py - HTTP/1.1 web server written directly on TCP sockets.

Features (Project 20 core POC):
  * Methods GET, HEAD, POST            (others -> 501, POST to a file -> 405)
  * Status codes 200, 301, 304, 404    (+ 400, 405, 411, 413, 500, 501, 505)
  * Content-Length on every response, Content-Type from file extension
  * Persistent connections (HTTP/1.1 default, HTTP/1.0 + "Connection: keep-alive")
    with an idle timeout and a max-requests-per-connection limit
  * Pipelined requests are answered in order (buffered reader in httpcommon)
  * Conditional GET: Last-Modified / If-Modified-Since and ETag / If-None-Match
  * Thread pool (concurrent.futures) so many clients are served at once
  * /__stats endpoint: TCP connections accepted and requests served (JSON)

Usage:
  python3 server.py --host 10.0.3.10 --port 8080 --root ../www
"""

import argparse
import json
import os
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from httpcommon import (Conn, ConnectionClosed, HTTPError, Headers, Response,  # noqa: E402
                        REASONS, MIME, http_date, parse_http_date, read_request,
                        wants_keep_alive)

SERVER_NAME = "CS3001-SocketServer/1.0"

# Permanent redirects (301) - demonstrates the status code and the Location header
REDIRECTS = {
    "/old-index.html": "/index.html",
    "/home": "/index.html",
}


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.connections = 0
        self.requests = 0
        self.by_status = {}
        self.bytes_out = 0
        self.started = time.time()

    def conn(self):
        with self.lock:
            self.connections += 1
            return self.connections

    def req(self, status, nbytes):
        with self.lock:
            self.requests += 1
            self.by_status[status] = self.by_status.get(status, 0) + 1
            self.bytes_out += nbytes

    def snapshot(self):
        with self.lock:
            return {
                "connections": self.connections,
                "requests": self.requests,
                "by_status": {str(k): v for k, v in sorted(self.by_status.items())},
                "bytes_out": self.bytes_out,
                "uptime_s": round(time.time() - self.started, 1),
            }


class WebServer:
    def __init__(self, args):
        self.args = args
        self.root = os.path.realpath(args.root)
        self.stats = Stats()
        self.log_lock = threading.Lock()
        self.logfile = open(args.log, "a") if args.log else None

    # ------------------------------------------------------------------ logging
    def log(self, msg):
        line = f"{time.strftime('%H:%M:%S')}.{int(time.time()*1000)%1000:03d} {msg}"
        with self.log_lock:
            if not self.args.quiet:
                print(line, flush=True)
            if self.logfile:
                self.logfile.write(line + "\n")
                self.logfile.flush()

    # ----------------------------------------------------------------- main loop
    def serve_forever(self):
        ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ls.bind((self.args.host, self.args.port))
        ls.listen(256)
        self.log(f"listening on {self.args.host}:{self.args.port}  root={self.root}  "
                 f"workers={self.args.workers}  keepalive_timeout={self.args.keepalive_timeout}s  "
                 f"max-age={self.args.max_age}")
        pool = ThreadPoolExecutor(max_workers=self.args.workers)
        try:
            while True:
                sock, addr = ls.accept()
                pool.submit(self.handle_connection, sock, addr)
        except KeyboardInterrupt:
            self.log("shutting down")
        finally:
            ls.close()
            pool.shutdown(wait=False, cancel_futures=True)

    def handle_connection(self, sock, addr):
        cid = self.stats.conn()
        peer = f"{addr[0]}:{addr[1]}"
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(self.args.keepalive_timeout)
        conn = Conn(sock)
        served = 0
        self.log(f"[conn {cid}] OPEN  from {peer}")
        try:
            while True:
                try:
                    req = read_request(conn)
                except ConnectionClosed:
                    break
                except socket.timeout:
                    self.log(f"[conn {cid}] idle timeout")
                    break
                except HTTPError as e:
                    self.send_error(conn, "HTTP/1.1", e.status, False, str(e))
                    break
                served += 1
                keep = wants_keep_alive(req.version, req.headers)
                if served >= self.args.max_requests:
                    keep = False
                try:
                    resp = self.dispatch(req)
                except Exception as e:  # never let one bad request kill the worker
                    self.log(f"[conn {cid}] handler error: {e!r}")
                    resp = self.error_response(500, str(e))
                self.finish(conn, req, resp, keep)
                self.log(f"[conn {cid}] #{served} {req.method} {req.target} {req.version} -> "
                         f"{resp.status} {len(resp.body)}B {'keep-alive' if keep else 'close'}")
                if not keep:
                    break
        except (ConnectionResetError, BrokenPipeError, socket.timeout):
            pass
        finally:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
            self.log(f"[conn {cid}] CLOSE after {served} request(s)")

    # ----------------------------------------------------------- response helpers
    def finish(self, conn, req, resp, keep):
        h = resp.headers
        h.set("Date", http_date())
        h.set("Server", SERVER_NAME)
        if resp.status != 304:
            h.set("Content-Length", len(resp.body))
        if keep:
            h.set("Connection", "keep-alive")
            h.set("Keep-Alive", f"timeout={int(self.args.keepalive_timeout)}, max={self.args.max_requests}")
        else:
            h.set("Connection", "close")
        # answer with the client's version (1.0 client gets a 1.0 response)
        resp.version = "HTTP/1.1" if req.version == "HTTP/1.1" else "HTTP/1.0"
        data = resp.encode(include_body=(req.method != "HEAD"))
        conn.send(data)
        self.stats.req(resp.status, len(data))

    def error_response(self, status, detail=""):
        body = (f"<!DOCTYPE html><html><head><title>{status} {REASONS.get(status,'')}</title></head>"
                f"<body><h1>{status} {REASONS.get(status,'')}</h1><p>{detail}</p>"
                f"<hr><em>{SERVER_NAME}</em></body></html>").encode()
        h = Headers([("Content-Type", "text/html; charset=utf-8")])
        return Response("HTTP/1.1", status, REASONS.get(status, ""), h, body)

    def send_error(self, conn, version, status, keep, detail):
        resp = self.error_response(status, detail)
        resp.headers.set("Date", http_date())
        resp.headers.set("Server", SERVER_NAME)
        resp.headers.set("Content-Length", len(resp.body))
        resp.headers.set("Connection", "close")
        try:
            conn.send(resp.encode())
        except OSError:
            pass
        self.stats.req(status, len(resp.body))

    # ------------------------------------------------------------------- routing
    def dispatch(self, req):
        parts = urlsplit(req.target)
        path = unquote(parts.path or "/")

        if path == "/__stats":
            return self.json_response(self.stats.snapshot())
        if path == "/__stats/reset":
            self.stats.reset()
            return self.json_response({"reset": True})

        if req.method == "POST":
            if path == "/submit":
                return self.handle_post(req)
            r = self.error_response(405, f"POST is only accepted at /submit, not {path}")
            r.headers.set("Allow", "GET, HEAD")
            return r
        if req.method not in ("GET", "HEAD"):
            r = self.error_response(501, f"method {req.method} not implemented")
            r.headers.set("Allow", "GET, HEAD, POST")
            return r

        if path in REDIRECTS:
            return self.redirect(REDIRECTS[path])
        return self.serve_file(req, path)

    def redirect(self, location):
        r = self.error_response(301, f'Moved to <a href="{location}">{location}</a>')
        r.headers.set("Location", location)
        return r

    def json_response(self, obj):
        body = (json.dumps(obj, indent=2) + "\n").encode()
        h = Headers([("Content-Type", "application/json"), ("Cache-Control", "no-store")])
        return Response("HTTP/1.1", 200, "OK", h, body)

    def handle_post(self, req):
        ctype = req.headers.get("Content-Type", "")
        fields = {}
        if ctype.startswith("application/x-www-form-urlencoded"):
            fields = {k: v[0] for k, v in parse_qs(req.body.decode("utf-8", "replace")).items()}
        info = {
            "received_bytes": len(req.body),
            "content_type": ctype,
            "fields": fields,
            "body_preview": req.body[:200].decode("utf-8", "replace"),
        }
        self.log(f"POST /submit body={len(req.body)}B fields={list(fields)}")
        r = self.json_response(info)
        return r

    def resolve(self, path):
        """Map a URL path to a file under root, refusing directory traversal."""
        full = os.path.realpath(os.path.join(self.root, path.lstrip("/")))
        if full != self.root and not full.startswith(self.root + os.sep):
            return None
        return full

    def serve_file(self, req, path):
        full = self.resolve(path)
        if full is None:
            return self.error_response(404, "outside document root")
        if os.path.isdir(full):
            if not path.endswith("/"):          # /images -> 301 /images/
                return self.redirect(path + "/")
            full = os.path.join(full, "index.html")
        if not os.path.isfile(full):
            return self.error_response(404, f"{path} was not found on this server")

        st = os.stat(full)
        mtime = int(st.st_mtime)
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        h = Headers()
        h.set("Last-Modified", http_date(mtime))
        h.set("ETag", etag)
        if self.args.max_age > 0:
            h.set("Cache-Control", f"max-age={self.args.max_age}")
        else:
            h.set("Cache-Control", "no-cache")   # caches may store, but must revalidate

        # Conditional GET. If-None-Match wins over If-Modified-Since (RFC 7232 6).
        inm = req.headers.get("If-None-Match")
        ims = req.headers.get("If-Modified-Since")
        not_modified = False
        if inm is not None:
            tags = [t.strip() for t in inm.split(",")]
            not_modified = "*" in tags or etag in tags or ("W/" + etag) in tags
        elif ims is not None:
            ts = parse_http_date(ims)
            not_modified = ts is not None and mtime <= ts
        if not_modified:
            return Response("HTTP/1.1", 304, "Not Modified", h, b"")

        with open(full, "rb") as f:
            body = f.read()
        ext = os.path.splitext(full)[1].lower()
        h.set("Content-Type", MIME.get(ext, "application/octet-stream"))
        return Response("HTTP/1.1", 200, "OK", h, body)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(description="HTTP/1.1 server on raw sockets")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--root", default=os.path.join(here, "..", "www"))
    p.add_argument("--workers", type=int, default=64, help="thread-pool size")
    p.add_argument("--keepalive-timeout", type=float, default=15.0)
    p.add_argument("--max-requests", type=int, default=1000, help="per persistent connection")
    p.add_argument("--max-age", type=int, default=0,
                   help="Cache-Control max-age sent with files (0 = no-cache, always revalidate)")
    p.add_argument("--log", default=None, help="also append log lines to this file")
    p.add_argument("--quiet", action="store_true")
    WebServer(p.parse_args()).serve_forever()


if __name__ == "__main__":
    main()
