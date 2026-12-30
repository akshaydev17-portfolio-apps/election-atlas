#!/usr/bin/env python3
"""Keep the national records in R2, and fetch them for the import.

    python3 backend/national_store.py --records <dir> --bucket <name> --remote \
        [--skip-present present.txt] [--only GB/commons-2024]

A national record (harvest/national_record.py) is never committed. It lives in the
environment's R2 bucket (--bucket, the name backend/worker_config.py prints) under `national-records/<sha256>.json`, a key the Worker
serves nothing from, and the committed manifests (countries/<CC>/inputs/manifest.json)
name it by that sha256. For each record a manifest names, in order:

  1. it is read from R2. If the object is there, its bytes must be the manifest's
     (sha256 and size); anything else stops the run, and nothing is overwritten;
  2. if it is not there, the country's harvester (the `harvester` of the election's
     entry in countries/<CC>/sources.json) is run with --reproduce: it fetches the
     official files now, requires each to have the sha256 the manifest names, and
     builds the record, whose bytes must be the manifest's. An official file that
     changed since the manifest was committed stops the run before anything is
     written: harvesting it again is a reviewed change to the manifest;
  3. the record is put to R2 and read back, and the bytes read back must be the
     manifest's.

Either way the record ends at <dir>/<key>, the layout backend/d1/ingest_national.py
reads. With --skip-present, a record whose document the database already holds is left
alone: nothing is read, fetched or put for it. Exits 1 on any failure.

--remote is the real bucket (GitHub Actions, with the repository's
CLOUDFLARE_API_TOKEN). --local is wrangler's local stand-in for R2 (with
--persist-to <dir>), which is how this is tested without an account.
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from harvest import national_record as national  # noqa: E402
from harvest.registry import registries  # noqa: E402

WRANGLER = ['npx', '--yes', 'wrangler@4.151.1']


class Bucket:
    """R2 through wrangler: the real bucket (--remote) or the local stand-in."""

    def __init__(self, name, where, wrangler=None):
        self.name = name
        self.where = list(where)
        self.wrangler = list(wrangler or WRANGLER)

    def get(self, key):
        """The object's bytes, or None when the bucket does not answer with it."""
        r = subprocess.run(self.wrangler + ['r2', 'object', 'get', f'{self.name}/{key}', '--pipe'] + self.where,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return r.stdout if r.returncode == 0 else None

    def put(self, key, path):
        r = subprocess.run(self.wrangler + ['r2', 'object', 'put', f'{self.name}/{key}', '--file', str(path),
                                            '--content-type', 'application/json'] + self.where,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if r.returncode != 0:
            raise RuntimeError(f'put {key} failed: {r.stderr.decode(errors="replace")[-400:]}')


def harvester_of(country, election_id):
    for e in registries()[country].get('elections') or []:
        if e['id'] == election_id:
            return REPO / e['harvester']
    raise RuntimeError(f'countries/{country}/sources.json names no election {election_id!r}')


def reproduce(country, entry, manifest):
    """Run the country's harvester with --reproduce; the record's bytes, checked by it
    against the manifest. Raises when the official files or the record differ."""
    with tempfile.TemporaryDirectory() as tmp:
        cmd = [sys.executable, str(harvester_of(country, entry['election'])), '--reproduce',
               '--out', str(Path(tmp) / 'out'), '--cache', str(Path(tmp) / 'cache'), '--manifest', str(manifest)]
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print(r.stdout.decode(errors='replace').rstrip())
        if r.returncode != 0:
            raise RuntimeError(f'{entry["path"]}: the harvester did not reproduce the record the manifest names')
        return (Path(tmp) / 'out' / f'{entry["sha256"]}.json').read_bytes()


def ensure(bucket, country, entry, manifest, records, rebuild=reproduce):
    """Bring one record to <records>/<key>, storing it in the bucket first when the
    bucket lacks it. Returns 'already stored' or 'stored'."""
    problems = national.entry_problems(entry)
    if problems:
        raise RuntimeError('; '.join(problems))
    dest = Path(records) / entry['key']
    dest.parent.mkdir(parents=True, exist_ok=True)
    held = bucket.get(entry['key'])
    if held is not None:
        bad = national.bytes_problems(held, entry)
        if bad:
            raise RuntimeError(f'the bucket holds other bytes under {entry["key"]}; nothing is overwritten: ' + '; '.join(bad))
        dest.write_bytes(held)
        return 'already stored'
    raw = rebuild(country, entry, manifest)
    bad = national.bytes_problems(raw, entry)
    if bad:
        raise RuntimeError('; '.join(bad))
    dest.write_bytes(raw)
    bucket.put(entry['key'], dest)
    back = bucket.get(entry['key'])
    if back is None or national.bytes_problems(back, entry):
        dest.unlink()
        raise RuntimeError(f'{entry["key"]}: what the bucket gives back is not the record that was put')
    return 'stored'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--records', required=True, help='directory to leave the records in, laid out like the bucket')
    ap.add_argument('--bucket', required=True, help='the R2 bucket that keeps the records')
    ap.add_argument('--skip-present', help='a file of document paths the database already holds (one per line)')
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--remote', action='store_true', help='the real bucket')
    where.add_argument('--local', action='store_true', help='wrangler\'s local stand-in for R2')
    ap.add_argument('--persist-to', help='with --local: the directory the stand-in keeps its state in')
    ap.add_argument('--only', help='<CC>/<election id>: that one record')
    args = ap.parse_args(argv)
    flags = ['--remote'] if args.remote else ['--local'] + (['--persist-to', args.persist_to] if args.persist_to else [])
    bucket = Bucket(args.bucket, flags)
    named = [(cc, e) for cc, e in national.manifests() if not args.only or f'{cc}/{e["election"]}' == args.only]
    if not named:
        print('national_store: the manifests name no such record')
        return 1
    if args.skip_present:
        present = {l.strip() for l in Path(args.skip_present).read_text(encoding='utf-8').splitlines() if l.strip()}
        named = [(cc, e) for cc, e in named if e.get('path') not in present]
    failed = 0
    for cc, entry in named:
        try:
            state = ensure(bucket, cc, entry, national.manifest_path(cc), args.records)
            print(f'{state}: {entry["path"]} at {args.bucket}/{entry["key"]} ({entry["size"]} bytes, sha256 {entry["sha256"]})')
        except RuntimeError as e:
            failed += 1
            print(f'FAILED {entry.get("path")}: {e}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
