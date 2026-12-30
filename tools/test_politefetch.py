"""harvest/politefetch.py keeps its rules: one request at a time per host, the gap,
the retries, the stop, and one honest client string.

    python3 -m unittest discover -s tools -p 'test_*.py'

Every request here goes to a stand-in server on this machine (tools/standin.py).
Waits are not waited: the fetcher is given a clock a test moves by hand, except
in the few tests that need real time, which is then a fraction of a second.
"""
import email.utils
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from harvest import politefetch  # noqa: E402
from harvest.politefetch import FetchFailed, HostStopped, PoliteFetcher  # noqa: E402
from standin import CUT_SHORT, StandIn, closed_port  # noqa: E402


class Hand:
    """A clock that moves only when the fetcher sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 3))
        self.now += seconds


def fetcher(hand=None, **settings):
    hand = hand or Hand()
    settings.setdefault('client', 'test client')
    return PoliteFetcher(sleep=hand.sleep, clock=hand.clock, **settings), hand


def in_turn(*answers):
    """An answer function that gives each of `answers` once, then the last one again."""
    left = list(answers)

    def answer(request):
        return left.pop(0) if len(left) > 1 else left[0]
    return answer


OK = (200, {'Content-Type': 'application/json'}, b'[{"a":1}]')
DOWN = (503, {}, b'Service Unavailable')


class TheClientString(unittest.TestCase):
    def test_every_request_carries_the_config_value_and_a_caller_cannot_replace_it(self):
        with StandIn(lambda r: OK) as host:
            PoliteFetcher(gap=0).fetch(host.url(), headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json'})
        configured = json.loads((REPO / 'harvest' / 'config.json').read_text())['client_string']
        self.assertEqual(host.requests[0].headers['user-agent'], configured)
        self.assertEqual(host.requests[0].headers['accept'], 'application/json')

    def test_it_names_the_atlas_and_its_address_and_no_email_and_no_browser(self):
        value = politefetch.client_string()
        self.assertTrue(value.startswith('Election Atlas (+https://'), value)
        self.assertNotIn('@', value)
        self.assertNotIn('Mozilla', value)

    def test_a_config_without_a_usable_string_is_refused(self):
        for bad in ({}, {'client_string': ''}, {'client_string': ' padded '}, {'client_string': 'two\nlines'}, {'client_string': 7}):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'config.json'
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError, msg=bad):
                    politefetch.client_string(path)


def on_a_runner(**variables):
    """The process's environment with these runner variables and no other."""
    rest = {name: value for name, value in os.environ.items() if not name.startswith('GITHUB_')}
    return unittest.mock.patch.dict(os.environ, dict(rest, **variables), clear=True)


