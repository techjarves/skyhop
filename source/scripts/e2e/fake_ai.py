"""A stand-in AI for end-to-end tests: speaks the OpenAI-compatible API on this computer only.

It passes the setup check, then plays one fixed task: click a text editor at a given point, type a
line, and finish. It proves setup, screenshots, streaming, clicking and typing, not intelligence.

    python fake_ai.py PORT X Y        X, Y: where to click, in the screenshot's own pixels
"""
import base64
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, X, Y = (int(v) for v in sys.argv[1:4])
LINE = "Hello from Skyhop, typed for real."


def call(name, **args):
    return {"index": 0, "id": f"call_{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def send(self, body: bytes, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send(json.dumps({"object": "list", "data": [{"id": "fake-vision", "object": "model"}]}).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages, names = request["messages"], [t["function"]["name"] for t in request.get("tools") or []]
        images = [p["image_url"]["url"] for m in messages if isinstance(m.get("content"), list)
                  for p in m["content"] if p.get("type") == "image_url"]
        done = sum(m["role"] == "tool" for m in messages)
        if images:  # what the AI was shown last, for the test to look at
            with open("last-seen.jpg", "wb") as f:
                f.write(base64.b64decode(images[-1].split(",", 1)[1]))
        if names == ["report_color"]:
            calls, text = [call("report_color", color="green")], None
        elif done == 0:
            calls, text = [call("click", x=X, y=Y)], None
        elif done == 1:
            calls, text = [call("type_text", text=LINE)], None
        else:
            calls, text = [], "I typed a line in your editor."
        print(f"request: {len(messages)} messages, {len(images)} pictures -> {calls[0]['function']['name'] if calls else 'answer'}", flush=True)
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = calls
        if not request.get("stream"):
            self.send(json.dumps({"id": "1", "object": "chat.completion", "created": 0, "model": "fake-vision",
                                  "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}).encode())
            return
        chunk = lambda delta, end=None: "data: " + json.dumps({"id": "1", "object": "chat.completion.chunk", "created": 0,
            "model": "fake-vision", "choices": [{"index": 0, "delta": delta, "finish_reason": end}]}) + "\n\n"
        self.send((chunk(message) + chunk({}, "tool_calls" if calls else "stop") + "data: [DONE]\n\n").encode(), "text/event-stream")


ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
