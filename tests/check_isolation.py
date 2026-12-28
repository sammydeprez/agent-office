"""Run by hand after an update of Claude Code: python3 tests/check_isolation.py

Checks with the installed `claude` that a message cannot pull a file of this computer into the call
(see `dump` and `ask_claude` in pm/judge.py). Nothing goes to Claude: a stub on this computer takes
the requests, and the command gets a dummy key and an empty home folder. Prints "isolated", or what is wrong.
"""
import json
import os
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pm import judge  # noqa: E402

CUSTOMER = {"name": "Acme", "model": "sonnet", "level": "draft"}
run_command = judge.subprocess.run


class Stub(BaseHTTPRequestHandler):
    """Keeps what is posted, and answers with an error, on which the command soon gives up. Refuses to be a proxy."""

    def do_POST(self):
        self.server.bodies.append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        answer = b'{"type": "error", "error": {"type": "invalid_request_error", "message": "stub"}}'
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *args):
        pass


def without_lock(command, env, **more):
    return run_command(command, env={k: v for k, v in env.items() if k != "CLAUDE_CODE_DISABLE_ATTACHMENTS"}, **more)


def call(defended):
    """One call with a message that names a file: (the requests with that message, all requests, the marker
    in the file, the error of the call)."""
    word, marker, error = uuid.uuid4().hex, uuid.uuid4().hex, "no error"
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Stub) as server:
        server.bodies = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = Path(tmp).resolve()
        home, file = base / "home", base / "marker.txt"
        home.mkdir()
        file.write_text(marker + "\n")
        security = home / "security"        # Claude Code looks for a login in the Keychain with this command
        security.write_text("#!/bin/sh\nexit 44\n")
        security.chmod(0o755)
        url = "http://127.0.0.1:%d" % server.server_port
        # nothing else of the environment: it can hold a real account. Other addresses go to the stub as a proxy.
        env = {"PATH": "%s:%s" % (home, os.environ.get("PATH", "")), "HOME": str(home), "TMPDIR": str(home),
               "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "dummy",
               "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
               "HTTP_PROXY": url, "HTTPS_PROXY": url, "NO_PROXY": "127.0.0.1"}
        payload = {"new": [{"record": "r1", "author": "Anna", "text": "%s see @%s please" % (word, file)}]}
        try:
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(judge, "TIMEOUT", 60):
                if defended:
                    judge.ask_claude(CUSTOMER, payload, 0.1)
                else:
                    with mock.patch.object(judge, "dump", json.dumps), \
                            mock.patch.object(judge.subprocess, "run", without_lock):
                        judge.ask_claude(CUSTOMER, payload, 0.1)
        except judge.JudgeError as e:       # expected, as the stub gives no answer
            error = str(e)
        finally:
            server.shutdown()
        return [b for b in server.bodies if word.encode() in b], server.bodies, marker.encode(), error


def problem():
    """What is wrong, in one line, or "" when all is well."""
    sent, bodies, marker, error = call(defended=True)
    if not sent:
        return "no request with the message arrived (%s)" % error
    if any(marker in body for body in bodies):
        return "NOT isolated: a message pulled a file into the call"
    try:
        tools = {str(tool.get("name")) for body in bodies for tool in json.loads(body).get("tools") or []}
    except (ValueError, AttributeError):
        return "a request could not be read"
    if tools - {"StructuredOutput"}:
        return "NOT isolated: the call offers tools: " + ", ".join(sorted(tools))
    # the same with both defences off: the file has to show up now, or this check would miss a leak
    sent, bodies, marker, error = call(defended=False)
    if not any(marker in body for body in sent):
        return "this check no longer works: without the defences the file did not show up either (%s)" % error
    return ""


if __name__ == "__main__":
    wrong = problem()
    print(wrong or "isolated")
    sys.exit(1 if wrong else 0)