class AHostIsAskedOnlyFromItsOwnWorkflowOnAGitHubRunner(unittest.TestCase):
    """No request leaves this machine: the fetcher's opener is replaced by one that only notes what it is handed."""
    OURS = '.github/workflows/harvest-parliament.yml'
    REF = f'o/r/{OURS}@refs/heads/main'

    def opener(self, f):
        asked = []

        class Answered:
            status, headers = 200, {}
            __enter__ = lambda self: self       # noqa: E731
            __exit__ = lambda self, *exc: None  # noqa: E731
            read = lambda self, limit: b'[]'    # noqa: E731

        def note(request, timeout=None):
            asked.append(request.full_url)
            return Answered()
        f._opener.open = note
        return asked

    def refused(self, url='https://sansad.in/api_ls/member', workflow=OURS, **variables):
        f, hand = fetcher(workflow=workflow)
        asked = self.opener(f)
        with on_a_runner(**variables):
            for _ in range(7):      # the first request and every later one, and for the same reason each time
                with self.assertRaises(HostStopped) as raised:
                    f.fetch(url)
                self.assertIn('by the scheduled job on a GitHub runner and by nothing else', str(raised.exception))
                self.assertIn('tools/mp_standin.py', str(raised.exception))
        self.assertEqual((asked, hand.sleeps), ([], []))    # nothing sent, nothing waited for or tried again

    def test_refused_with_no_runner_variables(self):
        self.refused()

    def test_refused_in_another_workflow(self):
        for ref in ('o/r/.github/workflows/ci.yml@refs/heads/main', f'o/r/.github/workflows/ci.yml@refs/heads/{self.OURS}',
                    f'o/r/x/{self.OURS}@refs/heads/main', f'o/r/{self.OURS}.yml@refs/heads/main', self.OURS, ''):
            with self.subTest(ref):
                self.refused(GITHUB_ACTIONS='true', GITHUB_WORKFLOW_REF=ref)
        self.refused(GITHUB_ACTIONS='true')

    def test_refused_when_it_is_not_said_to_be_a_runner(self):
        self.refused(GITHUB_WORKFLOW_REF=self.REF)
        for value in ('', 'false', '1', 'True'):
            with self.subTest(value):
                self.refused(GITHUB_ACTIONS=value, GITHUB_WORKFLOW_REF=self.REF)

    def test_refused_to_a_caller_that_names_no_workflow(self):
        self.refused(workflow=None, GITHUB_ACTIONS='true', GITHUB_WORKFLOW_REF=self.REF)
        self.refused(workflow=None, GITHUB_ACTIONS='true')

    def test_the_one_host_a_person_asks_by_hand_is_allowed_with_no_runner_variables(self):
        f, hand = fetcher(workflow=None)
        asked = self.opener(f)
        urls = ['https://livingatlas.esri.in/server/rest/services', 'https://LIVINGATLAS.esri.in/server/rest/services']
        with on_a_runner():
            for url in urls:
                self.assertEqual(f.fetch(url).body, b'[]')
        self.assertEqual(asked, urls)
        self.assertEqual(hand.sleeps, [1.5])

    def test_a_host_that_only_looks_like_it_is_refused(self):
        for host in ('esri.in', 'www.livingatlas.esri.in', 'livingatlas.esri.in.example.org', 'xlivingatlas.esri.in', 'livingatlas.esri.india',
                     'livingatlas-esri.in', 'livingatlas.esri.com', 'livingatlas.esri.in@sansad.in'):
            with self.subTest(host):
                self.refused(f'https://{host}/', workflow=None)

    def test_every_other_host_that_is_not_this_machine_is_refused(self):
        for host in ('sansad.in', 'mplads.mospi.gov.in', 'www.cloudflare.com', 'localhost.example.org', '127.0.0.1.example.org', '10.0.0.1', '[2001:db8::1]', '0.0.0.0'):
            with self.subTest(host):
                self.refused(f'https://{host}/')

    def test_allowed_in_its_own_workflow_on_a_runner(self):
        f, hand = fetcher(workflow=self.OURS)
        asked = self.opener(f)
        with on_a_runner(GITHUB_ACTIONS='true', GITHUB_WORKFLOW_REF=self.REF):
            self.assertEqual(f.fetch('https://sansad.in/api_ls/member').body, b'[]')
        self.assertEqual(asked, ['https://sansad.in/api_ls/member'])

    def test_this_machine_is_always_allowed(self):
        f, hand = fetcher(gap=0)
        asked = self.opener(f)
        urls = [f'http://{host}:1/' for host in ('127.0.0.1', '127.8.9.10', 'localhost', 'LOCALHOST', '[::1]')]
        with on_a_runner():
            for url in urls:
                f.fetch(url)
        self.assertEqual(asked, urls)


