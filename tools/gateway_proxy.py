#!/usr/bin/env python3
"""A local pass-through to an OpenAI-compatible model gateway that holds the API key.

The coding agents in a factory run shell commands, so anything in their environment can end
up in the room transcript. This proxy keeps the key out of their reach: the agents call
http://127.0.0.1:PORT/v1 with any placeholder key, and the proxy replaces the Authorization
header with the real key, which it reads from its own environment and never writes anywhere.

Environment:
  GATEWAY_BASE_URL   upstream base URL, for example https://models.example.com/v1
  GATEWAY_API_KEY    the key the upstream expects as a bearer token

Usage: python3 tools/gateway_proxy.py [--port 8787]

Standard library only. Streaming responses (server-sent events) are passed through as they
arrive. Only paths under /v1/ are forwarded. No request or response body is logged.
"""
import argparse
import http.client
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "host", "content-length", "authorization",
    "accept-encoding",
}


def make_handler(upstream_base, api_key):
    parts = urllib.parse.urlsplit(upstream_base)
    scheme, host, base_path = parts.scheme, parts.netloc, parts.path.rstrip("/")

    class Handler(BaseHTTPRequestHandler):
        server_version = "gateway-proxy/1"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

        def _forward(self):
            if not self.path.startswith("/v1/"):
                self.send_error(404, "only /v1/ is forwarded")
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            headers["Authorization"] = "Bearer " + api_key
            headers["Accept-Encoding"] = "identity"
            target = base_path + self.path[len("/v1"):]
            conn_class = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = conn_class(host, timeout=600)
            try:
                conn.request(self.command, target, body=body, headers=headers)
                response = conn.getresponse()
                self.send_response(response.status)
                for key, value in response.getheaders():
                    if key.lower() not in HOP_BY_HOP:
                        self.send_header(key, value)
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    chunk = response.read1(8192) if hasattr(response, "read1") else response.read(8192)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (OSError, http.client.HTTPException) as err:
                try:
                    self.send_error(502, "upstream error: %s" % type(err).__name__)
                except OSError:
                    pass
            finally:
                conn.close()
            self.close_connection = True

        do_GET = do_POST = do_PUT = do_DELETE = _forward

    return Handler


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)
    base = os.environ.get("GATEWAY_BASE_URL", "")
    key = os.environ.get("GATEWAY_API_KEY", "")
    if not base or not key:
        print("set GATEWAY_BASE_URL and GATEWAY_API_KEY in the environment", file=sys.stderr)
        return 2
    server = ThreadingHTTPServer((args.host, args.port), make_handler(base, key))
    print("gateway proxy listening on %s:%d, forwarding to %s" % (args.host, args.port, urllib.parse.urlsplit(base).netloc), file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
