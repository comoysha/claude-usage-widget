#!/usr/bin/env python3
"""Serve the phone summary only on loopback, behind Tailscale Serve."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import mobile_usage

TEXT_PATHS = ("/", "/usage", "/usage/")
JSON_PATHS = ("/json", "/json/", "/usage/json", "/usage/json/")


def wants_json(parsed, accept=""):
    """Return True if the request targets a JSON endpoint, query, or Accept header."""
    if parsed.path in JSON_PATHS:
        return True
    params = parse_qs(parsed.query)
    if any(value.lower() == "json" for value in params.get("format", [])):
        return True
    media_types = [
        part.split(";", 1)[0].strip().lower()
        for part in (accept or "").split(",")
    ]
    return "application/json" in media_types


def build_response(path, accept="", now=None):
    """Build (status_code, content_type, body_bytes) for a GET request."""
    parsed = urlsplit(path)
    if parsed.path not in TEXT_PATHS and parsed.path not in JSON_PATHS:
        return 404, None, b""
    if wants_json(parsed, accept):
        body = (json.dumps(mobile_usage.summary_payload(now=now), ensure_ascii=False) + "\n").encode("utf-8")
        return 200, "application/json; charset=utf-8", body
    body = (mobile_usage.summary(now=now) + "\n").encode("utf-8")
    return 200, "text/plain; charset=utf-8", body


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        status, content_type, body = build_response(
            self.path, self.headers.get("Accept", "")
        )
        if status != 200:
            self.send_error(status)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=41801)
    args = parser.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