class TheGap(unittest.TestCase):
    def test_the_defaults_are_the_plans(self):
        self.assertEqual((politefetch.GAP, politefetch.RETRY_WAITS, politefetch.FAILED_IN_A_ROW), (1.5, (30, 60, 120), 5))

    def test_it_waits_the_gap_after_each_answer_before_the_next_request_to_that_host(self):
        f, hand = fetcher()
        with StandIn(lambda r: OK) as host:
            for _ in range(3):
                f.fetch(host.url())
        self.assertEqual(hand.sleeps, [1.5, 1.5])

    def test_time_that_has_already_passed_is_not_waited_again(self):
        f, hand = fetcher()
        with StandIn(lambda r: OK) as host:
            f.fetch(host.url())
            hand.now += 1.0
            f.fetch(host.url())
            hand.now += 5.0
            f.fetch(host.url())
        self.assertEqual(hand.sleeps, [0.5])

    def test_another_host_is_not_made_to_wait(self):
        f, hand = fetcher()
        with StandIn(lambda r: OK) as host:
            f.fetch(host.url(host='127.0.0.1'))
            f.fetch(host.url(host='localhost'))
        self.assertEqual(hand.sleeps, [])

    def test_a_host_is_its_name_whatever_the_port_or_the_case(self):
        f, hand = fetcher()
        with StandIn(lambda r: OK) as one, StandIn(lambda r: OK) as two:
            f.fetch(one.url(host='localhost'))
            f.fetch(two.url(host='LOCALHOST'))
        self.assertEqual(hand.sleeps, [1.5])

    def test_requests_from_several_threads_reach_one_host_one_at_a_time_and_a_gap_apart(self):
        gap = 0.05

        def slow(request):
            time.sleep(0.03)
            return OK
        f = PoliteFetcher(client='test client', gap=gap)
        with StandIn(slow) as host:
            threads = [threading.Thread(target=f.fetch, args=(host.url(f'/{n}'),)) for n in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertEqual(len(host.requests), 5)
        self.assertEqual(host.most_in_flight, 1)
        for before, after in zip(host.requests, host.requests[1:]):
            self.assertGreaterEqual(after.started - before.ended, gap * 0.9)

    def test_two_hosts_are_asked_at_the_same_time(self):
        both = threading.Barrier(2, timeout=10)

        def meet(request):
            both.wait()     # answers only once a request to each name is in flight
            return OK
        f = PoliteFetcher(client='test client', gap=0)
        errors = []

        def ask(url):
            try:
                f.fetch(url)
            except Exception as error:  # noqa: BLE001
                errors.append(error)
        with StandIn(meet) as host:
            threads = [threading.Thread(target=ask, args=(host.url(host=name),)) for name in ('127.0.0.1', 'localhost')]
            for t in threads:
                t.start()
            for t in threads:
                t.join(15)
        self.assertEqual(errors, [])
        self.assertEqual(host.most_in_flight, 2)


class AFailedRequestIsRetried(unittest.TestCase):
    def test_three_times_30_60_and_120_seconds_apart_and_then_it_fails(self):
        f, hand = fetcher()
        with StandIn(lambda r: DOWN) as host:
            with self.assertRaises(FetchFailed) as raised:
                f.fetch(host.url('/x'))
        self.assertEqual(len(host.requests), 4)
        self.assertEqual(hand.sleeps, [30, 60, 120])
        self.assertEqual((raised.exception.status, raised.exception.attempts, raised.exception.host), (503, 4, '127.0.0.1'))
        self.assertEqual(raised.exception.answer.body, b'Service Unavailable')
        self.assertIn('status 503', str(raised.exception))

    def test_an_answer_on_a_later_try_is_returned_with_the_number_of_tries(self):
        f, hand = fetcher()
        with StandIn(in_turn(DOWN, DOWN, OK)) as host:
            answer = f.fetch(host.url())
        self.assertEqual((answer.status, answer.attempts, answer.body), (200, 3, b'[{"a":1}]'))
        self.assertEqual(hand.sleeps, [30, 60])

    def test_the_statuses_a_second_try_may_cure_are_408_429_and_5xx(self):
        for status in (408, 429, 500, 502, 503, 504):
            f, hand = fetcher()
            with StandIn(in_turn((status, {}, b''), OK)) as host:
                self.assertEqual(f.fetch(host.url()).attempts, 2, status)

    def test_a_refusal_a_missing_page_and_a_redirect_fail_at_once_and_the_redirect_is_not_followed(self):
        for status, headers in ((403, {}), (404, {}), (400, {}), (415, {}), (302, {'Location': '/elsewhere'}), (301, {'Location': 'http://localhost:1/'})):
            f, hand = fetcher()
            with StandIn(lambda r: (status, headers, b'<html>no</html>')) as host:
                with self.assertRaises(FetchFailed) as raised:
                    f.fetch(host.url('/asked'))
            self.assertEqual([r.path for r in host.requests], ['/asked'], status)
            self.assertEqual((raised.exception.status, raised.exception.attempts, hand.sleeps), (status, 1, []), status)

    def test_no_answer_at_all_is_retried_and_reported_without_a_status(self):
        f, hand = fetcher()
        with self.assertRaises(FetchFailed) as raised:
            f.fetch(closed_port())
        self.assertEqual((raised.exception.status, raised.exception.answer, raised.exception.attempts), (None, None, 4))
        self.assertEqual(hand.sleeps, [30, 60, 120])
        self.assertIn('no complete answer', raised.exception.reason)

    def test_a_certificate_this_machine_does_not_trust_fails_at_once(self):
        import ssl
        import urllib.error
        f, hand = fetcher()
        asked = []

        def untrusted(request, timeout=None):
            asked.append(request.full_url)
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, 'certificate verify failed: unable to get local issuer certificate'))
        f._opener.open = untrusted
        with self.assertRaises(FetchFailed) as raised:
            f.fetch('https://127.0.0.1:1/x')
        self.assertEqual((len(asked), raised.exception.attempts, raised.exception.status, hand.sleeps), (1, 1, None, []))
        self.assertIn('SSLCertVerificationError', raised.exception.reason)

    def test_what_a_host_sends_in_place_of_a_status_line_is_not_repeated(self):
        with socket.create_server(('127.0.0.1', 0)) as server:
            def talk():
                connection, _ = server.accept()
                with connection:
                    connection.recv(65536)
                    connection.sendall(b'[{"memberName":"Madeup"}]\r\n')
            thread = threading.Thread(target=talk)
            thread.start()
            with self.assertRaises(FetchFailed) as raised:
                fetcher(retry_waits=())[0].fetch(f'http://127.0.0.1:{server.getsockname()[1]}/')
            thread.join(5)
        self.assertIn('no complete answer (BadStatusLine)', str(raised.exception))
        self.assertNotIn('Madeup', str(raised.exception))

    def test_an_answer_cut_short_is_retried(self):
        f, hand = fetcher()
        with StandIn(in_turn((200, {}, CUT_SHORT), OK)) as host:
            answer = f.fetch(host.url())
        self.assertEqual((answer.attempts, answer.body, hand.sleeps), (2, b'[{"a":1}]', [30]))

    def test_an_answer_that_does_not_come_in_time_is_a_failure(self):
        f, hand = fetcher(timeout=0.2, retry_waits=())

        def late(request):
            time.sleep(0.6)
            return OK
        with StandIn(late) as host:
            with self.assertRaises(FetchFailed) as raised:
                f.fetch(host.url())
        self.assertIsNone(raised.exception.status)

    def test_an_answer_over_the_size_limit_fails_at_once(self):
        f, hand = fetcher(max_bytes=10)
        with StandIn(lambda r: (200, {}, b'x' * 11)) as host:
            with self.assertRaises(FetchFailed) as raised:
                f.fetch(host.url())
        self.assertEqual((len(host.requests), raised.exception.attempts), (1, 1))
        with StandIn(lambda r: (200, {}, b'x' * 10)) as host:
            self.assertEqual(len(fetcher(max_bytes=10)[0].fetch(host.url()).body), 10)

    def test_an_empty_list_with_status_200_is_an_answer(self):
        f, hand = fetcher()
        with StandIn(lambda r: (200, {}, b'[]')) as host:
            for _ in range(6):
                self.assertEqual(f.fetch(host.url()).body, b'[]')

    def test_nothing_else_is_sent_to_the_host_while_a_request_waits_to_be_retried(self):
        f, hand = fetcher()
        with StandIn(in_turn(DOWN, OK, OK)) as host:
            f.fetch(host.url('/first'))
            f.fetch(host.url('/second'))
        self.assertEqual([r.path for r in host.requests], ['/first', '/first', '/second'])
        self.assertEqual(hand.sleeps, [30, 1.5])


