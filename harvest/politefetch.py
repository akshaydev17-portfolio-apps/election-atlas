"""Polite requests to an official host, for the scheduled Harvesters.

    from harvest.politefetch import PoliteFetcher
    fetcher = PoliteFetcher()
    answer = fetcher.fetch('https://sansad.in/api_ls/...')            # GET
    answer = fetcher.fetch(url, body=b'{}', headers={'Content-Type': ...})  # POST

The rules, which every request made through a fetcher keeps:

  * One request at a time per host, and `gap` seconds (1.5) of silence after
    each answer before the next request to that host. Two hosts do not wait
    for each other. A host is the name in the address, whatever the port.
  * Every request names the client honestly. The string is the one value
    `client_string` of harvest/config.json and is written nowhere else.
  * A failed request is retried 3 times, 30, 60 and 120 seconds after the
    failures, or later if the host sent `Retry-After`. Nothing else is sent to
    that host while it waits. A request that still fails raises FetchFailed.
  * Five requests in a row that fail this way stop the run for that host:
    every later request to it raises HostStopped and nothing is sent. The same
    happens at once when the host asks, with `Retry-After`, for a longer wait
    than `longest_wait` seconds.

What counts as failed: no complete answer (refused, timed out, cut short, a
certificate this machine does not trust, a body over `max_bytes`), or a status
other than 2xx. Only the kinds a second try can cure are retried: no complete
answer, 408, 429 and 5xx. Any other status (403, 404, a redirect, which is
never followed), an untrusted certificate and an oversized body fail at once,
and count towards the five.

A 2xx answer is returned whatever is in it. An empty list with status 200 is
an answer, not a failure: what it means is the caller's to decide.

Standard library only. Python reads its trusted certificates from the file
named by SSL_CERT_FILE when that is set.
"""
import email.utils
import http.client
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / 'config.json'

GAP = 1.5
RETRY_WAITS = (30, 60, 120)
FAILED_IN_A_ROW = 5
LONGEST_WAIT = 600
TIMEOUT = 90
MAX_BYTES = 64 * 1024 * 1024
RETRIED_STATUSES = (408, 429)


def client_string(config=CONFIG):
    """How the Harvesters name themselves to a host: `client_string` of harvest/config.json."""
    value = json.loads(Path(config).read_text(encoding='utf-8')).get('client_string')
    if not isinstance(value, str) or not value.strip() or value != value.strip() or not value.isprintable():
        raise ValueError(f'{config}: client_string must be one line of text, got {value!r}')
    return value


class Answer:
    """One 2xx answer, or the last answer of a request that failed."""

    def __init__(self, url, status, headers, body, seconds, attempts):
        self.url = url
        self.status = status
        self.headers = headers
        self.body = body
        self.seconds = seconds      # the last attempt alone: request sent to body read
        self.attempts = attempts

    def header(self, name, default=None):
        return self.headers.get(name.lower(), default)


class FetchFailed(RuntimeError):
    """The request failed and its retries, if it had any, are used up.

    `status` is the last status the host gave, or None when no complete answer
    came; `answer` is that last answer when there was one; `reason` says what
    happened in a few words."""

    def __init__(self, host, url, reason, status=None, answer=None, attempts=1, seconds=None):
        super().__init__(f'{host}: {reason} after {attempts} attempt{"s" if attempts != 1 else ""}: {url}')
        self.host = host
        self.url = url
        self.reason = reason
        self.status = status
        self.answer = answer
        self.attempts = attempts
        self.seconds = seconds


