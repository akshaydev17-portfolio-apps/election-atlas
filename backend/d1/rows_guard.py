#!/usr/bin/env python3
"""The guard on D1 rows written: no pre-prod copy once the account is close to what its plan includes.

    python3 backend/d1/rows_guard.py query > query.json           (CLOUDFLARE_ACCOUNT_ID in the environment)
    python3 backend/d1/rows_guard.py check --answer answer.json --planned planned-rows --environment preprod

`query` prints the body of one request to Cloudflare's GraphQL analytics API: the rows written
and read by every D1 database of the account, by day, over the window below. deploy.yml sends
it with the deploy token the job already holds (CLOUDFLARE_API_TOKEN, the same token and the
same data set `wrangler d1 info` reads its 24-hour figures with) and gives the answer to
`check`, with the rows this run plans to write: for a run that copies the live database, what
backend/d1/ingest.py estimates for the whole of the commit's data, once for each copy the run
may make; for any other run, none.

`check` says one line and prints no figure:

    under the monthly threshold: yes   the window's rows written plus the planned ones do not pass it
    under the monthly threshold: no    they do
    under the monthly threshold: not known   the answer could not be read

What follows depends on what the run is about to write:

  * a pre-prod run that plans a copy, and the answer is "no" or "not known": exit 1. The job stops
    before the copy, the pre-prod database and Worker stay as they were, and the workflow's alert
    job opens or updates one issue in the repository;
  * any other run (a pre-prod run that copies nothing, and every release): a warning, exit 0.
    A release is never stopped here.

This repository is public, and so are its logs and issues: the measured total, the planned rows
and their sum are printed nowhere. A person who has to decide reads the total on Cloudflare's
dashboard.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# The one number. Cloudflare's Workers Paid plan includes 50,000,000 D1 rows written a month
# for the account and bills $1.00 for each million after
# (https://developers.cloudflare.com/d1/platform/pricing/, read 2026-12-30). A pre-prod copy is
# refused when the window's total plus what the copy would write passes 40,000,000: four fifths
# of what is included. The 10,000,000 left is for what this guard does not stop or cannot see:
#   * a release's own writes, which are never refused here (an import is tens of thousands of rows);
#   * every other app's D1 writes in the same account, which are in the total but not planned here;
#   * the analytics trailing the writes by some minutes, so the copies of the last few deploys
#     may not be counted yet (a copy is about 120,000 rows today, about 165,000 once the
#     assemblies data is live);
#   * the days a person needs to see the alert and decide.
# At 165,000 rows a copy, 10,000,000 is about sixty copies. Raising this number is the owner's
# decision, in a pull request: past 50,000,000 the account is billed.
MONTHLY_ROWS_WRITTEN_THRESHOLD = 40_000_000

# The window the total is taken over: the trailing 31 days, today included. Cloudflare resets the
# included amount on "your monthly subscription renewal date", not on the first of the month,
# and the deploy token cannot read that date. A billing month is never longer than 31 days, so
# the trailing 31 days hold every write of the current one, whichever day it began: the total
# here is never less than the billed one. It is also as far back as D1's analytics go ("Metrics
# can be queried (and are retained) for the past 31 days").
WINDOW_DAYS = 31

NAMED = 'MONTHLY_ROWS_WRITTEN_THRESHOLD in backend/d1/rows_guard.py'
SAID = 'under the monthly threshold: '

# The account's D1 analytics by day: the data set and the fields of Cloudflare's own example
# (https://developers.cloudflare.com/d1/observability/metrics-analytics/), with no database named,
# so every database of the account is in it.
QUERY = """query D1RowsWritten($accountTag: string!, $start: Date, $end: Date) {
  viewer {
    accounts(filter: { accountTag: $accountTag }) {
      d1AnalyticsAdaptiveGroups(limit: 10000, filter: { date_geq: $start, date_leq: $end }) {
        sum {
          rowsRead
          rowsWritten
        }
        dimensions {
          date
        }
      }
    }
  }
}"""


class Unreadable(ValueError):
    """An answer the total cannot be taken from."""


def request(account, today=None):
    """The body of the GraphQL request for the window that ends today (UTC)."""
    end = today or datetime.now(timezone.utc).date()
    start = end - timedelta(days=WINDOW_DAYS - 1)
    return {'query': QUERY, 'variables': {'accountTag': account, 'start': start.isoformat(), 'end': end.isoformat()}}


def total_written(path):
    """The rows written over the window, from the API's answer. Raises Unreadable.

    An answer with no day in it is not read as "nothing written": every deploy reads D1, so an
    account that deploys has days in its window, and a question that matched nothing must not
    pass for an account that wrote nothing."""
    try:
        answer = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Unreadable(f'no JSON answer ({error.__class__.__name__})') from error
    if not isinstance(answer, dict) or answer.get('errors'):
        raise Unreadable('the API answered with an error')
    try:
        accounts = answer['data']['viewer']['accounts']
        (account,) = accounts
        days = account['d1AnalyticsAdaptiveGroups']
        written = [day['sum']['rowsWritten'] for day in days]
    except (KeyError, TypeError, ValueError) as error:
        raise Unreadable('the answer is not one account\'s D1 analytics') from error
    if not days:
        raise Unreadable('the answer holds no day of D1 analytics for the account')
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in written):
        raise Unreadable('a day\'s rows written is not a count')
    return sum(written)


def planned_rows(path, required):
    """The rows this run plans to write: the number in the file. With no file it is 0 for a
    release, which plans no copy; a pre-prod run always writes the file, so there it is unreadable."""
    if not path or not Path(path).exists():
        if required:
            raise Unreadable('the rows this run plans to write were not worked out')
        return 0
    text = Path(path).read_text(encoding='utf-8').strip()
    if not text.isdigit():
        raise Unreadable('the planned rows are not a count')
    return int(text)


def check(answer, planned, environment):
    """(verdict, refused, lines to print): the verdict is under, over or unreadable.

    Only a pre-prod run that plans to write is refused. One that plans nothing writes nothing
    whatever the total is, so an answer that cannot be read does not stop a merge of code alone;
    a plan that cannot be read is taken as a plan to write."""
    rows = None
    try:
        rows = planned_rows(planned, required=environment == 'preprod')
        verdict = 'under' if total_written(answer) + rows <= MONTHLY_ROWS_WRITTEN_THRESHOLD else 'over'
        why = ''
    except Unreadable as error:
        verdict, why = 'unreadable', str(error)
    refused = environment == 'preprod' and verdict != 'under' and rows != 0
    lines = [SAID + {'under': 'yes', 'over': 'no', 'unreadable': 'not known'}[verdict] + f' ({NAMED})']
    if verdict == 'under':
        return verdict, refused, lines
    what = ('D1 rows written by this account over the trailing window (WINDOW_DAYS), with what this run plans to write, pass the threshold'
            if verdict == 'over' else f'D1\'s rows written could not be read from Cloudflare\'s analytics ({why})')
    if refused:
        lines.append(f'::error title=Copy refused::{what}, so the live database was not copied into the pre-prod database. '
                     'Nothing was written and nothing was deployed: pre-prod stays on the commit it was running. This job is red by design. '
                     'The owner decides what happens next (README, "The guard on rows written"); the figure is on Cloudflare\'s dashboard '
                     'and is not printed here.')
    else:
        lines.append(f'::warning title=D1 rows written::{what}. Nothing is refused: '
                     + ('this run copies nothing into the pre-prod database.' if environment == 'preprod'
                        else 'a release is not stopped by this check.')
                     + ' The next pre-prod deploy that needs a copy of the live database will be refused while this holds '
                     '(README, "The guard on rows written").')
    return verdict, refused, lines


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='command', required=True)
    sub.add_parser('query', help='print the request body')
    p = sub.add_parser('check', help='say whether the window\'s total and the planned rows are under the threshold')
    p.add_argument('--answer', required=True, help='the API\'s answer to the request')
    p.add_argument('--planned', help='a file with the rows this run plans to write; none when it is missing')
    p.add_argument('--environment', required=True, choices=('preprod', 'production'))
    args = ap.parse_args(argv)
    if args.command == 'query':
        account = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '')
        if not account:
            print('CLOUDFLARE_ACCOUNT_ID is not set', file=sys.stderr)
            return 1
        print(json.dumps(request(account)))
        return 0
    verdict, refused, lines = check(args.answer, args.planned, args.environment)
    print('\n'.join(lines))
    path = os.environ.get('GITHUB_OUTPUT')
    if path:
        with open(path, 'a', encoding='utf-8') as out:
            out.write(f'verdict={verdict}\nrefused={"yes" if refused else "no"}\n')
    return 1 if refused else 0


if __name__ == '__main__':
    sys.exit(main())
