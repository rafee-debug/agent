"""Small TLS ingress for the scheduled worker. Never return its bearer or tunnel URL."""
import base64
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time
from urllib.parse import parse_qs, urlsplit

from lab_ui import offline_page
from operations import heartbeat_status


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, body=b"", kind="text/plain", headers=()):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # Keep the Origin header on same-origin browser form submissions.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        if not secrets.compare_digest(self.headers.get("Authorization", "").encode(), self.server.auth):
            return self.respond(401, headers=[("WWW-Authenticate", 'Basic realm="HelioLoop"')])
        if self.command == "POST" and self.headers.get("Origin") != "https://" + self.headers["Host"]:
            return self.respond(403)
        url = urlsplit(self.path)
        if url.path not in ("/", "/paper", "/status", "/archive", "/finding", "/mission-feed", "/lab-live.js"):
            return self.respond(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return self.respond(400)
        if self.headers.get("Transfer-Encoding") or not 0 <= size <= 6_000_000:
            return self.respond(413)
        record = self.server.registry.get("worker")
        status = heartbeat_status(record, time.time())
        if status["state"] != "running":
            if self.command == "GET" and url.path == "/":
                view = parse_qs(url.query).get("view", ["overview"])[0]
                policy = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
                return self.respond(200, offline_page(view, status).encode(), "text/html; charset=utf-8",
                                    [("Content-Security-Policy", policy)])
            return self.respond(200 if self.command == "GET" else 503, json.dumps(status).encode(), "application/json")
        tunnel = urlsplit(record["url"])
        if tunnel.scheme != "https" or not tunnel.hostname:
            return self.respond(503)
        conn = HTTPSConnection(tunnel.hostname, tunnel.port, timeout=45)
        try:
            conn.request(self.command, self.path, body=self.rfile.read(size), headers={
                "X-Lab-Tunnel": record["token"], "Content-Type": self.headers.get("Content-Type", "")})
            upstream = conn.getresponse()
            headers = [(k, v) for k, v in upstream.getheaders()
                       if k.lower() in ("content-security-policy", "content-disposition", "location")]
            self.respond(upstream.status, upstream.read(), upstream.getheader("Content-Type", "text/plain"), headers)
        except OSError:
            self.respond(503, b"Worker unreachable. Check the next heartbeat.")
        finally:
            conn.close()

    do_GET = do_POST = handle_request


def serve(port, registry, password, host="0.0.0.0"):
    if len(password) < 32 or not password.isascii() or not password.isprintable():
        raise ValueError("Set a strong printable dashboard password of 32 or more ASCII characters")
    server = ThreadingHTTPServer((host, port), Gateway)
    server.auth = b"Basic " + base64.b64encode(("lab:" + password).encode())
    server.registry = registry
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