class RetryAfter(unittest.TestCase):
    def test_a_longer_wait_the_host_asks_for_is_kept_and_a_shorter_one_does_not_shorten_the_rule(self):
        for asked, waited in (('45', 45), ('10', 30)):
            f, hand = fetcher()
            with StandIn(in_turn((429, {'Retry-After': asked}, b''), OK)) as host:
                f.fetch(host.url())
            self.assertEqual(hand.sleeps, [waited], asked)

    def test_it_may_be_a_date(self):
        f, hand = fetcher(wall=lambda: 1_800_000_000.0)
        when = email.utils.formatdate(1_800_000_000 + 90, usegmt=True)
        with StandIn(in_turn((503, {'Retry-After': when}, b''), OK)) as host:
            f.fetch(host.url())
        self.assertEqual(hand.sleeps, [90])

    def test_one_that_cannot_be_read_leaves_the_rule_as_it_is(self):
        f, hand = fetcher()
        with StandIn(in_turn((503, {'Retry-After': 'soon'}, b''), OK)) as host:
            f.fetch(host.url())
        self.assertEqual(hand.sleeps, [30])

    def test_it_is_kept_for_the_next_request_when_this_one_is_not_retried(self):
        f, hand = fetcher()
        with StandIn(in_turn((403, {'Retry-After': '20'}, b''), OK)) as host:
            with self.assertRaises(FetchFailed):
                f.fetch(host.url('/a'))
            f.fetch(host.url('/b'))
        self.assertEqual(hand.sleeps, [20])

    def test_a_long_wait_the_host_asks_for_is_kept_too(self):
        f, hand = fetcher()
        with StandIn(in_turn((429, {'Retry-After': '3600'}, b''), OK)) as host:
            self.assertEqual(f.fetch(host.url()).attempts, 2)
        self.assertEqual(hand.sleeps, [3600])


