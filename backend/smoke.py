#!/usr/bin/env python3
"""Smoke-check a deployed Election Atlas at a base URL.

    python3 backend/smoke.py https://preprod.akshayprabhakant.com --shell preprod --commit <sha>
    python3 backend/smoke.py https://election-atlas.<subdomain>.workers.dev \\
        --site https://akshayprabhakant.com --shell live

The same requests against either deployment. Each line is one of them:

  0. with --commit, the deploy's own commit is the one answering (see below);
  1. the atlas root answers 200 (waited for, as a new deploy takes a moment);
  2. the four pages and three data files answer 200;
  3. the old address answers 308 to the same path under /elections/india/, query kept;
  4. /elections answers 308 to /elections/, the country list lists India (or, with
     --pending-ok, says "Not available yet" and lists no country), and its search
     index answers;
  5. the country list links the release notes, and that page answers 200 with one
     place for its notes: the notes themselves, or the line that says there are none
     (which ones is the switch store's to say, not this check's);
  6. each other country the list's search index names has a page that answers 200
     (a site that lists none, as a release does today, is asked for none);
  7. those pages and the six above come through site-shell (the x-site-shell header), and through the
     right one: with --shell preprod every page carries the PRE-PROD ribbon
     site-shell-preprod adds, with --shell live none does;
  8. the picker script a page links under /_site/ answers on --site (default: the
     base URL), where that path is site-shell's;
  9. one bill PDF, the smallest the committed bill manifests list, comes back from the
     R2 bucket byte for byte (its sha256 is the manifest's).

Which version answered. A deploy takes a few seconds to reach every machine of
Cloudflare's, and until it has, a request can be answered by the version before it: a
page the deploy adds is a 404 there, and a page it changes is the old page. CI run
52544794878 failed on exactly that: by Cloudflare's log the two versions took turns
answering for 3 seconds in one data centre, and the version before answered the new page
with a 404 0.3 s after the new version had answered the page that links it. The API saying the
new version is deployed does not say it is the one answering. The Worker does: every
answer it gives names the commit it was deployed from, in the x-atlas-commit header
(backend/src/version.js). With --commit <sha>, as deploy.yml runs this:

  - no page is checked before the atlas root has been answered by that commit three
    times in a row, each on a new connection; waited for up to --wait seconds, asking
    every 5, and failed with who answered instead when it never comes;
  - after that, an answer of the Worker's that names another commit, or none, is not the
    deploy's answer: the path is asked again, every 5 seconds for up to --wait seconds
    more over the whole run. It then fails as "answered by …", whatever its status.
    An answer the deploy's own commit gave is judged at once and never asked twice,
    a 404 included: no check passes by being repeated;
  - a 5xx that names no commit is judged at once and fails as a server error: when the
    Worker's script throws, Cloudflare answers for it and names nothing, so it may be the
    deploy's own fault. Only the wait for the commit, above, goes on through one;
  - a path that came late is named in a "late" line, with who answered first (its commit
    and Cloudflare's cf-ray, which names the location that answered).

Each line is printed as its answer comes, so a run's log times every one of them.

The three data files and the search index are served by the assets without running the
Worker, and the picker script by site-shell: those answers name no commit and are judged
as they come. Without --commit nothing is waited for but the root's first 200, and any
version's answer is taken: for a look at a deployment by hand, never for a deploy.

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
# The one element of the release-notes page that holds its notes, as site-shell's
# releaseNotes() marks it: the notes, or the line that says there are none.
NOTES_PLACE = re.compile(r'<(?:main|p class="none") data-release-notes>')
# What site-shell-preprod adds to every page it composes (site-themes, shell/preprod.ts).
RIBBON = re.compile(r'<style data-site-shell>[^<]*PRE-PROD')
PICKER = re.compile(r'"(/_site/[0-9a-f]{12}/site\.js)"')
# Where each answer of the Worker names the commit it was deployed from (backend/src/version.js).
COMMIT_HEADER = 'x-atlas-commit'
# With --commit: answers in a row from that commit before a page is checked, and the
# seconds between two askings while another version answers.
IN_A_ROW = 3
ASK_EVERY = 5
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

    @property
    def commit(self):
        """The commit the Worker says it was deployed from; '' when the answer names none."""
        return (self.headers.get(COMMIT_HEADER) or '').strip()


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


def unnamed_server_error(res):
    """A 5xx that names no commit: what Cloudflare answers when the script of any version, this deploy's too, throws."""
    return res.status >= 500 and not res.commit


