#!/usr/bin/env python3
"""Publish what a Harvester built to one environment's bucket, only where it changed.

    python3 harvest/publish.py --documents <directory> --bucket <bucket> [--report <file>]
    python3 harvest/publish.py --rollback-to 20261230T211700Z --bucket <bucket> [--report <file>]

--documents is a Harvester's output directory: the documents and index.json
(harvest/mpdocs.py). --bucket is the R2 bucket the Worker of the environment
binds as DOCS; a workflow takes it from the Worker config
(`python3 backend/worker_config.py <environment>` prints it as R2_BUCKET). This
script names no bucket and no environment itself, and writes to the one bucket
it is given.

What it does, in this order:

  1. Checks the directory against its index: every document's bytes, name and
     content hash must be the ones the index names, and the document must say
     it is published data from an allow-listed publisher (harvest/validate.py).
     Nothing here is fetched from the internet; this is all it reads.
  2. Reads the bucket's current manifest. No manifest is a first publish. An
     answer that is neither the manifest nor "no such object" stops the run:
     a bucket that could not be read is never taken for an empty one.
  3. For each document: the same content hash as the manifest's entry means
     nothing new, and it is left alone, as is every entry for a document this
     run did not build.
  4. A document under one of its floors (a roster with fewer sitting members
     than its floor) is held: the manifest keeps the version it has. The same
     value under the same floor on three different days is taken to be the
     world and not a fault, and is published on the third. Anything held is
     written into the manifest's `held`, and the run exits 1 after publishing
     the rest.
  5. If nothing is to be published and `held` is what it was, it writes
     nothing at all: no object, no manifest.
  6. Otherwise it writes each changed document under its own name, reads it
     back and compares the bytes; then the manifest under its time, for a
     rollback; then the manifest itself, last, and reads that back. A reader
     sees the old set, whole, until that last write. An object is never
     written over: a name already in the bucket must hold the same bytes.

--rollback-to puts back the set a kept manifest names: every object it names
must still be in the bucket with the bytes it names, and then that set is
written as the current manifest. Nothing is fetched and no document is written.
The next scheduled run publishes what the source says then, so a rollback
holds only while the workflow is disabled or the fault is fixed.

Nothing is ever deleted: superseded documents and kept manifests stay in the
bucket.

It reaches the bucket through wrangler (the version backend/r2_upload.py pins),
with CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID from the environment. It
prints document kinds, hashes and seat ids, never a member's name.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'backend'))
from harvest import mpdocs  # noqa: E402
from harvest.validate import validate  # noqa: E402
from r2_upload import WRANGLER  # noqa: E402

DAYS_TO_ACCEPT = 3
NO_SUCH_OBJECT = 'The specified key does not exist'      # wrangler's words for a key the bucket does not hold


class Stopped(Exception):
    """The run cannot go on. Whatever it had written by then is not named by the manifest."""


class Bucket:
    """One R2 bucket, through wrangler."""

    def __init__(self, name, wrangler=WRANGLER, run=subprocess.run):
        self.name, self._wrangler, self._run = name, list(wrangler), run

    def get(self, key):
        """The object's bytes; None when the bucket holds no such object. Any other failure raises Stopped."""
        done = self._run(self._wrangler + ['r2', 'object', 'get', f'{self.name}/{key}', '--remote', '--pipe'],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if done.returncode == 0:
            return done.stdout
        said = done.stderr.decode('utf-8', 'replace') + done.stdout.decode('utf-8', 'replace')
        if NO_SUCH_OBJECT in said:
            return None
        raise Stopped(f'{key} could not be read from the bucket: {said.strip()[-400:]}')

    def put(self, key, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'object'
            path.write_bytes(data)
            done = self._run(self._wrangler + ['r2', 'object', 'put', f'{self.name}/{key}', '--remote', '--file', str(path),
                                               '--content-type', 'application/json'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if done.returncode != 0:
            raise Stopped(f'{key} could not be written to the bucket: {done.stderr.decode("utf-8", "replace").strip()[-400:]}')


def load(documents):
    """A Harvester's output, checked against its own index: (index, {kind: bytes}). Raises Stopped."""
    documents = Path(documents)
    try:
        index = json.loads((documents / mpdocs.INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Stopped(f'no readable {mpdocs.INDEX} in {documents}') from error
    if not isinstance(index, dict) or index.get('schema') != mpdocs.SCHEMA or not isinstance(index.get('documents'), dict) or not index['documents']:
        raise Stopped(f'{mpdocs.INDEX} is not a {mpdocs.SCHEMA} index of documents')
    stored, problems = {}, []
    for kind, found in index['documents'].items():
        wrong = mpdocs.check_entry(kind, found)
        if not wrong:
            try:
                stored[kind] = (documents / found['key'].rsplit('/', 1)[-1]).read_bytes()
            except OSError:
                wrong = [f'{kind}: the file the index names is not there']
        if not wrong:
            wrong = mpdocs.check_entry(kind, found, stored[kind])
        if not wrong:
            wrong = [f'{kind}: {problem}' for problem in validate(json.loads(stored[kind]), None, [])]
        if not wrong and not isinstance(found.get('floors', []), list):
            wrong = [f'{kind}: floors is not a list']
        problems += wrong
    if problems:
        raise Stopped('the documents are not what their index says: ' + '; '.join(problems))
    return index, stored


def read_manifest(bucket, key=mpdocs.MANIFEST_KEY):
    """The bucket's manifest (None when it has none yet). Raises Stopped on one that cannot be read as a manifest."""
    found = bucket.get(key)
    if found is None:
        return None
    try:
        manifest = json.loads(found.decode('utf-8'))
    except ValueError as error:
        raise Stopped(f'{key} in the bucket is not JSON') from error
    if not isinstance(manifest, dict) or manifest.get('schema') != mpdocs.SCHEMA or not isinstance(manifest.get('documents'), dict):
        raise Stopped(f'{key} in the bucket is not a {mpdocs.SCHEMA} manifest')
    problems = [p for kind, entry in manifest['documents'].items() for p in mpdocs.check_entry(kind, entry)]
    if problems or not isinstance(manifest.get('held', {}), dict):
        raise Stopped(f'{key} in the bucket is not a manifest this job wrote: ' + '; '.join(problems or ['held is not an object']))
    return manifest


def decide(found, before, held, today):
    """What to do with one built document: ('same' | 'publish' | 'hold', what the manifest's `held` says of it or None, a note)."""
    failed = [floor for floor in found.get('floors', []) if not floor.get('passed')]
    if before and before['content'] == found['content']:
        return 'same', None, ''
    if not failed:
        return 'publish', None, ''
    floor = failed[0]
    same = isinstance(held, dict) and held.get('floor') == floor.get('id') and held.get('value') == floor.get('value')
    days = sorted(set((held.get('days') or []) if same else []) | {today})
    what = f'{floor.get("id")} is {floor.get("value")}, under its floor of {floor.get("floor")}'
    if len(days) >= DAYS_TO_ACCEPT:
        return 'publish', None, f'{what}: seen on {len(days)} days ({", ".join(days)}), so it is published'
    return 'hold', {'floor': floor.get('id'), 'value': floor.get('value'), 'days': days}, f'{what}: held, day {len(days)} of {DAYS_TO_ACCEPT}'


def seats_changed(bucket, before, stored):
    """The seat ids whose entry in a document differs from the published one's; None when that cannot be told."""
    try:
        new = json.loads(stored)['data']['seats']
        if before is None:
            return sorted(new)
        old = bucket.get(before['key'])
        old = json.loads(old)['data']['seats'] if old is not None else None
    except (Stopped, ValueError, KeyError, TypeError):
        return None
    if not isinstance(old, dict) or not isinstance(new, dict):
        return None
    return sorted(uid for uid in set(old) | set(new) if old.get(uid) != new.get(uid))


def put_checked(bucket, key, data, fresh=True):
    """Write `data` at `key` and read it back. `fresh`: a key the bucket already holds must hold these bytes, and is not written."""
    if fresh:
        there = bucket.get(key)
        if there is not None:
            if there != data:
                raise Stopped(f'{key} is already in the bucket with other bytes; nothing is written over')
            return False
    bucket.put(key, data)
    if bucket.get(key) != data:
        raise Stopped(f'{key} read back from the bucket is not what was written')
    return True


def write_manifest(bucket, manifest, stamp, say):
    data = mpdocs.encode(manifest)
    kept = mpdocs.kept_manifest_key(stamp)
    if not put_checked(bucket, kept, data):
        raise Stopped(f'{kept} is already in the bucket')
    put_checked(bucket, mpdocs.MANIFEST_KEY, data, fresh=False)
    say(f'manifest written and read back: {mpdocs.MANIFEST_KEY}, kept as {kept}')
    return {'stamp': stamp, 'sha256': mpdocs.sha256(data)}


def publish(documents, bucket, now, say=print):
    """Steps 1 to 6 of the header. Returns the report. Raises Stopped."""
    index, stored = load(documents)
    say(f'the documents are the ones their index names: {", ".join(sorted(stored))}')
    current = read_manifest(bucket)
    say('the bucket has no manifest yet: a first publish' if current is None else f'the bucket\'s manifest was published {current.get("published_at")}')
    before = (current or {}).get('documents', {})
    held_before = (current or {}).get('held', {})
    today = now.strftime('%Y-%m-%d')
    report = {'ok': True, 'changed': False, 'manifest': None, 'published': [], 'same': [], 'held': {}, 'notes': [],
              'documents': {}, 'seats_changed': {}, 'rolled_back_to': None}
    held = {kind: entry for kind, entry in held_before.items() if kind not in index['documents']}
    for kind in sorted(index['documents']):
        found = index['documents'][kind]
        what, holding, note = decide(found, before.get(kind), held_before.get(kind), today)
        report['documents'][kind] = {'before': (before.get(kind) or {}).get('content'), 'after': found['content']}
        if note:
            report['notes'].append(f'{kind}: {note}')
            say(f'{kind}: {note}')
        if what == 'hold':
            held[kind] = holding
            report['held'][kind] = holding
        else:
            report['same' if what == 'same' else 'published'].append(kind)
    if not report['published'] and held == held_before:
        say('nothing new: no object and no manifest written' if not held else 'nothing new and the same documents held: nothing written')
        report['ok'] = not held
        return report
    documents_now = dict(before)
    for kind in report['published']:
        found = index['documents'][kind]
        if 'seats' in (json.loads(stored[kind]).get('data') or {}):
            report['seats_changed'][kind] = seats_changed(bucket, before.get(kind), stored[kind])
        wrote = put_checked(bucket, found['key'], stored[kind])
        say(f'{kind}: {found["key"]} {"written and read back" if wrote else "was already in the bucket with these bytes"}')
        documents_now[kind] = {name: found[name] for name in mpdocs.ENTRY_KEYS}
    manifest = {'schema': mpdocs.SCHEMA, 'published_at': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'harvester': index.get('harvester'),
                'documents': documents_now, 'held': held}
    report['manifest'] = write_manifest(bucket, manifest, now.strftime('%Y%m%dT%H%M%SZ'), say)
    report['changed'] = True
    report['ok'] = not held
    return report


def rollback(stamp, bucket, now, say=print):
    """Write the set a kept manifest names as the current one. Returns the report. Raises Stopped."""
    try:
        key = mpdocs.kept_manifest_key(stamp)
    except ValueError as error:
        raise Stopped(str(error)) from error
    old = read_manifest(bucket, key)
    if old is None:
        raise Stopped(f'the bucket holds no {key}')
    current = read_manifest(bucket)
    for kind, found in sorted(old['documents'].items()):
        there = bucket.get(found['key'])
        problems = [f'{kind}: {found["key"]} is no longer in the bucket'] if there is None else mpdocs.check_entry(kind, found, there)
        if problems:
            raise Stopped('the set cannot be put back: ' + '; '.join(problems))
    say(f'every object {key} names is in the bucket with the bytes it names')
    manifest = {'schema': mpdocs.SCHEMA, 'published_at': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'harvester': old.get('harvester'),
                'documents': old['documents'], 'held': {}, 'rolled_back_to': stamp}
    before = (current or {}).get('documents', {})
    return {'ok': True, 'changed': True, 'manifest': write_manifest(bucket, manifest, now.strftime('%Y%m%dT%H%M%SZ'), say),
            'published': sorted(kind for kind, found in old['documents'].items() if (before.get(kind) or {}).get('content') != found['content']),
            'same': sorted(kind for kind, found in old['documents'].items() if (before.get(kind) or {}).get('content') == found['content']),
            'held': {}, 'notes': [f'rolled back to the manifest of {stamp}'], 'seats_changed': {}, 'rolled_back_to': stamp,
            'documents': {kind: {'before': (before.get(kind) or {}).get('content'), 'after': (old['documents'].get(kind) or {}).get('content')}
                          for kind in sorted(set(before) | set(old['documents']))}}


def main(argv=None, bucket=None, now=None, say=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument('--documents', help='a Harvester\'s output directory: the documents and index.json')
    what.add_argument('--rollback-to', help='the time of a kept manifest, as in its name: 20261230T211700Z')
    ap.add_argument('--bucket', required=True, help='the R2 bucket to publish to: the one the Worker binds as DOCS in this environment')
    ap.add_argument('--report', help='write what happened here as JSON')
    args = ap.parse_args(argv)
    say = say or (lambda line='': print(line, flush=True))
    now = now or dt.datetime.now(dt.timezone.utc)
    bucket = bucket or Bucket(args.bucket)
    say(f'bucket: {args.bucket}')
    try:
        report = rollback(args.rollback_to, bucket, now, say) if args.rollback_to else publish(args.documents, bucket, now, say)
    except Stopped as stopped:
        say(f'STOPPED: {stopped}')
        report = {'ok': False, 'changed': False, 'failure': str(stopped)}
    if report['ok'] is False and report.get('held'):
        say(f'HELD: {", ".join(sorted(report["held"]))}. The manifest keeps the version it had.')
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            out.write(f'changed={"true" if report["changed"] else "false"}\n')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
