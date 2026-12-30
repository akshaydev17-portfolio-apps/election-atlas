#!/usr/bin/env python3
"""Tests for backend/smoke.py, against a stand-in deployment on 127.0.0.1.

    python3 -m unittest discover -s backend -p 'test_*.py'

The stand-in answers what a healthy atlas answers; each test then breaks one thing
and the check must fail on it. A second server stands for "another host": the
service token's headers must never reach it.

RolloutTest is the minutes after a deploy: one address answered by two versions of
the Worker, the one just deployed and the one before it, each naming its commit, as
Cloudflare's machines do until the deploy has reached all of them.
"""
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke  # noqa: E402

PDF = b'%PDF-1.4 the smallest bill'
BIG = b'%PDF-1.4 ' + b'x' * 200
PDF_PATH = 'data/state-legislation/IN-KA/bills/documents/aa-bills.pdf'
LOGIN = 'https://team.cloudflareaccess.com/cdn-cgi/access/login/preprod.example.com?kid=x'
TOKEN = {'CF_ACCESS_CLIENT_ID': 'id.access', 'CF_ACCESS_CLIENT_SECRET': 'the-secret'}
RIBBON_STYLE = '<style data-site-shell>html::before{content:"PRE-PROD"}</style>'
NO_NOTES = '<p class="none" data-release-notes>No release notes yet.</p>'
SOME_NOTES = ('<main data-release-notes>\n<section><h2>v1.0.0</h2><p>30 December 2026</p>'
              '<ul><li>Added a release notes page.</li></ul></section>\n<section><h2>Before v1.0.0</h2>'
              '<ul><li>MP pages open for every seat.</li></ul></section>\n</main>')

def page(body='', ribbon=False):
    html = f'<html><head><meta charset="utf-8"/>{RIBBON_STYLE if ribbon else ""}</head><body>{body}</body></html>'
    return 200, {'content-type': 'text/html', 'x-site-shell': 'abcdef012345; app=atlas'}, html.encode()


def healthy(ribbon=False):
    """path (with query) -> (status, headers, body) for a deployment with nothing wrong."""
    picker = '<script src="/_site/abcdef012345/site.js"></script>'
    plain = (200, {'content-type': 'application/json'}, b'{}')
    return {
        '/elections/india/': page(ribbon=ribbon),
        '/elections/india/state/': page(ribbon=ribbon),
        '/elections/india/mp/': page(ribbon=ribbon),
        '/elections/india/mla/': page(picker, ribbon=ribbon),
        '/elections/india/data/manifest.json': plain,
        '/elections/india/data/availability.json': plain,
        '/elections/india/data/results/ac/IN-UP/2022.json': plain,
        '/work/election-atlas/state/?s=IN-UP&y=2024': (308, {'location': '{base}/elections/india/state/?s=IN-UP&y=2024'}, b''),
        '/elections?page=1': (308, {'location': '{base}/elections/?page=1'}, b''),
        '/elections/': page(smoke.OPEN_INDIA + smoke.NOTES_LINK, ribbon=ribbon),
        '/elections/index.json': (200, {'content-type': 'application/json'}, b'[{"n":"India","a":[],"s":"india","p":1}]'),
        '/elections/release-notes/': page(NO_NOTES, ribbon=ribbon),
        '/_site/abcdef012345/site.js': (200, {'content-type': 'text/javascript'}, b'//'),
        f'/elections/india/{PDF_PATH}': (200, {'content-type': 'application/pdf'}, PDF),
    }


