import importlib.util
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "tools", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


usage_json = load("usage_json")
gateway = load("gateway_proxy")


class UsageJson(unittest.TestCase):
    def line(self, at, served, prompt, completion, cached=0, cost=0.01):
        return json.dumps({"t": at, "requested": "haiku", "served": served, "prompt_tokens": prompt,
                           "completion_tokens": completion, "cached_tokens": cached, "cost_usd": cost})

    def test_sums_per_model_and_splits_the_cached_part(self):
        lines = [self.line("2026-12-15T01:00:00Z", "model-a", 1000, 50, 400, 0.01),
                 self.line("2026-12-15T02:00:00Z", "model-a", 2000, 70, 0, 0.02),
                 self.line("2026-12-15T03:00:00Z", "model-b", 500, 10, 0, 0.5)]
        models = usage_json.summarise(lines, seats=4)
        a = models["model-a"]
        self.assertEqual((a["input"], a["cache_read"], a["output"], a["calls"]), (2600, 400, 120, 2))
        self.assertEqual((a["first"], a["last"]), ("2026-12-15T01:00:00Z", "2026-12-15T02:00:00Z"))
        self.assertAlmostEqual(a["cost_usd"], 0.03)
        self.assertEqual(models["model-b"]["calls"], 1)

    def test_window_and_blank_lines(self):
        lines = [self.line("2026-12-14T23:00:00Z", "m", 10, 1), "", self.line("2026-12-15T00:30:00Z", "m", 20, 2)]
        models = usage_json.summarise(lines, since="2026-12-15T00:00:00Z")
        self.assertEqual(models["m"]["calls"], 1)
        self.assertEqual(models["m"]["input"], 20)

    def test_a_call_without_counts_counts_as_zero_tokens(self):
        models = usage_json.summarise([json.dumps({"t": "2026-12-15T00:00:00Z", "requested": "x"})])
        self.assertEqual(models["x"]["output"], 0)
        self.assertEqual(models["x"]["calls"], 1)


class ParseUsage(unittest.TestCase):
    def test_stream_head_names_the_model_and_tail_has_usage(self):
        head = b'data: {"id":"c1","model":"claude-haiku-9","choices":[{"delta":{"content":"hi"}}]}\n\n'
        tail = (b'data: {"usage":{"prompt_tokens":1234,"completion_tokens":56,'
                b'"prompt_tokens_details":{"cached_tokens":200}},"cost_usd":0.002}\n\ndata: [DONE]\n\n')
        got = gateway.parse_usage(head, tail)
        self.assertEqual(got, {"served": "claude-haiku-9", "prompt_tokens": 1234,
                               "completion_tokens": 56, "cached_tokens": 200, "cache_write_tokens": None})

    def test_missing_figures_are_none(self):
        got = gateway.parse_usage(b"data: one\n\n", b"data: two\n\n")
        self.assertEqual(got, {"served": None, "prompt_tokens": None, "completion_tokens": None,
                               "cached_tokens": None, "cache_write_tokens": None})

    def test_cache_write_tokens_are_read_when_the_engine_reports_them(self):
        tail = b'data: {"usage":{"prompt_tokens":900,"completion_tokens":5,"cache_read_tokens":300,"cache_write_tokens":100}}\n\n'
        self.assertEqual(gateway.parse_usage(b"", tail)["cache_write_tokens"], 100)


if __name__ == "__main__":
    unittest.main()


class UsageLogWrittenByTheProxy(unittest.TestCase):
    def test_an_answered_call_appends_one_line_and_an_error_appends_none(self):
        import http.client
        import tempfile
        import test_gateway_proxy as base
        upstream = base.serve(base.Upstream)
        log = tempfile.NamedTemporaryFile("r", suffix=".jsonl", delete=False)
        proxy = base.serve(gateway.make_handler("http://127.0.0.1:%d/v1" % upstream.server_address[1], "real-key",
                                                "cost_usd", (), log.name))
        try:
            for path in ("/v1/stream", "/v1/fail"):
                conn = http.client.HTTPConnection("127.0.0.1", proxy.server_address[1], timeout=10)
                conn.request("POST", path, body=json.dumps({"model": "haiku"}))
                conn.getresponse().read()
            lines = open(log.name, encoding="utf-8").read().splitlines()
        finally:
            proxy.shutdown()
            upstream.shutdown()
            os.unlink(log.name)
        self.assertEqual(len(lines), 1)
        call = json.loads(lines[0])
        self.assertEqual((call["requested"], call["cost_usd"]), ("haiku", 1.5))
        self.assertNotIn("real-key", lines[0])
