#!/usr/bin/env python3
"""Smoke-check a deployed Election Atlas at a base URL.

    python3 backend/smoke.py https://preprod.akshayprabhakant.com --shell preprod
    python3 backend/smoke.py https://election-atlas.<subdomain>.workers.dev \\
        --site https://akshayprabhakant.com --shell live

The same requests against either deployment. Each line is one of them:

  1. the atlas root answers 200 (waited for, as a new deploy takes a moment);
  2. the four pages and three data files answer 200;
  3. the old address answers 308 to the same path under /elections/india/, query kept;
  4. /elections answers 308 to /elections/, the country list lists India (or, with
     --pending-ok, says "Not available yet" and lists no country), and its search
     index answers;
  5. the country list links the release notes, and that page answers 200 with one
     place for its notes: the notes themselves, or the line that says there are none
     (which ones is the switch store's to say, not this check's);
  6. the six pages are composed by site-shell (the x-site-shell header), and by the
     right one: with --shell preprod every page carries the PRE-PROD ribbon
     site-shell-preprod adds, with --shell live none does;
  7. the picker script a page links under /_site/ answers on --site (default: the
     base URL), where that path is site-shell's;
  8. one bill PDF, the smallest the committed bill manifests list, comes back from the
     R2 bucket byte for byte (its sha256 is the manifest's).

The pre-prod host is behind one Cloudflare Access app. With CF_ACCESS_CLIENT_ID and
CF_ACCESS_CLIENT_SECRET set (the service token "preprod-checks"), every request to the
base URL's own host carries them as the CF-Access-Client-Id and
CF-Access-Client-Secret headers. They are sent to no other host, and no redirect is
followed, so they cannot leave it. Without them a gated host answers with a redirect
to the sign-in page, which this check reports as such and fails on.

Exits 0 only when every check passed, 1 otherwise. It only sends GET requests.
"""
import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ATLAS = '/elections/india/'
LIST = '/elections/'
OLD = '/work/election-atlas/'
FILES = ['', 'data/manifest.json', 'data/availability.json', 'data/results/ac/IN-UP/2022.json',
         'state/', 'mp/', 'mla/']
PAGES = ['', 'state/', 'mp/', 'mla/']
OPEN_INDIA = '<a class="btn" href="/elections/india/">Open India</a>'
NOTES = '/elections/release-notes/'
NOTES_LINK = f'<a href="{NOTES}">Release notes</a>'
# The one element of the release-notes page that holds its notes: the list the Worker
# writes, or the line the page is built with (backend/src/release-notes.js).
NOTES_PLACE = re.compile(r'<(?:ol class="notes"|p class="none") data-release-notes>')
# What site-shell-preprod adds to every page it composes (site-themes, shell/preprod.ts).
RIBBON = re.compile(r'<style data-site-shell>[^<]*PRE-PROD')
PICKER = re.compile(r'"(/_site/[0-9a-f]{12}/site\.js)"')
ACCESS_HEADERS = {'CF_ACCESS_CLIENT_ID': 'CF-Access-Client-Id', 'CF_ACCESS_CLIENT_SECRET': 'CF-Access-Client-Secret'}
USER_AGENT = 'election-atlas-smoke/1'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer to report, never a request to follow."""

    def redirect_request(self, *args, **kwargs):
        return None


class Response:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self):
        return self.body.decode('utf-8', 'replace')

    @property
    def location(self):
        return self.headers.get('location') or ''


def access_headers(environ):
    """The service token's two headers, or {} unless both values are set."""
    values = {header: (environ.get(name) or '').strip() for name, header in ACCESS_HEADERS.items()}
    return values if all(values.values()) else {}


