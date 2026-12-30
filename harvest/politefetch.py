"""Polite requests to an official host, for the scheduled Harvesters.

    from harvest.politefetch import PoliteFetcher
    fetcher = PoliteFetcher(workflow='.github/workflows/harvest-parliament.yml')
    answer = fetcher.fetch('https://sansad.in/api_ls/...')            # GET
    answer = fetcher.fetch(url, body=b'{}', headers={'Content-Type': ...})  # POST

The rules, which every request made through a fetcher keeps:

  * A host that is not this machine is asked by the caller's own workflow on a
    GitHub runner and by nothing else. `workflow` is that workflow's file: unless
    GITHUB_ACTIONS is "true" and GITHUB_WORKFLOW_REF names that file, the request
    raises HostStopped before any connection is made. Nothing turns this off. On
    any other machine the stand-in is asked (tools/mp_standin.py): localhost,
    127.0.0.0/8 and ::1 are always allowed. One host is exempt, by its exact
    name: ASKED_BY_HAND, the map layer that a person runs
    countries/IN/harvest/harvest-ac-boundaries.py for (docs/adr/0011).
  * One request at a time per host, and `gap` seconds (1.5) of silence after
    each answer before the next request to that host. Two hosts do not wait
    for each other. A host is the name in the address, whatever the port.
  * Every request names the client honestly. The string is the one value
    `client_string` of harvest/config.json and is written nowhere else.
  * A request that got no complete answer, or 408, 429 or 5xx, is retried 3
    times, 30, 60 and 120 seconds after the failures, or later if the host sent
    `Retry-After`. Nothing else is sent to that host while it waits. A request
    that still fails raises FetchFailed.
  * Five failed requests in a row stop the run for that host: every later
    request to it raises HostStopped and nothing is sent.
  * With a `run_limit`, the whole run ends that many seconds after the fetcher
    was made. An answer still on its way then is given up, a retry that would
    come later is not waited for (FetchFailed, with the status the host gave),
    and a request that could only be sent later is not sent (HostStopped).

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
import ipaddress
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import Future
from concurrent.futures import TimeoutError as NotInTime
from pathlib import Path

CONFIG = Path(__file__).resolve().parent / 'config.json'

GAP = 1.5
RETRY_WAITS = (30, 60, 120)
FAILED_IN_A_ROW = 5
TIMEOUT = 90
MAX_BYTES = 64 * 1024 * 1024   # a guard against an unexpectedly huge body
RETRIED_STATUSES = (408, 429)
ASKED_BY_HAND = 'livingatlas.esri.in'
REFUSED = ('this host is asked by the scheduled job on a GitHub runner and by nothing else; '
           'on any other machine use the stand-in, tools/mp_standin.py')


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


def _is_this_machine(host):
    if host == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _runs_in(workflow):
    """Whether this process is a step of the workflow file `workflow` on a GitHub runner.

    GitHub sets both variables itself, whatever started the run; the second reads
    <account>/<repository>/.github/workflows/<file>@<ref>."""
    file = os.environ.get('GITHUB_WORKFLOW_REF', '').partition('@')[0].split('/', 2)[2:]
    return os.environ.get('GITHUB_ACTIONS') == 'true' and file == [workflow]


class _Host:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_at = float('-inf')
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
    def __init__(self, workflow=None, client=None, gap=GAP, retry_waits=RETRY_WAITS, failed_in_a_row=FAILED_IN_A_ROW,
                 run_limit=None, timeout=TIMEOUT, max_bytes=MAX_BYTES,
                 sleep=time.sleep, clock=time.monotonic, wall=time.time, log=None):
        self.workflow = workflow    # None: only this machine and ASKED_BY_HAND may be asked
        self.client = client_string() if client is None else client
        self.gap = gap
        self.retry_waits = tuple(retry_waits)
        self.failed_in_a_row = failed_in_a_row
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._sleep = sleep
        self._clock = clock
        self._wall = wall
        self._log = log or (lambda line: None)
        self._limit = f'the run\'s limit of {run_limit} s'
        self._ends = float('inf') if run_limit is None else clock() + run_limit
        self._hosts = {}
        self._hosts_lock = threading.Lock()
        self._opener = urllib.request.build_opener(_NoRedirect)

    def fetch(self, url, body=None, headers=None):
        """One request, GET or, with a body, POST. Returns the 2xx Answer.

        Raises FetchFailed when the request failed, HostStopped when the run has
        stopped for the host or may not ask it from here."""
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise ValueError(f'not an http address: {url!r}')
        host = parts.hostname.lower()
        if not _is_this_machine(host) and host != ASKED_BY_HAND and not _runs_in(self.workflow):
            raise HostStopped(host, REFUSED)
        with self._hosts_lock:
            state = self._hosts.setdefault(host, _Host())
        with state.lock:
            if state.stopped:
                raise HostStopped(host, state.stopped)
            if max(state.next_at, self._clock()) >= self._ends:
                raise HostStopped(host, f'{self._limit} leaves no time for it')
            for attempt in range(1, len(self.retry_waits) + 2):
                wait = state.next_at - self._clock()
                if wait > 0:
                    self._sleep(wait)
                answer, reason, retry, seconds = self._once_in_time(url, body, headers, attempt)
                now = self._clock()
                state.next_at = now + self.gap
                if reason is None:
                    state.failed_in_a_row = 0
                    return answer
                # What the host asked for is kept even when this request is not tried again.
                asked = (_retry_after(answer.header('retry-after'), self._wall()) if answer else None) or 0
                state.next_at = max(state.next_at, now + asked)
                if not retry or attempt > len(self.retry_waits):
                    break
                again_at = max(state.next_at, now + self.retry_waits[attempt - 1])
                if again_at >= self._ends:
                    reason += f', and {self._limit} leaves no time to try again'
                    break
                state.next_at = again_at
                self._log(f'{host}: {reason}; attempt {attempt + 1} of {len(self.retry_waits) + 1} in {again_at - now:.0f} s')
            state.failed_in_a_row += 1
            if state.failed_in_a_row >= self.failed_in_a_row:
                state.stopped = f'{state.failed_in_a_row} requests in a row failed, the last with {reason}'
                self._log(f'{host}: stopped for this run: {state.stopped}')
            raise FetchFailed(host, url, reason, status=answer.status if answer else None,
                              answer=answer, attempts=attempt, seconds=seconds)

    def _once_in_time(self, url, body, headers, attempt):
        """`_once`, given up when the run ends: the socket's timeout starts again with every
        byte, so on its own it does not bound a host that answers slowly."""
        if self._ends == float('inf'):
            return self._once(url, body, headers, attempt)
        outcome = Future()

        def work():
            try:
                outcome.set_result(self._once(url, body, headers, attempt))
            except Exception as error:  # noqa: BLE001
                outcome.set_exception(error)
        started = self._clock()
        threading.Thread(target=work, daemon=True).start()
        try:
            return outcome.result(timeout=max(0, self._ends - started))
        except NotInTime:
            return None, f'no complete answer within {self._limit}', False, self._clock() - started

    def _once(self, url, body, headers, attempt):
        """One attempt: (answer or None, the failure in words or None, whether a second try may cure it, seconds taken)."""
        request = urllib.request.Request(url, data=body, method='GET' if body is None else 'POST')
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
            # An HTTPException can quote what the host sent, which may be part of a member's row.
            what = type(cause).__name__ + ('' if isinstance(cause, http.client.HTTPException) else f': {cause}')
            return (None, f'no complete answer ({what})',
                    not isinstance(cause, ssl.SSLCertVerificationError), self._clock() - started)
        seconds = self._clock() - started
        answer = Answer(url, status, got, data, seconds, attempt)
        if len(data) > self.max_bytes:
            return answer, f'an answer over {self.max_bytes} bytes', False, seconds
        if 200 <= status < 300:
            return answer, None, False, seconds
        return answer, f'status {status}', status in RETRIED_STATUSES or status >= 500, seconds
