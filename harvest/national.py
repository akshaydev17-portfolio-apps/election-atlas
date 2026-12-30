"""The command line every national harvester shares.

A country's harvester (countries/<CC>/harvest/<name>.py) supplies one function,
`build(election, got)`: the election's registry entry and the fetched files in, the
national record out (harvest/national_record.py), or `Held` when a second official table
disagrees. Everything else is here:

    python3 countries/GB/harvest/commons.py --out <dir> --cache <dir>
        fetch the source and each second table (curl, once into the cache), build,
        run both gates, write <dir>/<sha256>.json and print its manifest entry
    ... --write-manifest
        and put that entry in countries/<CC>/inputs/manifest.json, to be committed
    ... --reproduce
        the run a workflow makes before it stores the record in R2: every file
        fetched now must have the sha256 the committed manifest names, the record is
        built with the manifest's fetched_at for those same bytes, and its bytes must
        be the manifest's. An official file that changed since the manifest was
        committed stops the run: harvesting it again is a reviewed change.

The URLs come from the election's entry in countries/<CC>/sources.json (`source_url`
and each `second_tables[].url`), never from the harvester.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import national_record as national  # noqa: E402
from harvest.common import DEFAULT_CACHE, SourceShapeError, fetch  # noqa: E402
from harvest.registry import registries  # noqa: E402
from harvest.validate import validate  # noqa: E402


def election_entry(country, election_id):
    """The election's entry in its country's sources.json, with the registry's
    country name and the publisher entry it names beside it."""
    doc = registries()[country]
    for e in doc.get('elections') or []:
        if e['id'] == election_id:
            publisher = next(p for p in doc['publishers'] if p['id'] == e['publisher'])
            return dict(e, country=country, country_name=doc['name'], publisher_entry=publisher)
    raise SystemExit(f'countries/{country}/sources.json names no election {election_id!r}')


def urls_of(election):
    return [election['source_url']] + [t['url'] for t in election['second_tables']]


def source_block(publisher, got):
    return {'publisher': publisher, 'url': got['url'], 'sha256': got['sha256'], 'fetched_at': got['fetched_at']}


def licence_block(publisher_entry):
    """The record's licence, as its publisher's registry entry records it."""
    return {'name': publisher_entry['licence_name'], 'url': publisher_entry['licence_url'],
            'attribution': publisher_entry['attribution'], 'checked': publisher_entry['licence_checked']}


def main(country, election_id, build, argv=None, description=None):
    ap = argparse.ArgumentParser(description=description)
    ap.add_argument('--out', required=True, help='directory to write <sha256>.json into (never inside the repository)')
    ap.add_argument('--cache', default=str(DEFAULT_CACHE), help='where fetched files are kept (default _research/harvest)')
    ap.add_argument('--refresh', action='store_true', help='fetch again even when the cache holds the file')
    ap.add_argument('--manifest', default=str(national.manifest_path(country)))
    ap.add_argument('--write-manifest', action='store_true', help='put the record\'s entry in the manifest')
    ap.add_argument('--reproduce', action='store_true',
                    help='the fetched files and the record must be the ones the manifest names')
    args = ap.parse_args(argv)
    if args.reproduce and args.write_manifest:
        ap.error('--reproduce checks the manifest; --write-manifest replaces it')

    election = election_entry(country, election_id)
    manifest = national.load_manifest(args.manifest)
    named = next((e for e in manifest.get('records') or [] if e['election'] == election_id), None)
    if args.reproduce and named is None:
        print(f'{args.manifest} names no record for {election_id}')
        return 1

    got = {}
    for url in urls_of(election):
        got[url] = fetch(url, args.cache, refresh=args.refresh or args.reproduce)
        print(f'fetched {url}\n  sha256 {got[url]["sha256"]}  {len(got[url]["bytes"])} bytes  at {got[url]["fetched_at"]}')
    if args.reproduce:
        want = {s['url']: s for s in named['sources']}
        changed = [f'{url}: sha256 {g["sha256"]} ({len(g["bytes"])} bytes), the manifest names '
                   f'{want[url]["sha256"]} ({want[url]["size"]} bytes)' if url in want else f'{url}: not in the manifest'
                   for url, g in got.items() if url not in want or g['sha256'] != want[url]['sha256']]
        if changed:
            print('the official files are not the ones the manifest names; harvesting them again is a reviewed change:')
            print('\n'.join('  ' + c for c in changed))
            return 1
        for url, g in got.items():
            g['fetched_at'] = want[url]['fetched_at']       # when these same bytes were first fetched

    try:
        rec = build(election, got)
    except national.Held as held:
        print(f'HELD {election_id}: a second official table disagrees; nothing is written\n{held}')
        return 1
    except SourceShapeError as shape:
        print(f'{election_id}: the source is not the shape this harvester reads; nothing is written\n{shape}')
        return 1
    # with --reproduce the cached file was fetched just now, and its sha256 was compared above
    report = national.problems(rec) + validate(rec, args.cache)
    if report:
        print('refusing to write:\n  ' + '\n  '.join(report))
        return 1
    raw = national.serialize(rec)
    entry = national.manifest_entry(election_id, rec, raw, {url: len(g['bytes']) for url, g in got.items()})
    if args.reproduce and entry != named:
        print('the record built now is not the one the manifest names:')
        print('  built    ' + json.dumps(entry, ensure_ascii=False))
        print('  manifest ' + json.dumps(named, ensure_ascii=False))
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f'{entry["sha256"]}.json').write_bytes(raw)
    print(f'{rec["path"]}: {len(rec["contests"])} contests, cross-checks '
          + ', '.join(f'{c["check"]} {c["outcome"]}' for c in rec['cross_checks']))
    for c in rec['cross_checks']:
        print(f'  {c["check"]}: {c["detail"]}')
    print(f'record sha256 {entry["sha256"]}  {entry["size"]} bytes -> {out / (entry["sha256"] + ".json")}')
    if args.write_manifest:
        records = [e for e in manifest.get('records') or [] if e['election'] != election_id] + [entry]
        manifest = {**manifest, 'schema': 1, 'records': sorted(records, key=lambda e: e['path'])}
        path = Path(args.manifest)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        print(f'manifest entry written to {path}')
    elif args.reproduce:
        print('reproduced: the record is the one the manifest names')
    else:
        print('manifest entry (not written; pass --write-manifest):\n' + json.dumps(entry, ensure_ascii=False, indent=1))
    return 0