class Deployment:
    """One stand-in server. `gated` makes it answer like a host behind the Access app.
    `pick(path, asked)`, when given, returns the answer to the `asked`-th request for `path`
    (None: not found), in place of `answers`."""

    def __init__(self, answers=None, gated=False, pick=None):
        self.answers = answers if answers is not None else {}
        self.gated = gated
        self.pick = pick
        self.seen = []  # (path, headers) of every request
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                if outer.gated and (self.headers.get('CF-Access-Client-Id') != TOKEN['CF_ACCESS_CLIENT_ID']
                                    or self.headers.get('CF-Access-Client-Secret') != TOKEN['CF_ACCESS_CLIENT_SECRET']):
                    status, headers, body = 302, {'location': LOGIN}, b''
                elif outer.pick:
                    asked = sum(1 for path, _ in outer.seen if path == self.path)
                    status, headers, body = outer.pick(self.path, asked) or (404, {}, b'Not Found')
                else:
                    status, headers, body = outer.answers.get(self.path, (404, {}, b'Not Found'))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v.replace('{base}', outer.base))
                if 'content-length' not in headers:  # an answer that sets its own is cut short
                    self.send_header('content-length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Fixture(unittest.TestCase):
    """A data directory whose bill manifest lists the stand-in's PDF, and stand-in servers closed after the test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / 'data'
        bills = self.data / 'state-legislation' / 'IN-KA' / 'bills'
        bills.mkdir(parents=True)
        entry = lambda name, body, ok=True: {  # noqa: E731
            'path': f'documents/{name}', 'ok': ok, 'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
        (bills / 'manifest.json').write_text(json.dumps({'entries': [
            entry('zz-bills.pdf', BIG), entry('aa-bills.pdf', PDF), entry('never-fetched.pdf', b'', ok=False),
            {'path': 'index.json', 'ok': True, 'bytes': 2, 'sha256': 'x'}]}))
        self.servers = []

    def deployment(self, **kwargs):
        d = Deployment(**kwargs)
        self.servers.append(d)
        self.addCleanup(d.close)
        return d

    def run_smoke(self, base, *args, environ=None):
        lines = []
        code = smoke.main([base, '--data', str(self.data), '--wait', '0', *args], environ=environ or {}, out=lines.append)
        return code, '\n'.join(lines)


class SmokeTest(Fixture):
    def test_a_healthy_live_deployment_passes(self):
        d = self.deployment(answers=healthy())
        code, out = self.run_smoke(d.base, '--shell', 'live')
        self.assertEqual(code, 0, out)
        self.assertIn('smoke: 0 failure(s)', out)
        self.assertNotIn('FAIL', out)

    def test_a_healthy_pre_prod_deployment_passes_through_the_gate_with_the_token(self):
        d = self.deployment(answers=healthy(ribbon=True), gated=True)
        code, out = self.run_smoke(d.base, '--shell', 'preprod', environ=TOKEN)
        self.assertEqual(code, 0, out)
        self.assertIn('with the Access service token', out)

    def test_without_the_token_a_gated_host_fails_at_once_and_says_why(self):
        d = self.deployment(answers=healthy(ribbon=True), gated=True)
        code, out = self.run_smoke(d.base, '--shell', 'preprod', '--wait', '600')
        self.assertEqual(code, 1)
        self.assertIn('the sign-in gate did not let the request through', out)
        self.assertEqual(len(d.seen), 1, 'a redirect to the login is not waited on')

    def test_half_a_token_is_no_token(self):
        self.assertEqual(smoke.access_headers({'CF_ACCESS_CLIENT_ID': 'id.access', 'CF_ACCESS_CLIENT_SECRET': ' '}), {})
        self.assertEqual(smoke.access_headers(TOKEN), {'CF-Access-Client-Id': 'id.access', 'CF-Access-Client-Secret': 'the-secret'})

    def test_the_token_goes_to_the_base_host_and_to_no_other(self):
        other = self.deployment(answers={'/_site/abcdef012345/site.js': (200, {}, b'//')})
        d = self.deployment(answers=healthy(ribbon=True), gated=True)
        code, out = self.run_smoke(d.base, '--shell', 'preprod', '--site', other.base, environ=TOKEN)
        self.assertEqual(code, 0, out)
        self.assertEqual([path for path, _ in other.seen], ['/_site/abcdef012345/site.js'])
        for _, headers in other.seen:
            self.assertNotIn('cf-access-client-id', headers)
            self.assertNotIn('cf-access-client-secret', headers)
        self.assertTrue(all(h.get('cf-access-client-secret') == 'the-secret' for _, h in d.seen))

    def test_a_redirect_is_reported_and_never_followed(self):
        other = self.deployment(answers={})
        answers = healthy()
        answers['/elections?page=1'] = (308, {'location': f'{other.base}/elections/?page=1'}, b'')
        d = self.deployment(answers=answers)
        code, out = self.run_smoke(d.base, environ=TOKEN)
        self.assertEqual(code, 1)
        self.assertIn(f'FAIL 308 /elections?page=1 -> {other.base}/elections/?page=1', out)
        self.assertEqual(other.seen, [], 'the redirect target was requested')

    def test_the_old_address_must_redirect_to_the_same_path_query_kept(self):
        answers = healthy()
        answers['/work/election-atlas/state/?s=IN-UP&y=2024'] = (308, {'location': '{base}/elections/india/state/'}, b'')
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL 308 /work/election-atlas/state/?s=IN-UP&y=2024', out)

    def test_a_page_site_shell_did_not_compose_fails(self):
        answers = healthy()
        status, headers, body = answers['/elections/india/mp/']
        answers['/elections/india/mp/'] = (status, {'content-type': 'text/html'}, body)
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL x-site-shell: (none) /elections/india/mp/', out)

    def test_a_listed_country_s_page_must_answer_and_be_composed(self):
        listed = (200, {'content-type': 'application/json'}, b'[{"s":"india"},{"s":"united-kingdom"}]')
        answers = {**healthy(), '/elections/index.json': listed}
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL 404 /elections/united-kingdom/', out)
        answers['/elections/united-kingdom/'] = (200, {'content-type': 'text/html'}, b'<html></html>')
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL x-site-shell: (none) /elections/united-kingdom/', out)
        answers['/elections/united-kingdom/'] = page()
        code, out = self.run_smoke(self.deployment(answers=answers).base, '--shell', 'live')
        self.assertEqual(code, 0, out)

    def test_a_country_the_list_does_not_name_is_not_asked_for(self):
        d = self.deployment(answers=healthy())
        code, out = self.run_smoke(d.base)
        self.assertEqual(code, 0, out)
        self.assertNotIn('/elections/united-kingdom/', [path for path, _ in d.seen])

    def test_pre_prod_composed_by_the_live_shell_fails(self):
        code, out = self.run_smoke(self.deployment(answers=healthy(ribbon=False)).base, '--shell', 'preprod')
        self.assertEqual(code, 1)
        self.assertIn('composed by the live site-shell, not site-shell-preprod', out)

    def test_the_live_site_composed_by_the_pre_prod_shell_fails(self):
        code, out = self.run_smoke(self.deployment(answers=healthy(ribbon=True)).base, '--shell', 'live')
        self.assertEqual(code, 1)
        self.assertIn('composed by site-shell-preprod, not the live site-shell', out)

    def test_without_shell_the_ribbon_is_not_judged(self):
        for ribbon in (True, False):
            code, out = self.run_smoke(self.deployment(answers=healthy(ribbon=ribbon)).base)
            self.assertEqual(code, 0, out)

    def test_a_bill_pdf_missing_from_the_bucket_fails_and_names_the_upload(self):
        answers = healthy()
        del answers[f'/elections/india/{PDF_PATH}']
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn(f'FAIL 404 /elections/india/{PDF_PATH}', out)
        self.assertIn('Upload bill PDFs to R2', out)

    def test_a_bill_pdf_with_other_bytes_fails(self):
        answers = healthy()
        answers[f'/elections/india/{PDF_PATH}'] = (200, {'content-type': 'application/pdf'}, PDF[:-1] + b'?')
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn("the manifest says", out)

    def test_the_smallest_fetched_pdf_is_the_one_asked_for(self):
        self.assertEqual(smoke.smallest_pdf(self.data), (PDF_PATH, hashlib.sha256(PDF).hexdigest(), len(PDF)))
        self.assertIsNone(smoke.smallest_pdf(Path(self.tmp.name) / 'nothing-here'))

    def test_a_country_list_without_india_passes_only_with_pending_ok(self):
        answers = healthy()
        answers['/elections/'] = page('<p>Not available yet</p>' + smoke.NOTES_LINK)
        d = self.deployment(answers=answers)
        self.assertEqual(self.run_smoke(d.base)[0], 1)
        code, out = self.run_smoke(d.base, '--pending-ok')
        self.assertEqual(code, 0, out)
        answers['/elections/'] = page('<p>Not available yet</p><article>a card</article>' + smoke.NOTES_LINK)
        self.assertEqual(self.run_smoke(d.base, '--pending-ok')[0], 1)

    def test_the_release_notes_page_passes_with_notes_and_with_none(self):
        for body in (f'<main>{NO_NOTES}</main>', SOME_NOTES):
            answers = healthy()
            answers['/elections/release-notes/'] = page(body)
            code, out = self.run_smoke(self.deployment(answers=answers).base)
            self.assertEqual(code, 0, out)
            self.assertIn('ok   /elections/release-notes/ has one place for its notes', out)
            self.assertIn('ok   x-site-shell: abcdef012345; app=atlas /elections/release-notes/', out)

    def test_a_release_notes_page_that_is_missing_or_has_no_place_for_notes_fails(self):
        answers = healthy()
        del answers['/elections/release-notes/']
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL 404 /elections/release-notes/', out)
        for body, found in (('<p>some other page</p>', 0), (NO_NOTES + SOME_NOTES, 2)):
            answers = healthy()
            answers['/elections/release-notes/'] = page(body)
            code, out = self.run_smoke(self.deployment(answers=answers).base)
            self.assertEqual(code, 1)
            self.assertIn(f'FAIL /elections/release-notes/ has one place for its notes — the page has {found}', out)

    def test_a_release_notes_page_site_shell_did_not_compose_fails(self):
        answers = healthy()
        answers['/elections/release-notes/'] = (200, {'content-type': 'text/html'}, NO_NOTES.encode())
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL x-site-shell: (none) /elections/release-notes/', out)

    def test_a_country_list_that_does_not_link_the_release_notes_fails(self):
        answers = healthy()
        answers['/elections/'] = page(smoke.OPEN_INDIA)
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL /elections/ links the release notes', out)

    def test_a_missing_data_file_fails(self):
        answers = healthy()
        del answers['/elections/india/data/availability.json']
        code, out = self.run_smoke(self.deployment(answers=answers).base)
        self.assertEqual(code, 1)
        self.assertIn('FAIL 404 /elections/india/data/availability.json', out)

    def test_a_403_that_is_not_the_workers_is_named(self):
        answers = {'/elections/india/': (403, {'cf-mitigated': 'challenge'}, b'blocked')}
        code, out = self.run_smoke(self.deployment(answers=answers).base, '--wait', '600')
        self.assertEqual(code, 1)
        self.assertIn('answered 403 before the Worker (cf-mitigated: challenge)', out)

    def test_a_wrong_token_answered_401_fails_at_once_and_names_the_token(self):
        # The hosted gate answers a token it does not know with 401 and no redirect.
        d = self.deployment(answers={'/elections/india/': (401, {}, b'')})
        code, out = self.run_smoke(d.base, '--shell', 'preprod', '--wait', '1', environ=TOKEN)
        self.assertEqual(code, 1)
        self.assertIn('answered 401 before the Worker: Cloudflare refused this client or its service token', out)
        self.assertEqual(len(d.seen), 1, 'a refused token is not waited on')

    def test_a_host_that_does_not_answer_fails(self):
        d = self.deployment()
        d.close()
        code, out = self.run_smoke(d.base)
        self.assertEqual(code, 1)
        self.assertIn('no answer', out)

    def test_an_answer_cut_short_is_a_failed_check(self):
        for status in (200, 401):
            with self.subTest(status):
                answers = healthy()
                answers['/elections/india/mp/'] = (status, {'content-length': '100'}, b'cut')
                code, out = self.run_smoke(self.deployment(answers=answers).base)
                self.assertEqual(code, 1)
                self.assertIn('FAIL 0 /elections/india/mp/ — no answer (IncompleteRead', out)
                self.assertIn('smoke: ', out.splitlines()[-1], 'the other checks still ran')

    def test_a_root_answer_cut_short_is_asked_for_again(self):
        for status in (200, 401):
            with self.subTest(status):
                d = self.deployment(answers={smoke.ATLAS: (status, {'content-length': '100'}, b'cut')})
                check = smoke.Smoke(smoke.Client(d.base, {}))
                res = check.wait_for_root(60, sleep=lambda _: d.answers.update(healthy()))
                self.assertEqual(res.status, 200)
                self.assertEqual(len(d.seen), 2)

    def test_the_base_url_is_an_origin(self):
        for bad in ('preprod.example.com', 'https://preprod.example.com/elections/', 'https://preprod.example.com/?x=1'):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_smoke(bad)


NEW = '61dfef9bbe2583725a0d4c55c6a14c168108938e'   # the commit the deploy under test made a version of
OLD = '04543f3aa2f0c5b1d6e7f8091a2b3c4d5e6f7081'   # the commit the version before it was made from
# What the assets serve without running the Worker, and what site-shell serves: no answer of the Worker's.
NOT_THE_WORKERS = ('/elections/india/data/manifest.json', '/elections/india/data/availability.json',
                   '/elections/india/data/results/ac/IN-UP/2022.json', '/elections/index.json', '/_site/abcdef012345/site.js')


class Version:
    """One version of the Worker: its answers, each of the Worker's own naming the version's commit
    (commit=None: a version from before the Worker named one), a path it does not have included."""

    def __init__(self, commit, answers):
        self.commit, self.answers = commit, answers

    def answer(self, path):
        status, headers, body = self.answers.get(path, (404, {}, b''))
        if self.commit and path not in NOT_THE_WORKERS:
            headers = {**headers, smoke.COMMIT_HEADER: self.commit}
        return status, headers, body


def previous(commit=OLD):
    """The version before the deploy: no release-notes page, and a country list that does not link it."""
    answers = healthy(ribbon=True)
    del answers[smoke.NOTES]
    answers[smoke.LIST] = page(smoke.OPEN_INDIA, ribbon=True)
    return Version(commit, answers)


class Clock:
    """Time that passes only while the check sleeps."""

    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class RolloutTest(Fixture):
    def rollout(self, pick):
        """A pre-prod host on which `pick(path, asked)` says which Version answers the asked-th request for path."""
        return self.deployment(pick=lambda path, asked: pick(path, asked).answer(path))

    def check(self, d, *, commit=NEW, wait=120):
        clock, lines = Clock(), []
        check = smoke.Smoke(smoke.Client(d.base, {}), lines.append, commit=commit, sleep=clock.sleep, clock=clock)
        failures = check.run(site=d.base, shell='preprod', pending_ok=False, data_dir=str(self.data), wait=wait)
        return failures, '\n'.join(lines), clock

    def asked(self, d, path):
        return sum(1 for seen, _ in d.seen if seen == path)

    def test_the_commit_that_was_deployed_answers_and_every_check_runs(self):
        d = self.rollout(lambda path, asked: Version(NEW, healthy(ribbon=True)))
        code, out = self.run_smoke(d.base, '--shell', 'preprod', '--commit', NEW)
        self.assertEqual(code, 0, out)
        self.assertIn(f'for commit {NEW}', out.splitlines()[0])
        self.assertIn(f'ok   commit {NEW[:12]} answers /elections/india/: 3 answers in a row', out)
        self.assertNotIn('late ', out)
        self.assertEqual([path for path, _ in d.seen[:4]], [smoke.ATLAS] * 4, 'three in a row, then the root as the first page')
        self.assertEqual(self.asked(d, smoke.NOTES), 1)

    def test_run_52544794878_the_version_before_answers_the_new_page_once_and_the_check_asks_again(self):
        # In the 3 s after the deploy the two versions took turns answering (Cloudflare's log, ADR 0005).
        # Run here is the one answer that failed the run: the version before answering the page only the
        # new version has, with a 404. Its other answers were pages both versions have.
        new = Version(NEW, healthy(ribbon=True))
        for before in (previous(), previous(commit=None)):  # the second: 61dfef9's predecessor named no commit
            with self.subTest(names=before.commit):
                d = self.rollout(lambda path, asked: before if path == smoke.NOTES and asked == 1 else new)
                failures, out, clock = self.check(d)
                self.assertEqual(failures, 0, out)
                who = f'commit {OLD[:12]}' if before.commit else 'a version that names no commit'
                self.assertIn(f"late {smoke.NOTES} — first answered 404 by {who}; this deploy's commit answered at asking 2, 5 s later", out)
                self.assertIn(f'ok   200 {smoke.NOTES}', out)
                self.assertIn(f'ok   {smoke.NOTES} has one place for its notes', out)
                self.assertEqual(self.asked(d, smoke.NOTES), 2)
                self.assertEqual(clock.slept, [smoke.ASK_EVERY])
                self.assertTrue(all(self.asked(d, path) == 1 for path in healthy() if path not in (smoke.ATLAS, smoke.NOTES)),
                                'nothing else is asked twice')

    def test_without_the_commit_the_same_rollout_fails_as_the_run_did(self):
        new = Version(NEW, healthy(ribbon=True))
        d = self.rollout(lambda path, asked: previous() if path == smoke.NOTES and asked == 1 else new)
        failures, out, _ = self.check(d, commit=None)
        self.assertEqual(failures, 1)
        self.assertIn(f'ok   {smoke.LIST} links the release notes', out)
        self.assertIn(f'FAIL 404 {smoke.NOTES} — expected 200', out)

    def test_no_page_is_checked_before_the_commit_has_answered_three_times_in_a_row(self):
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        # the root: the version before twice, the new one, the version before again, then the new one for good
        order = [before, before, new, before]
        d = self.rollout(lambda path, asked: order[asked - 1] if path == smoke.ATLAS and asked <= len(order) else new)
        failures, out, clock = self.check(d)
        self.assertEqual(failures, 0, out)
        roots = len(order) + smoke.IN_A_ROW + 1
        self.assertEqual([path for path, _ in d.seen[:roots]], [smoke.ATLAS] * roots, 'only the root until three answers in a row')
        self.assertNotEqual(d.seen[roots][0], smoke.ATLAS)
        self.assertIn(f'ok   commit {NEW[:12]} answers /elections/india/: 3 answers in a row, after 3 that did not name it over 15 s, the last of them commit {OLD[:12]}', out)
        self.assertEqual(clock.slept, [smoke.ASK_EVERY] * 3, 'a wait only after an answer from another version')

    def test_a_deploy_that_never_answers_fails_within_the_wait_and_checks_no_page(self):
        for before in (previous(), previous(commit=None)):
            with self.subTest(names=before.commit):
                d = self.rollout(lambda path, asked: before)
                failures, out, clock = self.check(d, wait=30)
                self.assertEqual(failures, 1)
                who = f'commit {OLD[:12]}' if before.commit else 'a version that names no commit'
                self.assertIn(f"FAIL 200 /elections/india/ — answered by {who}, not by this deploy's commit {NEW[:12]}, 30 s after this check began", out)
                self.assertIn('No page was checked', out)
                self.assertEqual({path for path, _ in d.seen}, {smoke.ATLAS})
                self.assertEqual(len(d.seen), 7, 'asked every 5 s for 30 s, and no longer')
                self.assertEqual(len(out.splitlines()), 1)

    def test_an_answer_the_deployed_commit_gave_is_never_asked_twice_a_404_included(self):
        answers = healthy(ribbon=True)
        del answers[smoke.NOTES]
        d = self.rollout(lambda path, asked: Version(NEW, answers))
        failures, out, clock = self.check(d)
        self.assertEqual(failures, 1)
        self.assertIn(f'FAIL 404 {smoke.NOTES} — expected 200', out)
        self.assertEqual(self.asked(d, smoke.NOTES), 1)
        self.assertEqual(clock.slept, [], 'no check passes by being repeated')

    def test_a_server_error_that_names_no_commit_is_asked_once_and_fails_as_one(self):
        # The deployed script threw: Cloudflare answers 500 for it, with no commit named.
        new = Version(NEW, healthy(ribbon=True))
        pdf, redirect = f'/elections/india/{PDF_PATH}', '/elections?page=1'
        for path in (smoke.NOTES, pdf, redirect):
            for steady in (False, True):
                with self.subTest(path, steady=steady):
                    threw = Version(None, {path: (500, {'cf-ray': 'abc-BOM'}, b'')})
                    d = self.rollout(lambda p, asked: threw if p == path and (steady or asked == 1) else new)
                    failures, out, clock = self.check(d)
                    self.assertEqual(failures, 1, out)
                    self.assertRegex(out, rf'(?m)^FAIL 500 {re.escape(path)}.* — a server error that names no commit \(cf-ray abc-BOM\)$')
                    self.assertNotIn('late ', out)
                    self.assertEqual(self.asked(d, path), 1)
                    self.assertEqual(clock.slept, [], 'none of the --wait time is spent on it')

    def test_a_server_error_at_a_later_asking_ends_the_asking(self):
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        threw = Version(None, {smoke.NOTES: (500, {}, b'')})
        d = self.rollout(lambda path, asked: {1: before, 2: threw}.get(asked, new) if path == smoke.NOTES else new)
        failures, out, _ = self.check(d)
        self.assertEqual(failures, 1, out)
        self.assertIn(f'FAIL 500 {smoke.NOTES} — a server error that names no commit', out)
        self.assertNotIn('late ', out)
        self.assertEqual(self.asked(d, smoke.NOTES), 2)

    def test_the_wait_for_the_commit_goes_on_through_a_server_error_within_its_bound(self):
        new = Version(NEW, healthy(ribbon=True))
        threw = Version(None, {smoke.ATLAS: (500, {}, b'')})
        d = self.rollout(lambda path, asked: threw if path == smoke.ATLAS and asked == 1 else new)
        failures, out, _ = self.check(d)
        self.assertEqual(failures, 0, out)
        self.assertIn('after 1 that did not name it over 5 s, the last of them a server error that names no commit', out)
        d = self.rollout(lambda path, asked: threw)
        failures, out, clock = self.check(d, wait=10)
        self.assertEqual(failures, 1)
        self.assertIn(f'FAIL 500 {smoke.ATLAS} — a server error that names no commit, 10 s after this check began', out)
        self.assertNotIn('the deploy has not reached', out)
        self.assertEqual(clock.slept, [smoke.ASK_EVERY] * 2)

    def test_a_page_only_the_version_before_ever_answers_fails_whatever_its_status(self):
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        mp = '/elections/india/mp/'
        d = self.rollout(lambda path, asked: before if path == mp else new)
        failures, out, clock = self.check(d, wait=20)
        self.assertEqual(failures, 1, out)
        self.assertIn(f"FAIL 200 {mp} — answered by commit {OLD[:12]}, not by this deploy's commit {NEW[:12]}", out)
        self.assertEqual(self.asked(d, mp), 5, 'asked again every 5 s for 20 s')
        self.assertNotIn(f'x-site-shell: abcdef012345; app=atlas {mp}', out, 'another version\'s page is not judged as this deploy\'s')

    def test_the_time_for_asking_again_is_one_span_for_the_whole_run(self):
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        late = ('/elections/india/state/', '/elections/india/mp/', '/elections/india/mla/')
        d = self.rollout(lambda path, asked: before if path in late and asked <= 2 else new)
        failures, out, clock = self.check(d, wait=15)
        self.assertEqual(failures, 2, out)   # state/ used 10 s, mp/ the last 5 and one more asking; mla/ had no time left
        self.assertEqual(sum(clock.slept), 15)
        self.assertEqual([self.asked(d, path) for path in late], [3, 2, 1])

    def test_the_version_before_answering_with_its_own_page_is_asked_again_too(self):
        # A page both versions have, changed by the deploy: the version before answers 200 with the old page.
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        d = self.rollout(lambda path, asked: before if path in (smoke.LIST, '/elections?page=1') and asked == 1 else new)
        failures, out, _ = self.check(d)
        self.assertEqual(failures, 0, out)
        self.assertIn(f'late {smoke.LIST} — first answered 200 by commit {OLD[:12]}', out)
        self.assertIn(f'late /elections?page=1 — first answered 308 by commit {OLD[:12]}', out)
        self.assertIn(f'ok   {smoke.LIST} links the release notes', out)

    def test_the_bill_pdf_is_the_workers_answer_too(self):
        new, before = Version(NEW, healthy(ribbon=True)), previous()
        pdf = f'/elections/india/{PDF_PATH}'
        del before.answers[pdf]
        d = self.rollout(lambda path, asked: before if path == pdf and asked == 1 else new)
        failures, out, _ = self.check(d)
        self.assertEqual(failures, 0, out)
        self.assertIn(f'late {pdf} — first answered 404 by commit {OLD[:12]}', out)

    def test_a_refusal_ends_the_wait_for_the_commit_at_once(self):
        d = self.deployment(answers=healthy(ribbon=True), gated=True)
        code, out = self.run_smoke(d.base, '--shell', 'preprod', '--commit', NEW, '--wait', '600')
        self.assertEqual(code, 1)
        self.assertIn('the sign-in gate did not let the request through', out)
        self.assertEqual(len(d.seen), 1)

    def test_a_host_that_does_not_answer_is_waited_for_and_then_named(self):
        d = self.deployment()
        d.close()
        clock, lines = Clock(), []
        check = smoke.Smoke(smoke.Client(d.base, {}), lines.append, commit=NEW, sleep=clock.sleep, clock=clock)
        self.assertEqual(check.run(site=d.base, shell=None, pending_ok=False, data_dir=str(self.data), wait=10), 1)
        self.assertIn('FAIL 0 /elections/india/ — no answer', lines[0])
        self.assertEqual(clock.slept, [5, 5])

    def test_the_commit_is_a_sha_not_any_text(self):
        for bad in ('', 'two words', 'a\nb'):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_smoke('https://preprod.example.com', '--commit', bad)


if __name__ == '__main__':
    unittest.main()
