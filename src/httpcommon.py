"""
httpcommon.py - shared HTTP/1.x message handling built directly on sockets.

Used by server.py, proxy.py and loader.py. No http.client / http.server /
requests / urllib is used anywhere in this project: every byte of every
request and response is produced and parsed by this file.

CS-3001 Project 20 - HTTP/1.1 Web Server and Caching Proxy from Sockets
"""

import socket
import time
from email.utils import formatdate, parsedate_to_datetime

CRLF = b"\r\n"
HEAD_END = b"\r\n\r\n"
MAX_HEAD = 64 * 1024          # refuse header blocks larger than 64 KB
RECV_SIZE = 64 * 1024

REASONS = {
    200: "OK",
    301: "Moved Permanently",
    304: "Not Modified",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    411: "Length Required",
    413: "Payload Too Large",
    500: "Internal Server Error",
    501: "Not Implemented",
    502: "Bad Gateway",
    504: "Gateway Timeout",
    505: "HTTP Version Not Supported",
}

MIME = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css",
    ".js": "application/javascript",
    ".json": "application/json",
    ".txt": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


class HTTPError(Exception):
    """Raised for malformed messages; carries the status code to answer with."""

    def __init__(self, status, msg=""):
        super().__init__(msg or REASONS.get(status, ""))
        self.status = status


class ConnectionClosed(Exception):
    """Peer closed the connection cleanly between messages."""


def http_date(ts=None):
    """RFC 7231 IMF-fixdate, e.g. 'Mon, 02 Nov 2026 17:35:00 GMT'."""
    return formatdate(ts if ts is not None else time.time(), usegmt=True)


def parse_http_date(value):
    """Return a POSIX timestamp for an HTTP date, or None if unparsable."""
    try:
        return parsedate_to_datetime(value).timestamp()
    except Exception:
        return None


class Headers:
    """Case-insensitive, order-preserving header list."""

    def __init__(self, items=None):
        self.items = list(items or [])

    def get(self, name, default=None):
        n = name.lower()
        for k, v in self.items:
            if k.lower() == n:
                return v
        return default

    def set(self, name, value):
        self.remove(name)
        self.items.append((name, str(value)))

    def add(self, name, value):
        self.items.append((name, str(value)))

    def remove(self, name):
        n = name.lower()
        self.items = [(k, v) for k, v in self.items if k.lower() != n]

    def __contains__(self, name):
        return self.get(name) is not None

    def encode(self):
        return b"".join(f"{k}: {v}\r\n".encode("latin-1") for k, v in self.items)

    def copy(self):
        return Headers(self.items)


class Request:
    def __init__(self, method, target, version, headers, body=b""):
        self.method = method
        self.target = target
        self.version = version
        self.headers = headers
        self.body = body

    def encode(self):
        line = f"{self.method} {self.target} {self.version}\r\n".encode("latin-1")
        return line + self.headers.encode() + CRLF + self.body


class Response:
    def __init__(self, version, status, reason, headers, body=b""):
        self.version = version
        self.status = status
        self.reason = reason
        self.headers = headers
        self.body = body

    def encode(self, include_body=True):
        line = f"{self.version} {self.status} {self.reason}\r\n".encode("latin-1")
        return line + self.headers.encode() + CRLF + (self.body if include_body else b"")


def wants_keep_alive(version, headers):
    """HTTP/1.1 is persistent unless 'Connection: close';
    HTTP/1.0 is non-persistent unless 'Connection: keep-alive'."""
    conn = (headers.get("Connection") or "").lower()
    tokens = {t.strip() for t in conn.split(",")}
    if version == "HTTP/1.1":
        return "close" not in tokens
    return "keep-alive" in tokens


