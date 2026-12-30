#!/usr/bin/env python3
"""Print what a deploy read from D1, in D1's own numbers, and in words whether it copied or imported.

    python3 backend/d1/rows_read.py --before d1-info-before.json --after d1-info-after.json \\
        --query 'provenance gate=d1-gate.json'

Two kinds of figure, both from D1:

  * each --query LABEL=FILE is the JSON `wrangler d1 execute --remote --json`
    printed for one query: `meta.rows_read` is the response metadata D1 returned
    with that query's result;
  * --before and --after are `wrangler d1 info <database> --json`, taken before the
    deploy's export and at its end: `rows_read_24h` is D1's analytics for the
    database over the last 24 hours, the only figure that covers
    `wrangler d1 export`, whose response carries no metadata.

The free plan allows 5,000,000 rows read a day, counted from 00:00 UTC, so the
24-hour figure is never less than the day's. The analytics trail the queries by a
minute or two and the 24-hour window slides, so the difference between the two
readings is what the deploy read only roughly; the per-query figures are exact.

A query file without `meta.rows_read` fails the run: the figure is printed as D1
gave it or not at all. Analytics that D1 did not return are reported as missing,
with a warning, and do not fail a deploy.

Whether the deploy copied the live database into the pre-prod database, and whether
it imported documents, are said as yes or no. They come from the deploy job's own
steps, as two variables: COPY, the decision step's `copy` (yes, migrate or no; empty
in a release, which never copies), and IMPORTED, the import step's `imported`.

This repository is public, and the rule for its workflow logs is that they print no
figure measured from a database or its usage. Rows written are not printed, for a
query or from the analytics, because of it. The rows read printed here are not yet
held to it: a separate change removes them. What the account has written is what
backend/d1/rows_guard.py checks against the plan's included amount, without a figure,
and is read on Cloudflare's dashboard.

The same lines go to the job summary when GITHUB_STEP_SUMMARY is set.
"""
import argparse
import json
import os
import sys
from pathlib import Path

FREE_ROWS_READ_A_DAY = 5_000_000


def query_meta(path):
    """The rows read, from one `wrangler d1 execute --json` result file: the sum over its
    statements. Raises ValueError when D1's metadata is not there."""
    doc = json.loads(Path(path).read_text(encoding='utf-8'))
    results = doc if isinstance(doc, list) else [doc]
    if not results:
        raise ValueError('no result')
    read = 0
    for r in results:
        meta = r.get('meta') if isinstance(r, dict) else None
        if not isinstance(meta, dict) or not isinstance(meta.get('rows_read'), int):
            raise ValueError('no meta.rows_read')
        read += meta['rows_read']
    return read


def analytics(path):
    """`wrangler d1 info --json`'s 24-hour figures, or None when it printed none."""
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get('rows_read_24h'), int):
        return None
    return {k: doc.get(k) for k in ('rows_read_24h', 'read_queries_24h')}


def report(queries, before=None, after=None, copied=False, imported=False):
    """(lines to print, warnings, errors)."""
    lines, warnings, errors = ['D1 rows read, as D1 reports them:'], [], []
    lines.append(f'  this deploy copied the live database into the pre-prod database: {"yes" if copied else "no"}')
    lines.append(f'  this deploy imported documents: {"yes" if imported else "no"}')
    for label, path in queries:
        try:
            read = query_meta(path)
        except (OSError, ValueError) as e:
            errors.append(f'query "{label}" ({path}): {e}: D1 returned no rows-read metadata for it')
            continue
        lines.append(f'  query "{label}": {read:,} rows read (response metadata)')
    a, b = (analytics(p) if p else None for p in (before, after))
    for when, path, figures in (('before the export', before, a), ('at the end of this deploy', after, b)):
        if not path:
            continue
        if figures is None:
            warnings.append(f'D1 analytics {when} are missing ({path} has no rows_read_24h)')
            continue
        lines.append(f'  D1 analytics, last 24 hours, {when}: {figures["rows_read_24h"]:,} rows read, '
                     f'{figures["read_queries_24h"]:,} read queries')
    if a and b:
        lines.append(f'  difference between the two readings: {b["rows_read_24h"] - a["rows_read_24h"]:,} rows read '
                     '(rough: the analytics trail by a minute or two and the window slides)')
    latest = b or a
    if latest:
        share = 100 * latest['rows_read_24h'] / FREE_ROWS_READ_A_DAY
        lines.append(f'  the free plan allows {FREE_ROWS_READ_A_DAY:,} rows read a day (from 00:00 UTC): '
                     f'the last 24 hours are {share:.1f}% of that')
    return lines, warnings, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--query', action='append', default=[], metavar='LABEL=FILE',
                    help='the JSON `wrangler d1 execute --remote --json` printed for one query')
    ap.add_argument('--before', help='`wrangler d1 info --json` taken before the export')
    ap.add_argument('--after', help='`wrangler d1 info --json` taken at the end of the deploy')
    args = ap.parse_args(argv)
    queries = []
    for q in args.query:
        label, sep, path = q.partition('=')
        if not sep or not label or not path:
            ap.error(f'--query wants LABEL=FILE, got {q!r}')
        queries.append((label, path))
    lines, warnings, errors = report(queries, args.before, args.after,
                                     copied=os.environ.get('COPY') in ('yes', 'migrate'),
                                     imported=os.environ.get('IMPORTED') == 'yes')
    print('\n'.join(lines))
    for w in warnings:
        print(f'::warning::{w}')
    for e in errors:
        print(f'::error::{e}')
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('\n'.join(['### ' + lines[0]] + ['-' + line[1:] for line in lines[1:]]
                              + [f'- warning: {w}' for w in warnings] + [f'- error: {e}' for e in errors]) + '\n')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