class Client:
    """GETs that follow no redirect and give the gate's headers to the base URL's host only."""

    def __init__(self, base, gate_headers, timeout=60):
        self.base = base.rstrip('/')
        self.origin = _origin(self.base)
        self.gate_headers = gate_headers
        self.timeout = timeout
        self.opener = urllib.request.build_opener(_NoRedirect)

    def get(self, url):
        if url.startswith('/'):
            url = self.base + url
        headers = {'user-agent': USER_AGENT}
        if _origin(url) == self.origin:
            headers.update(self.gate_headers)
        try:
            try:
                r = self.opener.open(urllib.request.Request(url, headers=headers), timeout=self.timeout)
            except urllib.error.HTTPError as e:
                r = e  # an error status is an answer too, and its body can be cut short like any other
            with r:
                return Response(r.status, r.headers, r.read())
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            return Response(0, {}, str(getattr(e, 'reason', e)).encode())


def _origin(url):
    u = urlparse(url)
    return f'{u.scheme}://{u.netloc}'.lower()


def refusal(res):
    """Why a response is not the Worker's answer at all, or None when it may be."""
    host = urlparse(res.location).hostname or ''
    if 300 <= res.status < 400 and host.endswith('.cloudflareaccess.com'):
        return ('the sign-in gate did not let the request through (a redirect to the Access login): '
                'the service token is not set, is wrong, or is not admitted by the app\'s Service Auth policy')
    if res.status in (401, 403) and res.headers.get('x-site-shell') is None:
        mitigated = res.headers.get('cf-mitigated')
        return (f'answered {res.status} before the Worker' + (f' (cf-mitigated: {mitigated})' if mitigated else '')
                + ': Cloudflare refused this client or its service token')
    if res.status == 0:
        return f'no answer ({res.text})'
    return None


def smallest_pdf(data_dir):
    """(atlas-relative path, sha256, bytes) of the smallest fetched PDF the bill manifests list, or None."""
    best = None
    for manifest in sorted(Path(data_dir).glob('state-legislation/*/bills/manifest.json')):
        for entry in json.loads(manifest.read_text(encoding='utf-8')).get('entries', []):
            path, size = str(entry.get('path', '')), entry.get('bytes')
            if not path.endswith('.pdf') or not entry.get('ok') or not isinstance(size, int) or not entry.get('sha256'):
                continue
            rel = 'data/' + (manifest.parent / path).relative_to(data_dir).as_posix()
            if best is None or (size, rel) < (best[2], best[0]):
                best = (rel, entry['sha256'], size)
    return best


