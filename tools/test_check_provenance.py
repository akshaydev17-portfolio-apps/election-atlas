"""The provenance gate must pass clean published data and fail on anything else.

    python3 -m unittest discover -s tools -p 'test_*.py'

Each negative case plants one violation in an otherwise clean copy of a minimal
atlas tree and asserts the checker exits non-zero: proof the gate can fail.
"""
import contextlib
import functools
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent
CHECKER = TOOLS / 'check_provenance.py'
sys.path.insert(0, str(TOOLS.parent / 'backend' / 'd1'))
import migrations  # noqa: E402
sys.path.insert(0, str(TOOLS))
import check_provenance  # noqa: E402
REAL_DATA = TOOLS.parent / 'data'

ECI_URL = 'https://www.eci.gov.in/statistical-reports'
MANIFEST = {
    'schema': 1,
    'note': 'Fixture manifest.',
    'elections': {'ls': {'years': [2024]}, 'ac': {'cycles': {'IN-UP': [2012, 2017, 2022]}}},
}
PUBLISHED_PC = {
    'schema': 2, 'provenance': 'published', 'election': 'ls', 'year': 2024,
    'note': 'Published result.',
    'source': {'publisher': 'Election Commission of India', 'url': ECI_URL},
    'constituencies': {'S24_1': {'st': 'IN-UP', 'p': 'INC', 'v': 547967}},
}


def write(root, rel, doc):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding='utf-8')


class UnsleptClock:
    """A clock that only its own `sleep` moves, by the seconds asked for plus `lag`."""

    def __init__(self, lag=0):
        self.now, self.lag, self.sleeps = 0.0, lag, []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds + self.lag

    def read(self):
        return self.now


def run_checker(data_dir):
    return subprocess.run([sys.executable, str(CHECKER), str(data_dir)],
                          capture_output=True, text=True)