def short(commit):
    return commit[:12] if re.fullmatch(r'[0-9a-f]{40}', commit) else commit


class Smoke:
    """The checks. `commit` is the commit this deploy made the version of; None takes any version's answer."""

    def __init__(self, client, out=print, commit=None, sleep=time.sleep, clock=time.monotonic):
        self.client, self.out, self.failures = client, out, 0
        self.commit, self.sleep, self.clock = commit, sleep, clock
        self.until = 0  # with a commit: the clock time after which another version's answer is not asked for again

    def check(self, ok, line, why=''):
        self.out(f'{"ok  " if ok else "FAIL"} {line}{"" if ok or not why else " — " + why}')
        if not ok:
            self.failures += 1
        return ok

    def who(self, res):
        """Which version gave an answer, in words."""
        if res.status == 0:
            return 'no answer at all'
        ray = res.headers.get('cf-ray')
        named = f'commit {short(res.commit)}' if res.commit else 'a version that names no commit'
        return ('a server error that names no commit' if unnamed_server_error(res) else named) + (f' (cf-ray {ray})' if ray else '')

    def other(self, res):
        """Why an answer is not one this deploy's commit gave, or None when it is (or no commit was given)."""
        if not self.commit or res.commit == self.commit:
            return None
        if unnamed_server_error(res):
            return self.who(res)
        return f'answered by {self.who(res)}, not by this deploy\'s commit {short(self.commit)}'

    def wait_for_commit(self, seconds):
        """Asks the atlas root until this deploy's commit has answered IN_A_ROW times in a row, each on a
        connection of its own. True when it has. False, with the failure printed, when the answer is a
        refusal or `seconds` have passed without that."""
        started = self.clock()
        row, others, last = 0, 0, None
        while True:
            res = self.client.get(ATLAS)
            why = refusal(res)
            if why and res.status != 0:
                return self.check(False, f'{res.status} {ATLAS}', why)
            if res.status != 0 and res.commit == self.commit:
                row += 1
                if row == IN_A_ROW:
                    waited = self.clock() - started
                    return self.check(True, f'commit {short(self.commit)} answers {ATLAS}: {IN_A_ROW} answers in a row'
                                      + (f', after {others} that did not name it over {waited:.0f} s, the last of them {self.who(last)}'
                                         if others else ''))
                continue
            row, others, last = 0, others + 1, res
            waited = self.clock() - started
            if waited >= seconds:
                cause = ('the Worker\'s script failed, or Cloudflare before it' if unnamed_server_error(res) else
                         'the deploy has not reached the machine that answered, or the Worker names another commit than the one deployed')
                return self.check(False, f'{res.status} {ATLAS}', why or (
                    f'{self.other(res)}, {waited:.0f} s after this check began: {cause}. No page was checked'))
            self.sleep(ASK_EVERY)

    def ask(self, path):
        """An answer of the Worker's own to `path`. With a commit, one that another version gave is asked
        for again every ASK_EVERY seconds until this deploy's commit answers or the time is up; a server
        error that names no commit is never asked again. The last answer is returned either way, and
        other() says which it is."""
        res = self.client.get(path)
        first, started, asked = res, self.clock(), 1
        while self.other(res) and not unnamed_server_error(res) and not refusal(res) and self.clock() < self.until:
            self.sleep(ASK_EVERY)
            res, asked = self.client.get(path), asked + 1
        if asked > 1 and not self.other(res):
            self.out(f'late {path} — first answered {first.status} by {self.who(first)}; this deploy\'s commit answered '
                     f'at asking {asked}, {self.clock() - started:.0f} s later')
        return res

    def expect_status(self, path, want=200, worker=True):
        """`worker`: the path is answered by the Worker's script, so the answer names its commit."""
        res = self.ask(path) if worker else self.client.get(path)
        other = self.other(res) if worker else None
        self.check(res.status == want and not other, f'{res.status} {path}', refusal(res) or other or f'expected {want}')
        return res

    def expect_redirect(self, path, to):
        res = self.ask(path)
        other = self.other(res)
        self.check(res.status == 308 and res.location == to and not other, f'{res.status} {path} -> {res.location or "(no location)"}',
                   refusal(res) or other or f'expected 308 to {to}')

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
        if self.commit:
            if not self.wait_for_commit(wait):
                return self.failures
            self.until = self.clock() + wait
            root = self.ask(ATLAS)
        else:
            root = self.wait_for_root(wait)
        if not self.check(root.status == 200 and not self.other(root), f'{root.status} {ATLAS}',
                          refusal(root) or self.other(root) or 'the atlas root does not answer 200'):
            return self.failures

        pages = {ATLAS: root}
        for rel in FILES[1:]:
            res = self.expect_status(ATLAS + rel, worker=rel in PAGES)
            if rel in PAGES:
                pages[ATLAS + rel] = res
        self.expect_redirect(f'{OLD}state/?s=IN-UP&y=2024', f'{base}{ATLAS}state/?s=IN-UP&y=2024')
        self.expect_redirect('/elections?page=1', f'{base}{LIST}?page=1')

        listing = self.expect_status(LIST)
        pages[LIST] = listing
        if listing.status == 200 and not self.other(listing):
            html = listing.text
            pending = pending_ok and 'Not available yet' in html and '<article' not in html
            self.check(OPEN_INDIA in html or pending, f'{LIST} lists India' if OPEN_INDIA in html else f'{LIST} lists no country yet',
                       'the country list has no "Open India" card')
            self.check(NOTES_LINK in html, f'{LIST} links the release notes', f'the country list has no link to {NOTES}')
        index = self.expect_status(f'{LIST}index.json', worker=False)
        if index.status == 200:
            try:
                slugs = [entry['s'] for entry in json.loads(index.text)]
            except (ValueError, TypeError, KeyError):
                self.check(False, f'{LIST}index.json names the listed countries', 'it is not the search index')
            else:
                for path in (f'{LIST}{slug}/' for slug in slugs):
                    if path != ATLAS:
                        pages[path] = self.expect_status(path)

        notes = self.expect_status(NOTES)
        pages[NOTES] = notes
        if notes.status == 200 and not self.other(notes):
            places = len(NOTES_PLACE.findall(notes.text))
            self.check(places == 1, f'{NOTES} has one place for its notes', f'the page has {places}')

        for path, res in pages.items():
            if res.status != 200 or self.other(res):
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
        # A page this deploy's commit did not answer has failed above as that; what it links says nothing of this deploy.
        if not (last is not None and self.other(last)) and self.check(
                picker is not None, f'{ATLAS + PAGES[-1]} links the picker script under /_site/', 'no /_site/<build>/site.js in the page'):
            res = self.client.get(site.rstrip('/') + picker.group(1))
            self.check(res.status == 200, f'{res.status} {site.rstrip("/")}{picker.group(1)}', refusal(res) or 'expected 200')

        pdf = smallest_pdf(data_dir)
        if self.check(pdf is not None, f'a bill PDF to ask for, from the manifests under {data_dir}', 'no bill manifest lists a fetched PDF'):
            rel, sha256, size = pdf
            res = self.ask(ATLAS + rel)
            if self.check(res.status == 200 and not self.other(res), f'{res.status} {ATLAS}{rel}',
                          refusal(res) or self.other(res) or ('not in the R2 bucket: run "Upload bill PDFs to R2" for this environment'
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
    ap.add_argument('--wait', type=int, default=120,
                    help='seconds to wait for the atlas root, and with --commit for that commit to answer it; then as long '
                         'again, over the whole run, for a path another version answered (default 120)')
    ap.add_argument('--commit', help='the commit this deployment was made from (`wrangler deploy --tag`): no page is checked '
                                     'before the Worker names it in x-atlas-commit, and no answer naming another is taken')
    args = ap.parse_args(argv)
    if args.commit is not None and not re.fullmatch(r'[\x21-\x7e]+', args.commit):
        ap.error('--commit is the commit\'s sha, as the deploy tagged the version with it')
    u = urlparse(args.base)
    if u.scheme not in ('http', 'https') or not u.netloc or u.path not in ('', '/') or u.query or u.fragment:
        ap.error('the base URL is an origin: https://<host>, with no path')
    gate = access_headers(environ)
    out(f'smoke: {args.base.rstrip("/")} ({"with" if gate else "without"} the Access service token)'
        + (f', for commit {args.commit}' if args.commit else ', for whichever version answers'))
    failures = Smoke(Client(args.base, gate), out, commit=args.commit).run(
        site=args.site or args.base, shell=args.shell, pending_ok=args.pending_ok, data_dir=args.data, wait=args.wait)
    out(f'smoke: {failures} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(out=lambda line: print(line, flush=True)))