class HostStopped(RuntimeError):
    """The run has stopped for this host. Nothing was sent."""

    def __init__(self, host, why):
        super().__init__(f'{host}: stopped for this run, nothing sent ({why})')
        self.host = host
        self.why = why


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer to report, not an address to follow to a host nobody asked for."""

    def redirect_request(self, *args, **kwargs):
        return None


class _Host:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_at = None
        self.failed_in_a_row = 0
        self.stopped = None


def _retry_after(value, now):
    """Seconds a `Retry-After` header asks for (it may be a count or a date), or None."""
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None or when.tzinfo is None:
        return None
    return max(0.0, when.timestamp() - now)


class PoliteFetcher:
    def __init__(self, client=None, gap=GAP, retry_waits=RETRY_WAITS, failed_in_a_row=FAILED_IN_A_ROW,
                 longest_wait=LONGEST_WAIT, timeout=TIMEOUT, max_bytes=MAX_BYTES,
                 sleep=time.sleep, clock=time.monotonic, wall=time.time, log=None):
        self.client = client_string() if client is None else client
        self.gap = gap
        self.retry_waits = tuple(retry_waits)
        self.failed_in_a_row = failed_in_a_row
        self.longest_wait = longest_wait
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._sleep = sleep
        self._clock = clock
        self._wall = wall
        self._log = log or (lambda line: None)
        self._hosts = {}
        self._hosts_lock = threading.Lock()
        self._opener = urllib.request.build_opener(_NoRedirect)

    def stopped(self, url_or_host):
        """Why the run has stopped for this host, or None while it has not."""
        host = urllib.parse.urlsplit(url_or_host).hostname or url_or_host
        with self._hosts_lock:
            state = self._hosts.get(host.lower())
        return state.stopped if state else None

    def fetch(self, url, body=None, headers=None, method=None):
        """One request, GET or, with a body, POST. Returns the 2xx Answer.

        Raises FetchFailed when the request failed, HostStopped when the run has
        stopped for the host."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ValueError(f'not an http address: {url!r}')
        host = parts.hostname.lower()
        with self._hosts_lock:
            state = self._hosts.setdefault(host, _Host())
        with state.lock:
            if state.stopped:
                raise HostStopped(host, state.stopped)
            failure = None
            for attempt in range(1, len(self.retry_waits) + 2):
                if state.next_at is not None:
                    wait = state.next_at - self._clock()
                    if wait > 0:
                        self._sleep(wait)
                answer, reason, retry, seconds = self._once(url, body, headers, method, attempt)
                state.next_at = self._clock() + self.gap
                if reason is None:
                    state.failed_in_a_row = 0
                    return answer
                failure = FetchFailed(host, url, reason, status=answer.status if answer else None,
                                      answer=answer, attempts=attempt, seconds=seconds)
                asked = _retry_after(answer.header('retry-after'), self._wall()) if answer else None
                if asked is not None and asked > self.longest_wait:
                    state.stopped = f'it asked for {asked:.0f} s before the next request, more than the {self.longest_wait} s a run waits'
                    self._log(f'{host}: {reason}; {state.stopped}')
                    raise failure
                # What the host asked for is kept even when this request is not tried again.
                state.next_at = max(state.next_at, self._clock() + (asked or 0))
                if not retry or attempt > len(self.retry_waits):
                    break
                wait = max(self.retry_waits[attempt - 1], asked or 0)
                self._log(f'{host}: {reason}; attempt {attempt + 1} of {len(self.retry_waits) + 1} in {wait:.0f} s')
                state.next_at = max(state.next_at, self._clock() + wait)
            state.failed_in_a_row += 1
            if state.failed_in_a_row >= self.failed_in_a_row:
                state.stopped = f'{state.failed_in_a_row} requests in a row failed, the last with {failure.reason}'
                self._log(f'{host}: stopped for this run: {state.stopped}')
            raise failure

    def _once(self, url, body, headers, method, attempt):
        """One attempt: (answer or None, the failure in words or None, whether a second try may cure it, seconds taken)."""
        request = urllib.request.Request(url, data=body, method=method or ('GET' if body is None else 'POST'))
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        request.add_header('User-Agent', self.client)
        started = self._clock()
        try:
            try:
                response = self._opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                status = response.status
                got = {name.lower(): value for name, value in response.headers.items()}
                data = response.read(self.max_bytes + 1)
                promised = got.get('content-length', '')
                if promised.isdigit() and len(data) < int(promised) and len(data) <= self.max_bytes:
                    raise http.client.IncompleteRead(data, int(promised) - len(data))
        except (OSError, http.client.HTTPException) as error:
            # refused, reset, timed out, name not found, cut short: a second try may cure these.
            # A certificate this machine does not trust is not cured by asking again.
            cause = getattr(error, 'reason', error)
            return (None, f'no complete answer ({type(cause).__name__}: {cause})',
                    not isinstance(cause, ssl.SSLCertVerificationError), self._clock() - started)
        seconds = self._clock() - started
        answer = Answer(url, status, got, data, seconds, attempt)
        if len(data) > self.max_bytes:
            return answer, f'an answer over {self.max_bytes} bytes', False, seconds
        if 200 <= status < 300:
            return answer, None, False, seconds
        return answer, f'status {status}', status in RETRIED_STATUSES or status >= 500, seconds
