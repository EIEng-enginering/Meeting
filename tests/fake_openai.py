"""A stand-in for the two OpenAI calls, on 127.0.0.1. It records what it was sent."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_KEY = "sk-test-0000000000000000000000WXYZ"


def reply_text(obj, status="completed", extra=None):
    body = {"status": status, "error": None, "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            "output": [{"type": "reasoning", "content": []}, {"type": "message", "content": [{"type": "output_text", "text": json.dumps(obj)}]}]}
    body.update(extra or {})
    return 200, body


class FakeOpenAI:
    def __init__(self, responder=None):
        self.requests, self.responder, self.fail_next = [], responder, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, status, body, headers=()):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for name, value in headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def handle_one(self, method):
                body = None
                if method == "POST":
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append((method, self.path, self.headers.get("Authorization"), body))
                if fake.fail_next:
                    status, payload = fake.fail_next.pop(0)
                    if status == 302:
                        return self.send(302, {}, [("Location", payload)])
                    return self.send(status, payload)
                if self.headers.get("Authorization") != "Bearer " + GOOD_KEY:
                    return self.send(401, {"error": {"message": "Incorrect API key provided: sk-bad***", "code": "invalid_api_key"}})
                if method == "GET" and self.path == "/v1/models":
                    return self.send(200, {"object": "list", "data": [
                        {"id": "text-model-old", "created": 1}, {"id": "text-model-new", "created": 3},
                        {"id": "something-embedding", "created": 5}, {"id": "speech-tts", "created": 4}]})
                if method == "POST" and self.path == "/v1/responses":
                    return self.send(*fake.responder(body))
                self.send(404, {"error": {"code": "not_found"}})

            def do_GET(self):
                self.handle_one("GET")

            def do_POST(self):
                self.handle_one("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