class Smoke:
    def __init__(self, client, out=print):
        self.client, self.out, self.failures = client, out, 0

    def check(self, ok, line, why=''):
        self.out(f'{"ok  " if ok else "FAIL"} {line}{"" if ok or not why else " — " + why}')
        if not ok:
            self.failures += 1
        return ok

    def expect_status(self, path, want=200):
        res = self.client.get(path)
        self.check(res.status == want, f'{res.status} {path}', refusal(res) or f'expected {want}')
        return res

    def expect_redirect(self, path, to):
        res = self.client.get(path)
        self.check(res.status == 308 and res.location == to, f'{res.status} {path} -> {res.location or "(no location)"}',
                   refusal(res) or f'expected 308 to {to}')

    def wait_for_root(self, seconds, sleep=time.sleep):
        """A new deploy can take a moment to answer: wait for the atlas root, unless the answer is a refusal."""
        deadline = time.monotonic() + seconds
        while True:
            res = self.client.get(ATLAS)
            if res.status == 200 or (refusal(res) and res.status != 0) or time.monotonic() >= deadline:
                return res
            sleep(5)

    def run(self, *, site, shell, pending_ok, data_dir, wait):
        base = self.client.base
        root = self.wait_for_root(wait)
        if not self.check(root.status == 200, f'{root.status} {ATLAS}', refusal(root) or 'the atlas root does not answer 200'):
            return self.failures

        pages = {ATLAS: root}
        for rel in FILES[1:]:
            res = self.expect_status(ATLAS + rel)
            if rel in PAGES:
                pages[ATLAS + rel] = res
        self.expect_redirect(f'{OLD}state/?s=IN-UP&y=2024', f'{base}{ATLAS}state/?s=IN-UP&y=2024')
        self.expect_redirect('/elections?page=1', f'{base}{LIST}?page=1')

        listing = self.expect_status(LIST)
        pages[LIST] = listing
        if listing.status == 200:
            html = listing.text
            pending = pending_ok and 'Not available yet' in html and '<article' not in html
            self.check(OPEN_INDIA in html or pending, f'{LIST} lists India' if OPEN_INDIA in html else f'{LIST} lists no country yet',
                       'the country list has no "Open India" card')
            self.check(NOTES_LINK in html, f'{LIST} links the release notes', f'the country list has no link to {NOTES}')
        self.expect_status(f'{LIST}index.json')

        notes = self.expect_status(NOTES)
        pages[NOTES] = notes
        if notes.status == 200:
            places = len(NOTES_PLACE.findall(notes.text))
            self.check(places == 1, f'{NOTES} has one place for its notes', f'the page has {places}')

        for path, res in pages.items():
            if res.status != 200:
                continue
            composed = res.headers.get('x-site-shell')
            self.check(bool(composed), f'x-site-shell: {composed or "(none)"} {path}', 'the page was not composed by site-shell')
            if shell:
                ribbon = bool(RIBBON.search(res.text))
                self.check(ribbon == (shell == 'preprod'), f'{path} {"carries" if ribbon else "has no"} PRE-PROD ribbon',
                           'composed by the live site-shell, not site-shell-preprod' if shell == 'preprod'
                           else 'composed by site-shell-preprod, not the live site-shell')

        last = pages.get(ATLAS + PAGES[-1])
        picker = PICKER.search(last.text) if last is not None and last.status == 200 else None
        if self.check(picker is not None, f'{ATLAS + PAGES[-1]} links the picker script under /_site/', 'no /_site/<build>/site.js in the page'):
            res = self.client.get(site.rstrip('/') + picker.group(1))
            self.check(res.status == 200, f'{res.status} {site.rstrip("/")}{picker.group(1)}', refusal(res) or 'expected 200')

        pdf = smallest_pdf(data_dir)
        if self.check(pdf is not None, f'a bill PDF to ask for, from the manifests under {data_dir}', 'no bill manifest lists a fetched PDF'):
            rel, sha256, size = pdf
            res = self.client.get(ATLAS + rel)
            if self.check(res.status == 200, f'{res.status} {ATLAS}{rel}',
                          refusal(res) or ('not in the R2 bucket: run "Upload bill PDFs to R2" for this environment'
                                           if res.status == 404 else 'expected 200')):
                got = hashlib.sha256(res.body).hexdigest()
                self.check(got == sha256 and len(res.body) == size, f'{len(res.body)} B, sha256 {got[:12]}… is the manifest\'s',
                           f'the manifest says {size} B, sha256 {sha256[:12]}…')
        return self.failures


def main(argv=None, environ=os.environ, out=print):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('base', help='the deployment\'s origin, e.g. https://preprod.akshayprabhakant.com')
    ap.add_argument('--site', help='the origin that serves /_site/ (site-shell\'s shared files); default: the base URL')
    ap.add_argument('--shell', choices=['preprod', 'live'], help='which site-shell must have composed the pages')
    ap.add_argument('--pending-ok', action='store_true', help='the country list may list no country yet')
    ap.add_argument('--data', default=str(Path(__file__).resolve().parent.parent / 'data'),
                    help='the data directory whose bill manifests name the PDF to ask for (default: this checkout\'s data/)')
    ap.add_argument('--wait', type=int, default=120, help='seconds to wait for the atlas root (default 120)')
    args = ap.parse_args(argv)
    u = urlparse(args.base)
    if u.scheme not in ('http', 'https') or not u.netloc or u.path not in ('', '/') or u.query or u.fragment:
        ap.error('the base URL is an origin: https://<host>, with no path')
    gate = access_headers(environ)
    out(f'smoke: {args.base.rstrip("/")} ({"with" if gate else "without"} the Access service token)')
    failures = Smoke(Client(args.base, gate), out).run(
        site=args.site or args.base, shell=args.shell, pending_ok=args.pending_ok, data_dir=args.data, wait=args.wait)
    out(f'smoke: {failures} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
