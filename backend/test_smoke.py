#!/usr/bin/env python3
"""Tests for backend/smoke.py, against a stand-in deployment on 127.0.0.1.

    python3 -m unittest discover -s backend -p 'test_*.py'

The stand-in answers what a healthy atlas answers; each test then breaks one thing
and the check must fail on it. A second server stands for "another host": the
service token's headers must never reach it.
"""
import contextlib
import hashlib
import io
import json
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
SOME_NOTES = ('<ol class="notes" data-release-notes>\n<li><time datetime="2027-01-20">20 January 2027</time>'
              '<ul><li>MP pages open for every seat.</li></ul></li>\n</ol>')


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
        '/elections/index.json': plain,
        '/elections/release-notes/': page(NO_NOTES, ribbon=ribbon),
        '/_site/abcdef012345/site.js': (200, {'content-type': 'text/javascript'}, b'//'),
        f'/elections/india/{PDF_PATH}': (200, {'content-type': 'application/pdf'}, PDF),
    }


class Deployment:
    """One stand-in server. `gated` makes it answer like a host behind the Access app."""

    def __init__(self, answers=None, gated=False):
        self.answers = answers if answers is not None else {}
        self.gated = gated
        self.seen = []  # (path, headers) of every request
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                if outer.gated and (self.headers.get('CF-Access-Client-Id') != TOKEN['CF_ACCESS_CLIENT_ID']
                                    or self.headers.get('CF-Access-Client-Secret') != TOKEN['CF_ACCESS_CLIENT_SECRET']):
                    status, headers, body = 302, {'location': LOGIN}, b''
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


class SmokeTest(unittest.TestCase):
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
        for body in (NO_NOTES, SOME_NOTES):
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


if __name__ == '__main__':
    unittest.main()
