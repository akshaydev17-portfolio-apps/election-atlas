#!/usr/bin/env python3
"""The sweep's plain HTTP client: it reads one host, a request at a time, with no browser.

    python3 frontend/sweep/plain-client.py

The sweep (mp-pages.mjs, `PlainClient`) starts it and talks to it over its standard
input and output, a JSON object a line. The browser draws every page; what the
browser asks of the host is asked here instead, and the answer handed back to it.
It asks the way backend/smoke.py and tools/check_provenance.py ask: Python's
urllib, a new connection for every request, and no header but the ones it is told
to send (its name, and the sign-in gate's service token when there is one).

The first line it is given says what it serves:

    {"origin": "https://preprod.example.com", "headers": {"user-agent": "…", …}, "timeout": 30, "workers": 8}

and every line after it is a request:

    {"id": 7, "method": "GET", "url": "https://preprod.example.com/elections/india/mp/?s=IN-WB&c=x"}

answered, in the order the answers arrive, with one of

    {"id": 7, "status": 200, "reason": "OK", "headers": [["content-type", "text/html"], …], "body": "<base64>"}
    {"id": 7, "failed": "refused", "why": "[Errno 61] Connection refused"}

It only reads: a method other than GET or HEAD is answered `failed`, and so is an
address that is not of `origin`, so the headers it carries cannot leave the host.
No redirect is followed: a redirect is an answer, and whoever asked decides where
to go next. Nothing is asked twice. Whoever starts it gives it no more requests at a time
than it has workers, and keeps the rest, so that none is left here to be sent after
they have stopped. It ends when its input ends, or when it is killed.
"""
import base64
import http.client
import json
import socket
import ssl
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

READS = ('GET', 'HEAD')
# Headers that describe the connection the answer came over, not the answer.
HOP_BY_HOP = ('connection', 'keep-alive', 'transfer-encoding')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer to hand back, never a request to follow."""

    def redirect_request(self, *args, **kwargs):
        return None


def origin_of(url):
    u = urlsplit(url)
    return f'{u.scheme}://{u.netloc}'.lower()


def failure(error):
    """Why a request got no answer, as one of the words the sweep knows: refused, reset, closed, timeout, name or failed."""
    reason = getattr(error, 'reason', error)
    for kind, word in ((ConnectionRefusedError, 'refused'), (http.client.RemoteDisconnected, 'closed'), (ConnectionResetError, 'reset'),
                       (socket.timeout, 'timeout'), (socket.gaierror, 'name'), (http.client.IncompleteRead, 'closed'),
                       (ConnectionAbortedError, 'closed'), (BrokenPipeError, 'closed')):
        if isinstance(reason, kind):
            return word
    return 'failed'


class Client:
    """GET and HEAD requests to one origin, each on its own connection, with the headers it was made with and no others."""

    def __init__(self, origin, headers, timeout):
        self.origin = origin.lower()
        self.headers = dict(headers)
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_NoRedirect)

    def ask(self, method, url):
        if method not in READS:
            return {'failed': 'failed', 'why': f'this client only reads: no {method}'}
        if origin_of(url) != self.origin:
            return {'failed': 'failed', 'why': f'this client asks {self.origin} and no other host'}
        try:
            try:
                r = self.opener.open(urllib.request.Request(url, headers=self.headers, method=method), timeout=self.timeout)
            except urllib.error.HTTPError as e:
                r = e  # an error status is an answer too, and its body can be cut short like any other
            with r:
                body = r.read()
                headers = [[k.lower(), v] for k, v in r.headers.items() if k.lower() not in HOP_BY_HOP]
                encoding = (r.headers.get('content-encoding') or 'identity').strip().lower()
                if encoding != 'identity':
                    # urllib asks for no compression and undoes none: a body handed on as it is would not be the file
                    return {'failed': 'failed', 'why': f'the answer is compressed ({encoding}), which was not asked for'}
                return {'status': r.status, 'reason': r.reason or '', 'headers': headers, 'body': base64.b64encode(body).decode('ascii')}
        except (urllib.error.URLError, OSError, http.client.HTTPException, ssl.SSLError) as e:
            return {'failed': failure(e), 'why': str(getattr(e, 'reason', e))}


def main(lines=sys.stdin, out=sys.stdout):
    first = json.loads(lines.readline())
    client = Client(first['origin'], first['headers'], first.get('timeout', 30))
    writing = threading.Lock()

    def answer(request):
        try:
            result = client.ask(request.get('method', 'GET'), request['url'])
        except Exception as e:  # whatever went wrong, the one who asked is waiting for a line
            result = {'failed': 'failed', 'why': f'{type(e).__name__}: {e}'}
        with writing:
            out.write(json.dumps({'id': request['id'], **result}) + '\n')
            out.flush()

    with ThreadPoolExecutor(max_workers=first.get('workers', 8)) as pool:
        for line in lines:
            if line.strip():
                pool.submit(answer, json.loads(line))


if __name__ == '__main__':
    main()