class Conn:
    """Buffered reader on top of a TCP socket.

    TCP is a byte stream, so one recv() may return half a request or three
    pipelined requests. Conn keeps the leftover bytes between calls so that
    keep-alive and pipelining work correctly.
    """

    def __init__(self, sock):
        self.sock = sock
        self.buf = b""
        self.bytes_in = 0
        self.bytes_out = 0

    def _fill(self):
        data = self.sock.recv(RECV_SIZE)
        if not data:
            return False
        self.bytes_in += len(data)
        self.buf += data
        return True

    def read_head(self):
        """Read up to and including the blank line. Returns list of lines."""
        while HEAD_END not in self.buf:
            if len(self.buf) > MAX_HEAD:
                raise HTTPError(400, "header block too large")
            if not self._fill():
                if self.buf.strip():
                    raise HTTPError(400, "connection closed mid-header")
                raise ConnectionClosed()
        head, self.buf = self.buf.split(HEAD_END, 1)
        # tolerate leading empty lines (RFC 7230 3.5)
        text = head.decode("latin-1").lstrip("\r\n")
        return text.split("\r\n")

    def read_exact(self, n):
        while len(self.buf) < n:
            if not self._fill():
                raise HTTPError(400, "connection closed mid-body")
        data, self.buf = self.buf[:n], self.buf[n:]
        return data

    def read_until_close(self):
        while self._fill():
            pass
        data, self.buf = self.buf, b""
        return data

    def read_line(self):
        while CRLF not in self.buf:
            if not self._fill():
                raise HTTPError(400, "connection closed mid-chunk")
        line, self.buf = self.buf.split(CRLF, 1)
        return line

    def read_chunked(self):
        """Decode Transfer-Encoding: chunked (needed when talking to real servers)."""
        out = []
        while True:
            size_line = self.read_line().split(b";")[0].strip()
            size = int(size_line, 16)
            if size == 0:
                while self.read_line() != b"":   # trailers
                    pass
                return b"".join(out)
            out.append(self.read_exact(size))
            self.read_exact(2)  # CRLF after chunk

    def send(self, data):
        self.sock.sendall(data)
        self.bytes_out += len(data)


def parse_headers(lines):
    h = Headers()
    for line in lines:
        if not line:
            continue
        if ":" not in line:
            raise HTTPError(400, f"bad header line: {line!r}")
        k, v = line.split(":", 1)
        h.add(k.strip(), v.strip())
    return h


def read_request(conn, max_body=10 * 1024 * 1024):
    lines = conn.read_head()
    parts = lines[0].split()
    if len(parts) != 3:
        raise HTTPError(400, f"bad request line: {lines[0]!r}")
    method, target, version = parts
    if not version.startswith("HTTP/1."):
        raise HTTPError(505)
    headers = parse_headers(lines[1:])
    if version == "HTTP/1.1" and "Host" not in headers:
        raise HTTPError(400, "HTTP/1.1 request without Host header")
    body = b""
    if (headers.get("Transfer-Encoding") or "").lower() == "chunked":
        body = conn.read_chunked()
    elif headers.get("Content-Length") is not None:
        try:
            n = int(headers.get("Content-Length"))
        except ValueError:
            raise HTTPError(400, "bad Content-Length")
        if n > max_body:
            raise HTTPError(413)
        body = conn.read_exact(n)
    elif method == "POST":
        raise HTTPError(411)
    return Request(method, target, version, headers, body)


def read_response(conn, request_method="GET"):
    lines = conn.read_head()
    parts = lines[0].split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/"):
        raise HTTPError(502, f"bad status line: {lines[0]!r}")
    version, status = parts[0], int(parts[1])
    reason = parts[2] if len(parts) > 2 else ""
    headers = parse_headers(lines[1:])
    body = b""
    # 1xx, 204, 304 and responses to HEAD never have a body (RFC 7230 3.3.3)
    no_body = request_method == "HEAD" or status in (204, 304) or 100 <= status < 200
    if not no_body:
        if (headers.get("Transfer-Encoding") or "").lower() == "chunked":
            body = conn.read_chunked()
        elif headers.get("Content-Length") is not None:
            body = conn.read_exact(int(headers.get("Content-Length")))
        else:
            body = conn.read_until_close()
    return Response(version, status, reason, headers, body)


def connect(host, port, timeout=30):
    """Open a TCP connection; returns (socket, seconds spent in the handshake)."""
    t0 = time.perf_counter()
    s = socket.create_connection((host, port), timeout=timeout)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return s, time.perf_counter() - t0


def split_url(url):
    """'http://10.0.3.10:8080/a/b?q' -> ('10.0.3.10', 8080, '/a/b?q')."""
    if not url.startswith("http://"):
        raise HTTPError(400, f"only http:// URLs are supported: {url}")
    rest = url[len("http://"):]
    hostport, _, path = rest.partition("/")
    path = "/" + path
    host, _, port = hostport.partition(":")
    return host, int(port or 80), path
