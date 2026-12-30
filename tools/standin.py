"""A stand-in for an official host, for tests: a local server that answers what a test tells it to.

    with StandIn(lambda request: (200, {}, b'[]')) as host:
        fetcher.fetch(host.url('/path'))
    host.requests            # every request it was sent, in order

The answer function is given a Request (method, path, headers with lower-case
names, body) and returns (status, headers, body). A body of CUT_SHORT sends
half of what the headers promise and closes the connection. No test that uses
this sends anything to a real host.
"""
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CUT_SHORT = object()


class Request:
    def __init__(self, method, path, headers, body, host):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body
        self.host = host        # the name the client asked for, without the port
        self.started = time.monotonic()
        self.ended = None


class StandIn:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []
        self.in_flight = 0
        self.most_in_flight = 0
        self._lock = threading.Lock()
        standin = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.0'

            def handle_one(self):
                length = int(self.headers.get('Content-Length') or 0)
                request = Request(self.command, self.path, {k.lower(): v for k, v in self.headers.items()},
                                  self.rfile.read(length) if length else b'', (self.headers.get('Host') or '').rsplit(':', 1)[0])
                with standin._lock:
                    standin.requests.append(request)
                    standin.in_flight += 1
                    standin.most_in_flight = max(standin.most_in_flight, standin.in_flight)
                try:
                    try:
                        status, headers, body = standin.answer(request)
                    finally:
                        # Counted out before the response is written: the client may send its next request the
                        # moment it has read this one.
                        with standin._lock:
                            standin.in_flight -= 1
                            request.ended = time.monotonic()
                    cut = body is CUT_SHORT
                    body = b'x' * 10 if cut else body
                    self.send_response(status)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header('Content-Length', str(len(body) * 2 if cut else len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            do_GET = do_POST = do_PUT = do_PATCH = do_CONNECT = handle_one

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)

    def url(self, path='/', host='127.0.0.1'):
        """`host` may be 'localhost': the same server under a second name."""
        return f'http://{host}:{self.port}{path}'

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(5)


def run_off_the_runner(script, *args):
    """Run a script of this repository as a person at a laptop would: with no runner variable set.

    Returns (exit status, what it printed, the connections it tried to make). Every address is reached through
    a proxy that is a stand-in here and lets nothing on, so nothing leaves this machine whatever the script does."""
    env = {name: value for name, value in os.environ.items() if not name.startswith('GITHUB_') and not name.lower().endswith('_proxy')}
    with StandIn(lambda request: (403, {}, b'')) as proxy:
        env.update(http_proxy=proxy.url(''), https_proxy=proxy.url(''))
        done = subprocess.run([sys.executable, script, *args], cwd=Path(__file__).resolve().parents[1], env=env,
                              capture_output=True, text=True, timeout=25)
        return done.returncode, done.stdout + done.stderr, [f'{r.method} {r.path}' for r in proxy.requests]


def closed_port():
    """An address on this machine that refuses connections."""
    import socket
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return f'http://127.0.0.1:{s.getsockname()[1]}/'