class ProvenanceGate(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.atlas = Path(self.tmp.name)
        self.data = self.atlas / 'data'
        write(self.data, 'manifest.json', MANIFEST)
        write(self.data, 'results/ls/pc/2024.json', PUBLISHED_PC)
        write(self.atlas, 'index.html', '<p>Results: Election Commission of India.</p>')

    def tearDown(self):
        self.tmp.cleanup()

    def assertFails(self, needle):
        r = run_checker(self.data)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(needle, r.stdout)

    def test_clean_fixture_passes(self):
        r = run_checker(self.data)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_synthetic_provenance_fails(self):
        write(self.data, 'results/ls/pc/2024.json', {**PUBLISHED_PC, 'provenance': 'synthetic'})
        self.assertFails("provenance is 'synthetic'")

    def test_dummy_note_fails(self):
        write(self.data, 'cabinet/union/2024.json', {
            **PUBLISHED_PC, 'note': 'Dummy roster for the atlas.'})
        self.assertFails("metadata says 'Dummy'")

    def test_missing_provenance_fails(self):
        doc = {k: v for k, v in PUBLISHED_PC.items() if k != 'provenance'}
        write(self.data, 'results/ls/pc/2024.json', doc)
        self.assertFails('provenance is None')

    def test_source_off_the_allow_list_fails(self):
        write(self.data, 'results/ls/pc/2024.json', {
            **PUBLISHED_PC, 'source': {'publisher': 'x', 'url': 'https://example.com/r.xlsx'}})
        self.assertFails('not https on an allowed publisher host')

    def test_source_on_a_subdomain_of_a_registered_host_fails(self):
        write(self.data, 'results/ls/pc/2024.json', {
            **PUBLISHED_PC, 'source': {'publisher': 'eci', 'url': 'https://results.eci.gov.in/r.xlsx'}})
        self.assertFails("'https://results.eci.gov.in/r.xlsx' is not https on an allowed publisher host")

    def test_source_on_a_registered_host_with_www_passes(self):
        write(self.data, 'results/ls/pc/2024.json', {
            **PUBLISHED_PC, 'source': {'publisher': 'eci', 'url': 'https://www.old.eci.gov.in/r.xlsx'}})
        r = run_checker(self.data)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_source_over_http_fails(self):
        write(self.data, 'results/ls/pc/2024.json', {
            **PUBLISHED_PC, 'source': {'publisher': 'eci', 'url': 'http://www.eci.gov.in/r.xlsx'}})
        self.assertFails("'http://www.eci.gov.in/r.xlsx' is not https on an allowed publisher host")

    def test_forbidden_word_in_nested_metadata_fails(self):
        write(self.data, 'mplads/IN-UP/index.json', {'mps': [{'note_source': 'invented for a demo'}]})
        self.assertFails("metadata says 'invented'")

    def test_forbidden_word_in_free_text_passes(self):
        write(self.data, 'mplads/IN-UP/x.json', {'works': [{'description': 'SYNTHETIC TRACK KA NIRMAN'}]})
        r = run_checker(self.data)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_page_saying_synthetic_fails(self):
        write(self.atlas, 'index.html', '<p>the assembly figures are synthetic</p>')
        self.assertFails('says "synthetic"')

    def test_page_code_saying_synthetic_fails(self):
        # the frontend's static export: the page code is in its _next/static chunks
        write(self.atlas, '_next/static/chunks/app/page-1a2b.js', 'const note="synthetic seats";')
        self.assertFails('_next/static/chunks/app/page-1a2b.js:1: says "synthetic"')

    def test_retired_path_for_a_year_that_was_never_a_cycle_fails(self):
        write(self.data, 'results/ac/IN-UP/2024.json', {**PUBLISHED_PC, 'election': 'ac'})
        self.assertFails('2024 is not a real assembly cycle for IN-UP')

    def test_retired_path_for_a_real_cycle_passes(self):
        manifest = json.loads(json.dumps(MANIFEST))
        manifest['elections']['ac']['cycles']['IN-HR'] = [2014, 2019, 2024]
        write(self.data, 'manifest.json', manifest)
        write(self.data, 'results/ac/IN-HR/2024.json', {**PUBLISHED_PC, 'election': 'ac'})
        r = run_checker(self.data)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_removed_dummy_bytes_fail_wherever_they_land(self):
        # This repository starts from published data only, so the removed dummy
        # files are not in it or its history. Plant some bytes and register their
        # hash as one removed file's: the checker must refuse them on any path.
        raw = json.dumps({**PUBLISHED_PC, 'year': 2019}).encode()
        p = self.data / 'results/ls/byel/2019.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw)
        code = ('import hashlib, sys; sys.path.insert(0, sys.argv[1]); import check_provenance as c; '
                'c.RETIRED_BYTES.add(hashlib.sha256(open(sys.argv[2], "rb").read()).hexdigest()); '
                'sys.exit(c.main(["check_provenance.py", sys.argv[3]]))')
        r = subprocess.run([sys.executable, '-c', code, str(TOOLS), str(p), str(self.data)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn('exact bytes of a removed dummy file', r.stdout)


class ANationalRecordInTheSite(unittest.TestCase):
    """A country's data directory (dist/elections/<slug>/data) is gated like the atlas's own."""

    REL = 'national/GB/commons/2024.json'

    def violations(self, **change):
        fixtures = TOOLS.parent / 'countries' / 'GB' / 'tests' / 'fixtures'
        (stored,) = json.loads((fixtures / 'manifest.json').read_text(encoding='utf-8'))['records']
        doc = json.loads((fixtures / 'bucket' / stored['key']).read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as tmp:
            write(Path(tmp) / 'data', self.REL, {**doc, **change})
            return check_provenance.check(Path(tmp) / 'data')

    def test_the_committed_excerpt_passes(self):
        self.assertEqual(self.violations(), [])

    def test_planted_synthetic_provenance_fails(self):
        errs = self.violations(provenance='synthetic')
        self.assertTrue(any(e.startswith(self.REL) and 'provenance' in e for e in errs), errs)

    def test_planted_a_source_on_another_host_fails(self):
        errs = self.violations(source={'url': 'https://example.org/results.csv'})
        self.assertTrue(any('not https on an allowed publisher host' in e for e in errs), errs)


class Remote(unittest.TestCase):
    """--remote checks what a host serves: here a local server over a fixture tree."""

    def setUp(self):
        import http.server
        import threading
        self.tmp = tempfile.TemporaryDirectory()
        self.served = Path(self.tmp.name) / 'served'
        self.listed = Path(self.tmp.name) / 'listed'
        for root in (self.served, self.listed):
            write(root / 'data', 'manifest.json', MANIFEST)
            write(root / 'data', 'results/ls/pc/2024.json', PUBLISHED_PC)
            write(root, 'index.html', '<p>Results: Election Commission of India.</p>')
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(self.served))
        handler.log_message = lambda *a: None
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def run_remote(self):
        return subprocess.run([sys.executable, str(CHECKER), str(self.listed / 'data'), '--remote', self.base],
                              capture_output=True, text=True)

    def run_remote_unslept(self):
        """The same command in this process, for a host that never serves a file: returns
        (exit code, what it printed, the sleeps it asked for), with none of them slept."""
        clock, printed = UnsleptClock(), io.StringIO()
        fetch = functools.partial(check_provenance.fetch_mirror, sleep=clock.sleep, clock=clock.read)
        with mock.patch.object(check_provenance, 'fetch_mirror', fetch), contextlib.redirect_stdout(printed):
            code = check_provenance.main(['check_provenance.py', str(self.listed / 'data'), '--remote', self.base])
        return code, printed.getvalue(), clock.sleeps

    def test_clean_host_passes(self):
        r = self.run_remote()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_host_serving_synthetic_data_fails(self):
        write(self.served / 'data', 'results/ls/pc/2024.json', {**PUBLISHED_PC, 'provenance': 'synthetic'})
        r = self.run_remote()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("provenance is 'synthetic'", r.stdout)

    def test_host_serving_synthetic_page_code_fails(self):
        page = '<script src="/_next/static/chunks/page-1a2b.js" async=""></script>'
        write(self.served, 'index.html', page)
        write(self.listed, 'index.html', page)
        write(self.served, '_next/static/chunks/page-1a2b.js', 'const note="synthetic seats";')
        r = self.run_remote()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn('_next/static/chunks/page-1a2b.js:1: says "synthetic"', r.stdout)

    def test_page_code_the_host_does_not_serve_fails(self):
        page = '<script src="/_next/static/chunks/gone-9z.js"></script>'
        write(self.served, 'index.html', page)
        write(self.listed, 'index.html', page)
        code, printed, sleeps = self.run_remote_unslept()
        self.assertEqual(code, 1, printed)
        self.assertIn('gone-9z.js not served', printed)
        self.assertEqual(sum(sleeps), 180)

    def test_file_the_host_does_not_serve_fails(self):
        (self.served / 'data' / 'results/ls/pc/2024.json').unlink()
        code, printed, sleeps = self.run_remote_unslept()
        self.assertEqual(code, 1, printed)
        self.assertIn('not served', printed)
        self.assertEqual(sum(sleeps), 180)


class NotYetServed(unittest.TestCase):
    """--remote asks again for a file answered 404, for a bounded time, and for nothing else.

    A local server answers 404 for a path's first few requests and the file after
    that, as a deployment was seen to in its first seconds (CI run 52370744122: 2
    of 274 files, both 200 on the next run). The waits are not slept: `sleep` and
    the clock are the test's own, so each test also sees how long the gate waited.
    """

    PAGE = '<script src="/_next/static/chunks/page-1a2b.js" async=""></script>'
    CHUNK = '_next/static/chunks/page-1a2b.js'

    def setUp(self):
        import http.server
        import threading
        self.tmp = tempfile.TemporaryDirectory()
        self.listed = Path(self.tmp.name) / 'listed'
        self.mirror = Path(self.tmp.name) / 'mirror'
        self.files = files = {
            'data/manifest.json': json.dumps(MANIFEST),
            'data/results/ls/pc/2024.json': json.dumps(PUBLISHED_PC),
            'index.html': '<p>Results: Election Commission of India.</p>',
        }
        for rel, text in files.items():
            write(self.listed, rel, text)
        self.not_yet = not_yet = {}   # path -> how many more requests get 404
        self.answers = answers = {}   # path -> a status to answer with, always
        self.hits = hits = {}         # path -> requests seen

        class Deployment(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                rel = self.path.lstrip('/')
                hits[rel] = hits.get(rel, 0) + 1
                status = answers.get(rel, 200 if rel in files else 404)
                if status == 200 and not_yet.get(rel, 0) > 0:
                    not_yet[rel] -= 1
                    status = 404
                body = files[rel].encode() if status == 200 else b''
                self.send_response(status)
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Deployment)
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def fetch(self, lag=0):
        """Runs the fetch on an UnsleptClock; returns (violations, the sleeps, what it printed)."""
        clock, printed = UnsleptClock(lag), io.StringIO()
        with contextlib.redirect_stdout(printed):
            errs = check_provenance.fetch_mirror(self.base, self.listed / 'data', self.mirror,
                                                 sleep=clock.sleep, clock=clock.read)
        return errs, clock.sleeps, printed.getvalue()

    def test_the_wait_is_three_minutes_in_ten_second_steps(self):
        self.assertEqual((check_provenance.WAIT, check_provenance.RETRY_EVERY, check_provenance.NOT_YET), (180, 10, 404))

    def test_a_host_that_serves_everything_is_asked_once_and_never_waited_for(self):
        errs, sleeps, printed = self.fetch()
        self.assertEqual((errs, sleeps), ([], []))
        self.assertEqual(self.hits, dict.fromkeys(self.files, 1))
        # The one line, whole: it ends in the host's address, whose port is any number
        # (40485, once), so the digits 404 in it say nothing of a file answered 404.
        self.assertEqual(printed, f'remote: fetched 3 of 3 files from {self.base}\n')

    def test_a_file_answered_404_at_first_is_asked_again_until_it_answers(self):
        late = 'data/results/ls/pc/2024.json'
        self.not_yet[late] = 2
        errs, sleeps, printed = self.fetch()
        self.assertEqual(errs, [])
        self.assertEqual(sleeps, [10, 10])
        self.assertEqual(self.hits, {**dict.fromkeys(self.files, 1), late: 3}, 'only the file answered 404 is asked again')
        self.assertEqual((self.mirror / late).read_text(), self.files[late])
        self.assertIn('remote: fetched 3 of 3 files', printed)
        self.assertIn('1 file(s) answered 404 at first and 200 when asked again, within 20 s', printed)
        self.assertIn(f'{late} (asked 3 times)', printed)

    def test_a_file_that_never_answers_is_a_violation_once_the_wait_is_over(self):
        gone = 'data/results/ls/pc/2024.json'
        del self.files[gone]
        errs, sleeps, printed = self.fetch()
        self.assertEqual(len(errs), 1)
        self.assertIn(f'{self.base}{gone} not served (HTTP Error 404', errs[0])
        self.assertIn('asked 19 time(s) over 180 s', errs[0])
        self.assertEqual((sleeps, sum(sleeps)), ([10] * 18, 180), 'the wait is bounded')
        self.assertEqual(self.hits[gone], 19)
        self.assertIn('remote: fetched 2 of 3 files', printed)

    def test_the_wait_is_shared_by_every_missing_file_not_spent_once_for_each(self):
        for gone in ('data/results/ls/pc/2024.json', 'data/manifest.json'):
            del self.files[gone]
        errs, sleeps, _ = self.fetch()
        self.assertEqual(len(errs), 2)
        self.assertEqual(sleeps, [10] * 18)

    def test_the_last_sleep_is_cut_to_what_is_left_of_the_wait(self):
        del self.files['data/results/ls/pc/2024.json']
        errs, sleeps, _ = self.fetch(lag=1)
        self.assertEqual(len(errs), 1)
        self.assertEqual(sleeps, [10] * 16 + [4])

    def test_a_file_that_answers_late_is_still_checked_as_served(self):
        late = 'data/results/ls/pc/2024.json'
        self.files[late] = json.dumps({**PUBLISHED_PC, 'provenance': 'synthetic'})
        self.not_yet[late] = 1
        errs, sleeps, _ = self.fetch()
        self.assertEqual((errs, sleeps), ([], [10]))
        found = check_provenance.check(self.mirror / 'data')
        self.assertTrue(any("provenance is 'synthetic'" in e for e in found), found)

    def test_a_page_that_answers_late_still_has_its_code_fetched_and_checked(self):
        self.files['index.html'] = self.PAGE
        write(self.listed, 'index.html', self.PAGE)
        self.files[self.CHUNK] = 'const note="synthetic seats";'
        self.not_yet['index.html'] = 1
        errs, sleeps, printed = self.fetch()
        self.assertEqual((errs, sleeps), ([], [10]))
        self.assertIn('remote: fetched 4 of 4 files', printed)
        found = check_provenance.check(self.mirror / 'data')
        self.assertTrue(any(f'{self.CHUNK}:1: says "synthetic"' in e for e in found), found)

    def test_page_code_answered_404_at_first_is_asked_again_too(self):
        self.files['index.html'] = self.PAGE
        write(self.listed, 'index.html', self.PAGE)
        self.files[self.CHUNK] = 'const note="published";'
        self.not_yet[self.CHUNK] = 1
        errs, sleeps, _ = self.fetch()
        self.assertEqual((errs, sleeps, self.hits[self.CHUNK]), ([], [10], 2))
        self.assertEqual((self.mirror / self.CHUNK).read_text(), self.files[self.CHUNK])

    def test_page_code_two_tags_name_is_asked_for_once_in_each_pass(self):
        self.files['index.html'] = self.PAGE * 2
        write(self.listed, 'index.html', self.PAGE * 2)
        errs, sleeps, _ = self.fetch()
        self.assertEqual(len(errs), 1, errs)
        self.assertEqual((sleeps, self.hits[self.CHUNK]), ([10] * 18, 19))
        self.assertIn('asked 19 time(s) over 180 s', errs[0])

    def test_any_other_answer_is_a_violation_at_once(self):
        refused = 'data/results/ls/pc/2024.json'
        for status in (403, 500, 503):
            with self.subTest(status=status):
                self.hits.clear()
                self.answers[refused] = status
                errs, sleeps, _ = self.fetch()
                self.assertEqual((len(errs), sleeps, self.hits[refused]), (1, [], 1))
                self.assertIn(f'not served (HTTP Error {status}', errs[0])
                self.assertNotIn('asked', errs[0])


class RemoteBehindTheSignInGate(unittest.TestCase):
    """--remote against a host that answers like one behind Cloudflare Access: a file
    for a request with the service token's two headers, a redirect to another host
    (the login) for one without. That other host is a second local server."""

    def setUp(self):
        import http.server
        import threading
        self.tmp = tempfile.TemporaryDirectory()
        self.listed = Path(self.tmp.name) / 'listed'
        files = {'/data/manifest.json': json.dumps(MANIFEST), '/data/results/ls/pc/2024.json': json.dumps(PUBLISHED_PC),
                 '/index.html': '<p>Results: Election Commission of India.</p>'}
        for path, text in files.items():
            write(self.listed, path.lstrip('/'), json.loads(text) if path.endswith('.json') else text)
        self.login_seen = login_seen = []

        class Login(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                login_seen.append({k.lower(): v for k, v in self.headers.items()})
                self.send_response(200)
                self.send_header('content-length', '2')
                self.end_headers()
                self.wfile.write(b'{}')

            def log_message(self, *a):
                pass

        self.login = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Login)
        login = f'http://127.0.0.1:{self.login.server_address[1]}/login'

        class Gated(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                admitted = (self.headers.get('CF-Access-Client-Id'), self.headers.get('CF-Access-Client-Secret')) == ('id.access', 'the-secret')
                body = files.get(self.path, '').encode() if admitted else b''
                self.send_response(302 if not admitted else 200 if self.path in files else 404)
                if not admitted:
                    self.send_header('location', login)
                self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Gated)
        for server in (self.server, self.login):
            threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}/'

    def tearDown(self):
        for server in (self.server, self.login):
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def run_remote(self, **token):
        env = {k: v for k, v in os.environ.items() if not k.startswith('CF_ACCESS_')}
        return subprocess.run([sys.executable, str(CHECKER), str(self.listed / 'data'), '--remote', self.base],
                              capture_output=True, text=True, env={**env, **token})

    def test_with_the_service_token_the_gated_host_is_read(self):
        r = self.run_remote(CF_ACCESS_CLIENT_ID='id.access', CF_ACCESS_CLIENT_SECRET='the-secret')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('remote: fetched 3 of 3 files', r.stdout)
        self.assertEqual(self.login_seen, [])

    def test_without_it_nothing_is_served_and_the_login_host_is_never_asked(self):
        # A redirect to the sign-in page is not a 404, so nothing is asked twice.
        r = self.run_remote()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn('not served', r.stdout)
        self.assertIn('remote: fetched 0 of 3 files', r.stdout)
        self.assertEqual(self.login_seen, [], 'a redirect to another host was followed')

    def test_a_refused_token_never_reaches_the_login_host(self):
        r = self.run_remote(CF_ACCESS_CLIENT_ID='id.access', CF_ACCESS_CLIENT_SECRET='not-the-secret')
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.login_seen, [], 'the service token was sent on to another host')


class RegistryAgainstD1(unittest.TestCase):
    """--db fails when D1's publisher table and countries/*/sources.json differ."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        write(self.data, 'manifest.json', MANIFEST)
        write(self.data, 'results/ls/pc/2024.json', PUBLISHED_PC)
        write(self.root, 'index.html', '<p>Results: Election Commission of India.</p>')
        self.db = self.root / 'd1.sqlite'
        con = sqlite3.connect(self.db)
        migrations.apply_all(con)
        con.close()

    def tearDown(self):
        self.tmp.cleanup()

    def change(self, sql, params=()):
        con = sqlite3.connect(self.db)
        con.execute('PRAGMA foreign_keys = ON')
        con.execute(sql, params)
        con.commit()
        con.close()

    def run_db(self):
        return subprocess.run([sys.executable, str(CHECKER), str(self.data), '--db', str(self.db)],
                              capture_output=True, text=True)

    def assertFails(self, needle):
        r = self.run_db()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(needle, r.stdout)

    def test_the_migrations_publisher_table_equals_the_registry(self):
        r = self.run_db()
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_publisher_d1_allows_but_the_registry_does_not_fails(self):
        self.change("INSERT INTO publisher (id, country, name, hosts, licence) "
                    "VALUES ('wikipedia', 'IN', 'Wikipedia', '[\"en.wikipedia.org\"]', 'cc-by-sa')")
        self.assertFails("publisher table names 'wikipedia', which no countries/*/sources.json registers")

    def test_a_publisher_table_missing_a_registered_publisher_fails(self):
        self.change("DELETE FROM publisher WHERE id = 'eci'")
        self.assertFails("publisher table lacks registry publisher 'eci'")

    def test_a_publisher_whose_hosts_differ_from_the_registry_fails(self):
        self.change("UPDATE publisher SET hosts = '[\"eci.gov.in\",\"results.eci.gov.in\"]' WHERE id = 'eci'")
        self.assertFails("publisher 'eci' hosts is ['eci.gov.in', 'results.eci.gov.in'], but "
                         "countries/IN/sources.json says ['eci.gov.in', 'old.eci.gov.in']")

    def test_a_publisher_whose_licence_differs_from_the_registry_fails(self):
        self.change("UPDATE publisher SET licence = 'public-domain' WHERE id = 'pib'")
        self.assertFails("publisher 'pib' licence is 'public-domain', but countries/IN/sources.json says 'unchecked'")

    def test_a_d1_source_on_a_subdomain_of_a_registered_host_fails(self):
        self.change("INSERT INTO source (publisher, url, sha256, fetched_at) VALUES (?, ?, ?, ?)",
                    ('eci', 'https://results.eci.gov.in/r.xlsx', '0' * 64, '2026-11-01T00:00:00Z'))
        self.assertFails("url 'https://results.eci.gov.in/r.xlsx' is not https on an allowed publisher host")

    def test_a_schema_with_no_publisher_table_fails(self):
        # the drift: the allow-list back in a CHECK on source.publisher, the table gone
        con = sqlite3.connect(self.db)
        con.executescript("""PRAGMA foreign_keys = OFF;
            DROP TABLE source;
            DROP TABLE publisher;
            CREATE TABLE source (
              id INTEGER PRIMARY KEY,
              publisher TEXT NOT NULL CHECK (publisher IN
                ('eci', 'president-secretariat', 'pmindia', 'pib', 'sansad', 'upcmo', 'mospi-mplads')),
              url TEXT NOT NULL CHECK (url LIKE 'https://%'),
              sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
              fetched_at TEXT NOT NULL, UNIQUE (url, sha256));""")
        con.commit()
        con.close()
        self.assertFails('no publisher allow-list')


class RealData(unittest.TestCase):
    def test_atlas_data_passes_the_gate(self):
        r = run_checker(REAL_DATA)
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == '__main__':
    unittest.main()
