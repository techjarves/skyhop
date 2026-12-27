"""Model lists, against a small local server that answers like the real ones."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from skyhop import llm
from skyhop.config import Config
from test_engine import Shell


@pytest.fixture
def provider():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        status, models = 200, []

        def log_message(self, *_):
            pass

        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            body = json.dumps({"data": self.models} if self.status == 200 else {"error": {"message": "no"}}).encode()
            self.send_response(self.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Handler, f"http://127.0.0.1:{server.server_port}/v1", seen
    server.shutdown()


def test_the_newest_models_come_first_and_ones_that_cannot_chat_are_left_out(provider):
    handler, url, _ = provider
    handler.models = [{"id": "old", "created": 1}, {"id": "text-embedding-3", "created": 9}, {"id": "new", "created": 5}]
    assert llm.list_models(url, "dummy") == ["new", "old"]


def test_anthropic_gets_the_headers_its_model_list_needs(provider, monkeypatch):
    handler, url, seen = provider
    handler.models = [{"id": "claude-b", "created_at": "2026-12-01T00:00:00Z"}, {"id": "claude-a"}]
    monkeypatch.setattr(llm, "urlparse", lambda _: type("U", (), {"hostname": "api.anthropic.com"}))
    assert llm.list_models(url, "dummy") == ["claude-b", "claude-a"]  # in the order it gave them
    headers = {k.lower(): v for k, v in seen[0][1].items()}
    assert headers["anthropic-version"] and headers["x-api-key"] == "dummy"


def test_other_providers_do_not_get_them(provider):
    _, url, seen = provider
    llm.list_models(url, "dummy")
    assert "x-api-key" not in {k.lower() for k in seen[0][1]}


@pytest.mark.parametrize("status, words", [(401, "did not accept this key"), (404, "no model list")])
def test_a_list_that_cannot_be_fetched_says_why(provider, status, words):
    handler, url, _ = provider
    handler.status = status
    shell = Shell(cfg=Config(provider="acme", base_url=url, model="m"))
    shell.send(type="models.list", id=1, provider="acme", base_url=url, api_key="dummy")
    answer = shell.reply_to(1)
    assert answer["ok"] is False and words in answer["error"]