class TheRunLimit(unittest.TestCase):
    def test_a_retry_that_would_come_after_it_is_not_waited_for_and_the_status_is_kept(self):
        f, hand = fetcher(run_limit=100)
        with StandIn(lambda r: DOWN) as host:
            with self.assertRaises(FetchFailed) as raised:
                f.fetch(host.url())
        self.assertEqual((len(host.requests), hand.sleeps), (3, [30, 60]))
        self.assertEqual((raised.exception.status, raised.exception.attempts), (503, 3))
        self.assertIn("status 503, and the run's limit of 100 s leaves no time to try again", str(raised.exception))

    def test_a_request_that_could_only_be_sent_after_it_is_not_sent_and_the_other_host_goes_on(self):
        f, hand = fetcher(run_limit=1000)
        with StandIn(lambda r: (429, {'Retry-After': '3600'}, b'') if r.host == 'localhost' else OK) as host:
            with self.assertRaises(FetchFailed):
                f.fetch(host.url('/a', host='localhost'))
            with self.assertRaises(HostStopped) as raised:
                f.fetch(host.url('/b', host='localhost'))
            self.assertEqual(f.fetch(host.url('/c')).status, 200)
        self.assertEqual([r.path for r in host.requests], ['/a', '/c'])
        self.assertEqual(hand.sleeps, [])
        self.assertIn('limit of 1000 s', raised.exception.why)

    def test_nothing_is_sent_once_it_has_passed(self):
        f, hand = fetcher(run_limit=10)
        hand.now += 10
        with StandIn(lambda r: OK) as host:
            with self.assertRaises(HostStopped):
                f.fetch(host.url())
        self.assertEqual(host.requests, [])

    def test_an_answer_still_on_its_way_is_given_up(self):
        answered = threading.Event()

        def slow(request):
            answered.wait(10)
            return OK
        f = PoliteFetcher(client='test client', run_limit=0.3)
        with StandIn(slow) as host:
            started = time.monotonic()
            with self.assertRaises(FetchFailed) as raised:
                f.fetch(host.url())
            taken = time.monotonic() - started
            answered.set()
        self.assertLess(taken, 5)
        self.assertEqual((raised.exception.status, raised.exception.attempts), (None, 1))
        self.assertIn('no complete answer within', raised.exception.reason)


