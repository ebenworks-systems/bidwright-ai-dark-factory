import http.client
import importlib.util
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("gateway_proxy", os.path.join(ROOT, "tools", "gateway_proxy.py"))
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)

SEEN = {}


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        SEEN["auth"] = self.headers.get("Authorization")
        SEEN["path"] = self.path
        SEEN["body"] = self.rfile.read(length)
        if self.path.endswith("/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for part in (b"data: one\n\n", b"data: two\n\n", b'data: {"usage": {}, "cost_usd": 1.5}\n\n'):
                self.wfile.write(part)
                self.wfile.flush()
                time.sleep(0.05)
            return
        if self.path.endswith("/headers"):
            payload = json.dumps({"deadline": self.headers.get("x-test-deadline")}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.endswith("/flaky"):
            SEEN["flaky"] = SEEN.get("flaky", 0) + 1
            code = 503 if SEEN["flaky"] <= SEEN.get("flaky_failures", 2) else 200
            payload = json.dumps({"error": "all providers failed"} if code == 503 else {"ok": True, "cost_usd": 0.5}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.endswith("/fail"):
            payload = json.dumps({"error": "overloaded, retry later (sent key real-key)"}).encode()
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        payload = json.dumps({"ok": True, "cost_usd": 0.25}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class GatewayProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream = serve(Upstream)
        base = "http://127.0.0.1:%d/v1" % cls.upstream.server_address[1]
        cls.proxy = serve(gateway.make_handler(base, "real-key"))
        cls.port = cls.proxy.server_address[1]
        cls.cost_proxy = serve(gateway.make_handler(base, "real-key", "cost_usd"))
        cls.cost_port = cls.cost_proxy.server_address[1]
        cls.null_proxy = serve(gateway.make_handler(base, "real-key", "", ("kimi",)))
        cls.null_port = cls.null_proxy.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.proxy.shutdown()
        cls.cost_proxy.shutdown()
        cls.null_proxy.shutdown()
        cls.upstream.shutdown()

    def post_null(self, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.null_port, timeout=10)
        conn.request("POST", "/v1/chat/completions", body=body)
        conn.getresponse().read()
        return SEEN["body"]

    def test_temperature_becomes_null_for_a_listed_model(self):
        sent = self.post_null(b'{"model": "provider/Kimi-K3", "temperature": 0.7, "messages": []}')
        self.assertEqual(json.loads(sent), {"model": "provider/Kimi-K3", "temperature": None, "messages": []})

    def test_null_temperature_is_added_when_the_request_has_none(self):
        sent = self.post_null(b'{"model": "kimi-k3", "messages": []}')
        self.assertIn('"temperature": null', sent.decode())

    def test_an_unlisted_model_keeps_its_body_byte_for_byte(self):
        body = b'{"model": "gpt-oss-120b",  "temperature": 0.2}'
        self.assertEqual(self.post_null(body), body)

    def test_a_body_that_is_not_json_passes_untouched(self):
        self.assertEqual(self.post_null(b"not json"), b"not json")

    def post(self, path, headers=None, body=b"{}"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", path, body=body, headers=headers or {})
        return conn.getresponse()

    def test_key_is_replaced_and_body_passes(self):
        response = self.post("/v1/chat/completions", {"Authorization": "Bearer placeholder"}, b'{"a": 1}')
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["ok"], True)
        self.assertEqual(SEEN["auth"], "Bearer real-key")
        self.assertEqual(SEEN["path"], "/v1/chat/completions")
        self.assertEqual(SEEN["body"], b'{"a": 1}')

    def test_cost_header_adds_up(self):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stderr(buffer):
            for _ in range(2):
                conn = http.client.HTTPConnection("127.0.0.1", self.cost_port, timeout=10)
                conn.request("POST", "/v1/chat/completions", body=b"{}")
                conn.getresponse().read()
        self.assertIn("cost 0.250000 total 0.5000 over 2 calls", buffer.getvalue())

    def test_cost_line_ends_with_the_model_the_request_named(self):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stderr(buffer):
            for body in (b'{"model": "engine/haiku", "messages": []}', b"not json"):
                conn = http.client.HTTPConnection("127.0.0.1", self.cost_port, timeout=10)
                conn.request("POST", "/v1/chat/completions", body=body)
                conn.getresponse().read()
        lines = [line for line in buffer.getvalue().splitlines() if line.startswith("cost ")]
        self.assertTrue(lines[0].endswith(" model engine/haiku"), lines[0])
        self.assertTrue(lines[1].endswith(" model unknown"), lines[1])

    def test_an_error_answer_is_logged_with_the_key_masked(self):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stderr(buffer):
            conn = http.client.HTTPConnection("127.0.0.1", self.cost_port, timeout=10)
            conn.request("POST", "/v1/fail", body=b'{"model": "engine/x"}')
            response = conn.getresponse()
            self.assertEqual(response.status, 503)
            response.read()
        logged = buffer.getvalue()
        self.assertIn("error 503 model engine/x: ", logged)
        self.assertIn("overloaded, retry later", logged)
        self.assertNotIn("real-key", logged)

    def test_cost_is_read_from_the_end_of_a_stream(self):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stderr(buffer):
            conn = http.client.HTTPConnection("127.0.0.1", self.cost_port, timeout=10)
            conn.request("POST", "/v1/stream", body=b"{}")
            conn.getresponse().read()
        self.assertIn("cost 1.500000", buffer.getvalue())

    def test_stream_arrives_in_pieces(self):
        response = self.post("/v1/stream")
        self.assertEqual(response.status, 200)
        self.assertTrue(response.read().startswith(b"data: one\n\ndata: two\n\n"))

    def test_other_paths_are_refused(self):
        response = self.post("/admin/keys")
        self.assertEqual(response.status, 404)

    def test_missing_environment_exits_two(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GATEWAY_")}
        old = os.environ.copy()
        os.environ.clear()
        os.environ.update(env)
        try:
            self.assertEqual(gateway.main(["--port", "0"]), 2)
        finally:
            os.environ.clear()
            os.environ.update(old)


if __name__ == "__main__":
    unittest.main()


class Retry(unittest.TestCase):
    def ask(self, proxy_port):
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=10)
        conn.request("POST", "/v1/flaky", body=json.dumps({"model": "haiku"}))
        response = conn.getresponse()
        return response.status, response.read()

    def test_a_busy_upstream_is_asked_again_and_only_the_last_answer_reaches_the_agent(self):
        upstream = serve(Upstream)
        waits = []
        base = "http://127.0.0.1:%d/v1" % upstream.server_address[1]
        proxy = serve(gateway.make_handler(base, "real-key", "", (), "", 3, waits.append))
        try:
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 2
            status, body = self.ask(proxy.server_address[1])
            self.assertEqual(status, 200)
            self.assertEqual(SEEN["flaky"], 3)
            self.assertEqual(waits, [2, 4])
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 9
            status, body = self.ask(proxy.server_address[1])
            self.assertEqual(status, 503)
            self.assertEqual(SEEN["flaky"], 4)
        finally:
            proxy.shutdown()
            upstream.shutdown()

    def test_without_retries_the_first_503_is_the_answer(self):
        upstream = serve(Upstream)
        proxy = serve(gateway.make_handler("http://127.0.0.1:%d/v1" % upstream.server_address[1], "real-key"))
        try:
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 1
            self.assertEqual(self.ask(proxy.server_address[1])[0], 503)
            self.assertEqual(SEEN["flaky"], 1)
        finally:
            proxy.shutdown()
            upstream.shutdown()


class ExtraHeaders(unittest.TestCase):
    def ask(self, proxy_port, headers):
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=10)
        conn.request("POST", "/v1/headers", body=json.dumps({"model": "haiku"}), headers=headers)
        return json.loads(conn.getresponse().read())["deadline"]

    def test_a_configured_header_is_added_unless_the_caller_sent_its_own(self):
        upstream = serve(Upstream)
        base = "http://127.0.0.1:%d/v1" % upstream.server_address[1]
        proxy = serve(gateway.make_handler(base, "real-key", "", (), "", 0, time.sleep, (("X-Test-Deadline", "150"),)))
        try:
            self.assertEqual(self.ask(proxy.server_address[1], {}), "150")
            self.assertEqual(self.ask(proxy.server_address[1], {"x-test-deadline": "20"}), "20")
        finally:
            proxy.shutdown()
            upstream.shutdown()


class CaptureFailures(unittest.TestCase):
    def test_a_request_that_ends_in_a_server_error_is_kept(self):
        import os
        import tempfile
        upstream = serve(Upstream)
        base = "http://127.0.0.1:%d/v1" % upstream.server_address[1]
        with tempfile.TemporaryDirectory() as directory:
            proxy = serve(gateway.make_handler(base, "real-key", "", (), "", 0, time.sleep, (), directory))
            try:
                SEEN["flaky"], SEEN["flaky_failures"] = 0, 5
                conn = http.client.HTTPConnection("127.0.0.1", proxy.server_address[1], timeout=10)
                conn.request("POST", "/v1/flaky", body=json.dumps({"model": "haiku", "marker": "kept"}))
                self.assertEqual(conn.getresponse().status, 503)
                files = os.listdir(directory)
                self.assertEqual(len(files), 1)
                self.assertIn(b"kept", open(os.path.join(directory, files[0]), "rb").read())
                self.assertNotIn(b"real-key", open(os.path.join(directory, files[0]), "rb").read())
            finally:
                proxy.shutdown()
                upstream.shutdown()


class PatientStream(unittest.TestCase):
    def ask(self, proxy_port, stream=True):
        conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=20)
        conn.request("POST", "/v1/flaky", body=json.dumps({"model": "haiku", "stream": stream}))
        response = conn.getresponse()
        return response.status, response.read().decode()

    def handler(self, upstream, patience, wait):
        base = "http://127.0.0.1:%d/v1" % upstream.server_address[1]
        return serve(gateway.make_handler(base, "real-key", "", (), "", 0, wait, (), "", patience, 0.05))

    def test_a_streamed_call_waits_out_an_outage_and_then_gets_the_real_answer(self):
        upstream = serve(Upstream)
        proxy = self.handler(upstream, 30, lambda seconds: time.sleep(0.02))
        try:
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 3
            status, text = self.ask(proxy.server_address[1])
            self.assertEqual(status, 200)
            self.assertEqual(SEEN["flaky"], 4)
            self.assertIn('"ok": true', text)
            self.assertNotIn("gateway_upstream_unavailable", text)
        finally:
            proxy.shutdown()
            upstream.shutdown()

    def test_when_the_patience_runs_out_the_stream_ends_with_an_error_event(self):
        upstream = serve(Upstream)
        proxy = self.handler(upstream, 1, lambda seconds: time.sleep(0.6))
        try:
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 99
            status, text = self.ask(proxy.server_address[1])
            self.assertEqual(status, 200)
            self.assertIn("gateway_upstream_unavailable", text)
            self.assertTrue(text.rstrip().endswith("data: [DONE]"))
            self.assertIn(": waiting", text)
        finally:
            proxy.shutdown()
            upstream.shutdown()

    def test_a_call_that_does_not_ask_for_a_stream_gets_the_plain_status(self):
        upstream = serve(Upstream)
        proxy = self.handler(upstream, 30, lambda seconds: time.sleep(0.02))
        try:
            SEEN["flaky"], SEEN["flaky_failures"] = 0, 99
            self.assertEqual(self.ask(proxy.server_address[1], stream=False)[0], 503)
            self.assertEqual(SEEN["flaky"], 1)
        finally:
            proxy.shutdown()
            upstream.shutdown()