class FiveFailedRequestsInARowStopTheRunForThatHost(unittest.TestCase):
    def test_the_sixth_request_is_not_sent(self):
        f, hand = fetcher()
        with StandIn(lambda r: (404, {}, b'')) as host:
            for n in range(5):
                with self.assertRaises(FetchFailed):
                    f.fetch(host.url(f'/{n}'))
            with self.assertRaises(HostStopped) as raised:
                f.fetch(host.url('/5'))
            self.assertEqual(len(host.requests), 5)
        self.assertEqual(raised.exception.host, '127.0.0.1')
        self.assertIn('5 requests in a row failed', raised.exception.why)

    def test_a_request_counts_once_however_many_times_it_was_tried(self):
        f, hand = fetcher()
        with StandIn(lambda r: DOWN) as host:
            for n in range(5):
                with self.assertRaises(FetchFailed):
                    f.fetch(host.url())
            with self.assertRaises(HostStopped):
                f.fetch(host.url())
            self.assertEqual(len(host.requests), 20)

    def test_an_answer_in_between_starts_the_count_again(self):
        f, hand = fetcher()
        bad = (404, {}, b'')
        with StandIn(in_turn(bad, bad, bad, bad, OK, bad, bad, bad, bad, OK)) as host:
            for n in range(10):
                try:
                    f.fetch(host.url())
                except FetchFailed:
                    pass
            self.assertEqual(len(host.requests), 10)

    def test_the_other_host_goes_on(self):
        f, hand = fetcher()
        with StandIn(lambda r: (404, {}, b'') if r.host == 'localhost' else OK) as host:
            for n in range(5):
                with self.assertRaises(FetchFailed):
                    f.fetch(host.url(host='localhost'))
            with self.assertRaises(HostStopped):
                f.fetch(host.url(host='localhost'))
            self.assertEqual(f.fetch(host.url(host='127.0.0.1')).status, 200)


class TheRequest(unittest.TestCase):
    def test_a_body_is_posted_as_given_with_the_callers_content_type(self):
        f, hand = fetcher()
        with StandIn(lambda r: OK) as host:
            f.fetch(host.url('/rest/x'), body=b'33,424,7,Development Fund', headers={'Content-Type': 'application/json; charset=utf-8'})
            f.fetch(host.url('/rest/y'), body=b'')
            f.fetch(host.url('/get'))
        self.assertEqual([(r.method, r.body) for r in host.requests], [('POST', b'33,424,7,Development Fund'), ('POST', b''), ('GET', b'')])
        self.assertEqual(host.requests[0].headers['content-type'], 'application/json; charset=utf-8')

    def test_the_answer_carries_status_headers_body_and_the_time_taken(self):
        f = PoliteFetcher(client='test client', gap=0)
        with StandIn(lambda r: (200, {'Content-Type': 'text/plain;charset=ISO-8859-1'}, b'\xa0 1')) as host:
            answer = f.fetch(host.url('/p?q=1'))
        self.assertEqual((answer.status, answer.body, answer.header('Content-Type')), (200, b'\xa0 1', 'text/plain;charset=ISO-8859-1'))
        self.assertTrue(0 < answer.seconds < 5, answer.seconds)
        self.assertEqual(answer.url, host.url('/p?q=1'))

    def test_only_http_addresses_are_asked(self):
        for bad in ('file:///etc/hosts', 'ftp://127.0.0.1/', '/api_ls/member', 'https:///x'):
            with self.assertRaises(ValueError, msg=bad):
                fetcher()[0].fetch(bad)


if __name__ == '__main__':
    unittest.main()
