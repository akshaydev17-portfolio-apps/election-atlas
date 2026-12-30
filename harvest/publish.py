#!/usr/bin/env python3
"""Publish what a Harvester built to its instance's bucket, only where it changed.

    python3 harvest/publish.py --instance preprod --bucket <bucket> --check [--published <file>] [--report <file>]
    python3 harvest/publish.py --instance preprod --bucket <bucket> --documents <directory> [--report <file>]
    python3 harvest/publish.py --instance preprod --bucket <bucket> --rollback-to 20261230T211700Z [--only roster] [--report <file>]

--instance is the instance of the job (harvest/instances.py; there is one,
`preprod`) and --bucket the bucket the workflow read from the Worker config
(`python3 backend/worker_config.py preprod` prints it as R2_BUCKET). Before
anything else, whichever of the three it is asked to do, it refuses to run
unless that bucket is the instance's own: the one harvest/instances.py writes
down for it, which the Worker config must bind in that environment and must not
bind in the live one.

The key. It reaches the bucket through R2's S3 API (harvest/r2s3.py) with an R2
token limited to that one bucket, read from three environment variables, which
the workflow fills from secrets of the instance's GitHub environment:

    MP_HARVEST_R2_ACCESS_KEY_ID        the token's Access Key ID
    MP_HARVEST_R2_SECRET_ACCESS_KEY    the token's Secret Access Key
    CLOUDFLARE_ACCOUNT_ID              the account the bucket is in (an id, not a key)

One that is missing stops the run, by name, before any request. No other
credential is read: not CLOUDFLARE_API_TOKEN, and nothing of wrangler's.

--check does only that much and one read: the guard, the three variables, and
whether the key can read the bucket's manifest (there, or not there yet). The
workflow runs it first, so a run with no usable key ends before sansad.in is
asked anything. It does not show that the key can write. With --published it
also writes the manifest it read into that file (`null` when the bucket has
none): the Harvester's job holds no key, and reads from it what is published
already, to ask sansad.in only for what can have changed.

--documents is a Harvester's output directory: the documents and index.json
(harvest/mpdocs.py). What it does with it, in this order:

  1. Checks the directory against its index: every document's bytes, name and
     content hash must be the ones the index names, and the document must say
     it is published data from an allow-listed publisher (harvest/validate.py).
     Nothing here is fetched from the internet; this is all it reads.
  2. Reads the bucket's current manifest. No manifest is a first publish. An
     answer that is neither the manifest nor "no such object" stops the run:
     a bucket that could not be read is never taken for an empty one.
  3. For each document: the same content hash as the manifest's entry means
     nothing new, and it is left alone, as is every entry for a document this
     run did not build. When the index names a document the Harvester could not
     build (`unbuilt`: the sessions), the rest is published as ever, the
     manifest keeps the entry it has for that one, or has none, and the run
     exits 1 at the end.
  4. A document under one of its floors (a roster with fewer sitting members
     than its floor) is held: the manifest keeps the version it has. The same
     document, fact for fact (the same content hash), built on three different
     days is taken to be the world and not a fault, and is published on the
     third; a document that differs in any seat starts the count again.
     Anything held is written into the manifest's `held`, and the run exits 1
     after publishing the rest. A document is also held when it has fewer of
     something than the version published before it (harvest/mpdocs.py,
     measures: a member's questions in a session, the rows of a sitting date):
     that version is read from the bucket and compared. A seat's held entry is
     dropped when a roster of this run that is not itself held shows the seat
     has no sitting member: its document is not built again. When more than 11
     seats (2% of 543) have a document that is held or could not be built in
     one run, no seat's document is published from that run, and no new question
     total, which would say they had been read: that many at once is a block or
     a changed answer, not the world.
  5. If nothing is to be published and `held` is what it was, it writes
     nothing at all: no object, no manifest.
  6. Otherwise it writes each changed document under its own name, reads it
     back and compares the bytes; then the manifest under its time, for a
     rollback; then the manifest itself, last, and reads that back. A reader
     sees the old set, whole, until that last write. An object is never
     written over: a name already in the bucket must hold the same bytes, and
     the bucket itself is asked to refuse a write to a name it holds
     (If-None-Match).

If the last write, of the manifest itself, gets no answer, or cannot be read
back, the run cannot tell which set is published. It says exactly that, fails,
and reports the manifest as written and unconfirmed, so the record job still
records it. Any failure before that write leaves the manifest as it was.

A record kept seat by seat (the fund) is a set (harvest/sets.py): one object
for each seat, and an index that names them, which is the document the manifest
names. The Harvester hands on the seats' objects; the index is put together
here, against the published one. A seat whose record is the published one, fact
for fact, keeps its entry, and so does a seat whose record the run could not
build. A seat whose record shrank in a way a fund record does not shrink is
held, as a roster is, and released when the same count has been seen on three
different days. When more seats failed or are held than the set's limit,
nothing of the run is published. Any seat failed or held makes the run exit 1
after publishing the rest. An index older than 15 days behind runs that pass
is reported as stale, for the alert issue, and does not fail the run.

Two Harvesters publish into one manifest. Each reads it, changes only the kinds
it built and leaves the others as they are; and it reads the manifest once
more just before writing its own, and takes the other kinds from that, so that
what another Harvester published while this one was writing is not lost. Two
publishes whose last writes fall within the same moment can still lose one:
the next run of that Harvester finds its document differs and publishes again.

--rollback-to puts back the set a kept manifest names: every object it puts
back must still be in the bucket with the bytes it names, and then that set is
written as the current manifest. Nothing is fetched and no document is written.
The next scheduled run publishes what the source says then, so a rollback
holds only while the workflow is disabled or the fault is fixed. With --only
<name> it puts back the documents of that name alone (`questions` is every
seat's two question documents) and leaves the others as the current manifest has
them, whichever Harvester wrote them, as read just before the write. A document
of that name the kept manifest does not have is taken out: that manifest is from before it was first published.
Of a set it is the index that is checked; the parts it names are not read
again, since nothing deletes them.

Nothing is ever deleted: superseded documents and kept manifests stay in the
bucket.

What it prints is a public workflow log: whether each document was published,
left as it was, held or released, with its hash, and the fixed thresholds. No
figure measured from a document, no size and no seat is printed: a seat's
documents are spoken of together, by their kind, and a held document's count
and the ids of the seats that changed are in the report, for the check record
and the alert issue. Neither has a member's name, nor anything of the key.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(REPO))
from harvest import instances, mpdocs, r2s3, sets  # noqa: E402
from harvest.validate import validate  # noqa: E402

DAYS_TO_ACCEPT = 3
NOT_FEWER = 'not-fewer'     # the check that a document has no fewer of anything than the version published before it
PROBLEMS_SAID = 10      # of the problems found in a Harvester's output; the rest are counted
# the environment variables the key is read from, and nothing else is: the workflow fills them from the instance's GitHub environment
KEY_ID, SECRET, ACCOUNT = 'MP_HARVEST_R2_ACCESS_KEY_ID', 'MP_HARVEST_R2_SECRET_ACCESS_KEY', 'CLOUDFLARE_ACCOUNT_ID'


SEATS_DOCUMENT = re.compile(rf'(?:{re.escape(mpdocs.PREFIX)})?\b([a-z][a-z0-9-]*)/{mpdocs.SEAT}[a-z0-9.]*')


class Stopped(Exception):
    """The run cannot go on, and the manifest is the one it was: whatever the run had written is named by no manifest.

    `refused`: the bucket answered a request and said no, so that request did not take effect.
    `exists`: the bucket refused a write because it already holds the name.
    `logged`: what the public log says instead of the message; the report and the alert issue have the message. A seat's
    document, by its key or its kind, is never named there.
    """

    def __init__(self, message, refused=False, exists=False, logged=None):
        super().__init__(message)
        public, seats = SEATS_DOCUMENT.subn(r"a seat's \1 document", logged or message)
        self.refused, self.exists, self.logged = refused, exists, public + ('; the alert issue says which' if seats else '')


class Unconfirmed(Exception):
    """The manifest itself was sent and the run cannot tell whether it is the published one. `manifest` is what was sent."""

    def __init__(self, message, manifest):
        super().__init__(message)
        self.manifest = manifest


class Bucket:
    """The instance's bucket (harvest/r2s3.py), with what went wrong put in this job's words."""

    def __init__(self, store):
        self.name, self._store = store.name, store

    def get(self, key):
        """The object's bytes; None when the bucket holds no such object. Any other answer raises Stopped."""
        try:
            return self._store.get(key)
        except r2s3.S3Error as error:
            raise Stopped(f'{key} could not be read from the bucket: {error}', refused=error.refused) from error

    def put(self, key, data, only_if_absent=False):
        try:
            self._store.put(key, data, only_if_absent=only_if_absent)
        except r2s3.S3Error as error:
            raise Stopped(f'{key} could not be written to the bucket: {error}', refused=error.refused, exists=error.status == 412) from error


def credentials(instance, env):
    """(account, key id, secret) for the instance's bucket, from the environment. Raises Stopped naming each variable that is missing."""
    missing = [name for name in (KEY_ID, SECRET, ACCOUNT) if not (env.get(name) or '').strip()]
    if missing:
        where = instances.INSTANCES[instance]['environment']
        raise Stopped(f'{" and ".join(missing)} {"is" if len(missing) == 1 else "are"} not set: the publish key is read from the secrets '
                      f'{KEY_ID} and {SECRET} of the GitHub environment {where}, with {ACCOUNT} from the same environment, and from nowhere else')
    return env[ACCOUNT].strip(), env[KEY_ID].strip(), env[SECRET].strip()


def open_bucket(instance, bucket, env):
    """The instance's bucket, behind the guard and with the instance's key. Raises Stopped."""
    try:
        name = instances.target(instance, bucket)
    except instances.Refused as refused:
        raise Stopped(f'refused: {refused}') from refused
    account, key_id, secret = credentials(instance, env)
    try:
        return Bucket(r2s3.R2Bucket(r2s3.endpoint_of(account), name, key_id, secret))
    except ValueError as error:
        raise Stopped(f'the bucket cannot be reached: {error}') from error


def load(documents):
    """A Harvester's output, checked against its own index: (index, {kind: bytes}). Raises Stopped."""
    documents = Path(documents)
    try:
        index = json.loads((documents / mpdocs.INDEX).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Stopped(f'no readable {mpdocs.INDEX} in {documents}') from error
    if not isinstance(index, dict) or index.get('schema') != mpdocs.SCHEMA or not isinstance(index.get('documents'), dict) \
            or not isinstance(index.get('sets', {}), dict) or not (index['documents'] or index.get('sets')) or not isinstance(index.get('unbuilt'), dict):
        raise Stopped(f'{mpdocs.INDEX} is not a {mpdocs.SCHEMA} index of documents')
    stored, problems = {}, []
    for kind, found in index['documents'].items():
        wrong = mpdocs.check_entry(kind, found)
        if not wrong:
            try:
                stored[kind] = (documents / mpdocs.filename(found['key'])).read_bytes()
            except (OSError, ValueError):
                wrong = [f'{kind}: the file the index names is not there']
        if not wrong:
            wrong = mpdocs.check_entry(kind, found, stored[kind])
        if not wrong:
            wrong = [f'{kind}: {problem}' for problem in validate(json.loads(stored[kind]), None, [])]
        if not wrong and not isinstance(found.get('floors', []), list):
            wrong = [f'{kind}: floors is not a list']
        problems += wrong
    logged = list(problems)
    for kind, found in index.get('sets', {}).items():
        wrong = load_set(documents, kind, found)
        problems += wrong
        if wrong:
            logged.append(f'{kind}: the set or some of its parts; the alert issue says which and how')
    if problems:
        more = f'; and {len(problems) - PROBLEMS_SAID} more' if len(problems) > PROBLEMS_SAID else ''
        said = 'the documents are not what their index says: '
        raise Stopped(said + '; '.join(problems[:PROBLEMS_SAID]) + more, logged=said + '; '.join(logged))
    return index, stored


def part_path(documents, key):
    """Where a part named by `key` is in a Harvester's output directory. The key has passed sets.check_seat."""
    return Path(documents) / key[len(mpdocs.PREFIX):]


def load_set(documents, kind, found):
    """What is wrong with a set of a Harvester's output (harvest/sets.py): its sources, and every part against its entry."""
    problems = sets.check_set(kind, found)
    if problems:
        return problems
    problems = [f'{kind}: {problem}' for problem in validate({'provenance': 'published', 'source': found['source'], 'sources': found['sources']}, None, [])]
    for uid, entry in found['parts'].items():
        wrong = sets.check_seat(kind, uid, entry, sets.PART_KEYS)
        if not wrong:
            try:
                data = part_path(documents, entry['key']).read_bytes()
            except OSError:
                wrong = [f'{kind}/{uid}: the file the index names is not there']
        if not wrong:
            wrong = sets.check_part(kind, uid, entry, data)
        if not wrong:
            wrong = [f'{kind}/{uid}: {problem}' for problem in validate(json.loads(data), None, [])]
        problems += wrong
    return problems


def published_index(bucket, entry, kind):
    """The seats of the index the manifest names for a set, {seat id: entry}; {} when it names none. Raises Stopped."""
    if entry is None:
        return {}
    data = bucket.get(entry['key'])
    problems = [f'{entry["key"]}, which the manifest names, is not in the bucket'] if data is None else mpdocs.check_entry(kind, entry, data)
    if problems:
        raise Stopped('the published index cannot be read: ' + '; '.join(problems))
    try:
        return sets.published_seats(json.loads(data), kind)
    except ValueError as error:
        said = f'{entry["key"]} in the bucket is not an index this job wrote'
        raise Stopped(f'{said}: {error}', logged=f'{said}; the alert issue says how') from error


def age_in_days(fetched_at, now):
    """Whole days since an ISO time of a manifest's entry; None when it cannot be read."""
    try:
        then = dt.datetime.strptime(str(fetched_at), '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    return (now - then).days


def plan_set(kind, found, bucket, entry, held_before, today, say):
    """What to do with a set (harvest/sets.py): (the plan, the published index's seats, what the report says of it)."""
    seats_before = published_index(bucket, entry, kind)
    made = sets.plan(found, seats_before, (held_before or {}).get('seats'), today)
    total = lambda seats: sum(seat['works'] for seat in seats.values())     # noqa: E731
    after = dict(seats_before, **{uid: found['parts'][uid] for uid in made['publish']})
    said = {'published': made['publish'], 'released': made['released'], 'held': {uid: made['held'][uid] for uid in made['held'] if uid in found['parts']},
            'failed': found['failed'], 'kept': made['kept'], 'absent': made['absent'], 'failing': made['failing'], 'refused': made['refused'],
            'limit': sets.LIMIT, 'seats': {'before': len(seats_before), 'after': len(after), 'same': len(made['same'])},
            'works': {'before': total(seats_before), 'after': total(after)}}
    if made['refused']:
        say(f'{kind}: more seats failed or are held than the limit of {sets.LIMIT}: nothing of this run is published')
    elif made['publish']:
        say(f'{kind}: the seats whose record changed and passed their checks are to be published' + (
            '; some were held before and are released, the same count having been seen on '
            f'{sets.DAYS_TO_ACCEPT} different days' if made['released'] else ''))
    else:
        say(f'{kind}: no seat\'s record is to be published: left as it was')
    if said['held'] and not made['refused']:
        say(f'{kind}: some seats failed a check against the published record and are held, until the same count has been seen on '
            f'{sets.DAYS_TO_ACCEPT} different days')
    if found['failed'] and not made['refused']:
        say(f'{kind}: some seats\' documents were not built: each keeps what is published for it')
    return made, seats_before, said


def write_set(kind, found, made, seats_before, documents, bucket, say):
    """Write a set's changed parts, each read back, then its index: (the index's entry for the manifest)."""
    for uid in made['publish']:
        key = found['parts'][uid]['key']
        put_checked(bucket, key, part_path(documents, key).read_bytes())
    say(f'{kind}: every part that changed is in the bucket, written and read back or there already with the same bytes')
    doc = sets.index_document(kind, found, seats_before, made['publish'])
    problems = validate(doc, None, [])
    if problems:
        raise Stopped(f'the {kind} index is refused by the provenance gate: ' + '; '.join(problems))
    stored, entry = mpdocs.entry(doc)
    wrote = put_checked(bucket, entry['key'], stored)
    say(f'{kind}: {entry["key"]} {"written and read back" if wrote else "was already in the bucket with these bytes"}')
    return {name: entry[name] for name in mpdocs.ENTRY_KEYS}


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
    """What to do with one built document: ('same' | 'publish' | 'hold', what the manifest's `held` says of it or None,
    a note for the report, the same for the public log, without the measured count)."""
    failed = [floor for floor in found.get('floors', []) if not floor.get('passed')]
    if before and before['content'] == found['content']:
        return 'same', None, '', 'left as it was'
    if not failed:
        return 'publish', None, '', 'passed its checks, to be published'
    floor = failed[0]
    # the same document, not only the same count: 493 members with other seats empty is another document, seen once
    same = isinstance(held, dict) and held.get('floor') == floor.get('id') and held.get('content') == found['content']
    days = sorted(set((held.get('days') or []) if same else []) | {today})
    # a floor measured from the published version is a figure, and is not for the log
    under = f'failed its check {floor.get("id")}' + ('' if floor.get('measured') else f', whose floor is {floor.get("floor")}')
    what = f'{floor.get("id")}{" of " + str(floor["name"]) if floor.get("name") else ""} is {floor.get("value")}, under its floor of {floor.get("floor")}'
    if len(days) >= DAYS_TO_ACCEPT:
        return ('publish', None, f'{what}: the same document was built on {len(days)} days ({", ".join(days)}), so it is published',
                f'{under}: released, as the same document was built on {DAYS_TO_ACCEPT} different days')
    return ('hold', {'floor': floor.get('id'), 'value': floor.get('value'), 'content': found['content'], 'days': days},
            f'{what}: held, day {len(days)} of {DAYS_TO_ACCEPT} for this document',
            f'{under}: held, until the same document has been built on {DAYS_TO_ACCEPT} different days')


def fewer(bucket, before, stored):
    """The failed floor of a document that has fewer of something than the version published before it, or None.

    The published version is read from the bucket. One the bucket no longer holds cannot be compared with."""
    new = mpdocs.measures(json.loads(stored))
    old = bucket.get(before['key']) if new else None
    try:
        old = mpdocs.measures(json.loads(old)) if old is not None else {}
    except ValueError:
        old = {}
    for name in sorted(set(old) & set(new)):
        if new[name] < old[name]:
            return {'id': NOT_FEWER, 'name': name, 'value': new[name], 'floor': old[name], 'passed': False, 'measured': True}
    return None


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
    taken = False
    try:
        bucket.put(key, data, only_if_absent=fresh)
    except Stopped as stopped:
        if not (fresh and stopped.exists):
            raise
        # the bucket holds the name after all: a write of this run whose answer was lost, or someone else's. The read-back says which
        taken = True
    if bucket.get(key) != data:
        raise Stopped(f'{key} is already in the bucket with other bytes; nothing is written over' if taken
                      else f'{key} read back from the bucket is not what was written')
    return True


def write_manifest(bucket, manifest, stamp, say):
    """Keep the manifest under its time, then write it as the current one, last. Raises Stopped, or Unconfirmed once that last write was sent."""
    data = mpdocs.encode(manifest)
    kept = mpdocs.kept_manifest_key(stamp)
    if not put_checked(bucket, kept, data):
        raise Stopped(f'{kept} is already in the bucket')
    sent = {'stamp': stamp, 'sha256': mpdocs.sha256(data)}
    try:
        bucket.put(mpdocs.MANIFEST_KEY, data)
    except Stopped as stopped:
        if stopped.refused:
            raise
        raise Unconfirmed(f'{mpdocs.MANIFEST_KEY} may or may not have been written: {stopped}', sent) from stopped
    try:
        back = bucket.get(mpdocs.MANIFEST_KEY)
    except Stopped as stopped:
        raise Unconfirmed(f'{mpdocs.MANIFEST_KEY} was written and could not be read back, so the new set is probably the published one: {stopped}', sent) from stopped
    if back != data:
        raise Unconfirmed(f'{mpdocs.MANIFEST_KEY} was written and reads back as something else', sent)
    say(f'manifest written and read back: {mpdocs.MANIFEST_KEY}, kept as {kept}')
    return {**sent, 'confirmed': True}


def unconfirmed(report, error):
    """`report` for a run whose manifest was sent and not confirmed: it failed, and it may have published."""
    report.update(ok=False, changed=True, manifest={**error.manifest, 'confirmed': False}, failure=str(error))
    return report


def publish(documents, bucket, now, say=print):
    """Steps 1 to 6 of the header. Returns the report. Raises Stopped."""
    index, stored = load(documents)
    family = lambda kind: mpdocs.family(kind)[0]
    seat = lambda kind: mpdocs.family(kind)[1]
    say(f'the documents are the ones their index names: {", ".join(sorted({family(kind) for kind in stored} | set(index.get("sets", {}))))}')
    current = read_manifest(bucket)
    say('the bucket has no manifest yet: a first publish' if current is None else f'the bucket\'s manifest was published {current.get("published_at")}')
    before = (current or {}).get('documents', {})
    held_before = (current or {}).get('held', {})
    today = now.strftime('%Y-%m-%d')
    report = {'ok': True, 'changed': False, 'manifest': None, 'published': [], 'same': [], 'held': {}, 'unbuilt': index['unbuilt'], 'notes': [],
              'documents': {}, 'seats_changed': {}, 'rolled_back_to': None, 'sets': {}, 'stale': {}}
    index_sets = index.get('sets', {})
    mine = set(index['documents']) | set(index_sets)
    held = {kind: entry for kind, entry in held_before.items() if kind not in mine}
    of_seats = {}       # what was decided for the documents of seats, kind by kind, said once and without the seats
    for kind in sorted(index['documents']):
        found = index['documents'][kind]
        if before.get(kind) and before[kind]['content'] != found['content']:
            floor = fewer(bucket, before[kind], stored[kind])
            if floor:
                found = dict(found, floors=[*found.get('floors', []), floor])
        what, holding, note, logged = decide(found, before.get(kind), held_before.get(kind), today)
        report['documents'][kind] = {'before': (before.get(kind) or {}).get('content'), 'after': found['content']}
        if note:
            report['notes'].append(f'{kind}: {note}')
        if seat(kind):
            of_seats.setdefault(family(kind), set()).add(logged)
        else:
            say(f'{kind}: {logged}')
        if what == 'hold':
            held[kind] = holding
            report['held'][kind] = holding
        else:
            report['same' if what == 'same' else 'published'].append(kind)
    dropped = set()     # held entries this run lets go: of a seat that has no sitting member
    if 'roster' in stored and 'roster' not in report['held']:
        vacant = {uid for uid, found in json.loads(stored['roster'])['data']['seats'].items() if not found['sitting']}
        dropped = {kind for kind in held if seat(kind) in vacant}
        held = {kind: entry for kind, entry in held.items() if kind not in dropped}
    for kind, said in sorted(of_seats.items()):
        for logged in sorted(said):
            say(f'{kind}, a document for a seat: {"all" if len(said) == 1 else "some"} {logged}')
    failing = {seat(kind) for kind in [*report['held'], *index['unbuilt']] if seat(kind)}
    if len(failing) > mpdocs.MAX_SEATS_FAILED:
        report['withheld'] = [kind for kind in report['published'] if seat(kind) or kind == mpdocs.TOTAL]
        report['published'] = [kind for kind in report['published'] if kind not in report['withheld']]
        report['notes'].append(f'{len(failing)} seats have a document held or not built, more than {mpdocs.MAX_SEATS_FAILED}: '
                               'no seat\'s document is published from this run, and no new question total')
        say(f'more than {mpdocs.MAX_SEATS_FAILED} seats have a document held or not built: no seat\'s document is published from this run, and no new question total')
    plans = {}
    for kind in sorted(index_sets):
        made, seats_before, report['sets'][kind] = plan_set(kind, index_sets[kind], bucket, before.get(kind), held_before.get(kind), today, say)
        plans[kind] = made, seats_before
        report['documents'][kind] = {'before': (before.get(kind) or {}).get('content'), 'after': (before.get(kind) or {}).get('content')}
        report['notes'] += [f'{kind}/{note}' for note in made['notes']]
        report['same' if not made['publish'] else 'published'].append(kind)
        if made['held']:
            held[kind] = {'seats': made['held']}
    trouble = any(found['failing'] for found in report['sets'].values())
    # What makes this run fail: what it holds or could not build. A Harvester of documents also fails for what of its own
    # the manifest still holds; what another Harvester holds is that one's to fail for.
    waiting = {kind for kind in held if kind not in sets.PART_KIND} if index['documents'] else set(report['held'])
    good = not (waiting or report['unbuilt'] or report.get('withheld') or trouble)
    if not report['published'] and held == held_before:
        say('nothing new: no object and no manifest written' if not held else 'nothing new and the same documents held: nothing written')
        report['ok'] = good
        report['stale'] = stale(index_sets, before, now)
        return report
    documents_now = dict(before)
    for kind in report['published']:
        if kind in index_sets:
            documents_now[kind] = write_set(kind, index_sets[kind], *plans[kind], documents, bucket, say)
            report['documents'][kind]['after'] = documents_now[kind]['content']
            report['seats_changed'][kind] = plans[kind][0]['publish']
            continue
        found = index['documents'][kind]
        if 'seats' in (json.loads(stored[kind]).get('data') or {}):
            report['seats_changed'][kind] = seats_changed(bucket, before.get(kind), stored[kind])
        wrote = put_checked(bucket, found['key'], stored[kind])
        if not seat(kind):
            say(f'{kind}: {found["key"]} {"written and read back" if wrote else "was already in the bucket with these bytes"}')
        documents_now[kind] = {name: found[name] for name in (*mpdocs.ENTRY_KEYS, mpdocs.COVERS) if name in found}
    for kind in sorted({family(kind) for kind in report['published'] if seat(kind)}):
        say(f'{kind}, a document for a seat: each one to be published is in the bucket under its own name, written and read back or there already with these bytes')
    # Another Harvester may have published while this one was writing its objects. What it published and what it holds
    # are taken from the manifest as it is now, read again just before this run's own is written.
    latest = read_manifest(bucket)
    if latest != current:
        say('the manifest changed while this run was writing: the documents of the other kinds are taken as they are now')
        theirs, theirs_held = (latest or {}).get('documents', {}), (latest or {}).get('held', {})
        documents_now = {**{kind: entry for kind, entry in theirs.items() if kind not in mine},
                         **{kind: entry for kind, entry in documents_now.items() if kind in mine}}
        held = {**{kind: entry for kind, entry in theirs_held.items() if kind not in mine | dropped}, **{kind: entry for kind, entry in held.items() if kind in mine}}
    manifest = {'schema': mpdocs.SCHEMA, 'published_at': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'harvester': index.get('harvester'),
                'documents': documents_now, 'held': held}
    try:
        report['manifest'] = write_manifest(bucket, manifest, now.strftime('%Y%m%dT%H%M%SZ'), say)
    except Unconfirmed as error:
        return unconfirmed(report, error)
    report['changed'] = True
    report['ok'] = good
    report['stale'] = stale(index_sets, documents_now, now)
    return report


def stale(index_sets, documents, now):
    """The sets of this run whose published index is older than sets.STALE_DAYS: {kind: {'fetched_at', 'days'}}.

    An index is written anew by every run that finds a seat changed, and the portal changes every week. One that old,
    behind runs that passed, means no run has found anything new for that long, which is worth a person's look."""
    found = {}
    for kind in index_sets:
        days = age_in_days((documents.get(kind) or {}).get('fetched_at'), now)
        if days is not None and days > sets.STALE_DAYS:
            found[kind] = {'fetched_at': documents[kind]['fetched_at'], 'days': days, 'limit': sets.STALE_DAYS}
    return found


def group(kind):
    """The name `--only` takes for a document's kind: `questions/S19_11.open` and `questions.open` are both `questions`."""
    return kind.split('/')[0].split('.')[0]


def rollback(stamp, bucket, now, say=print, only=None):
    """Write the set a kept manifest names as the current one. Returns the report. Raises Stopped.

    With `only`, a list of names (`group`): those documents alone are put back as the kept manifest has them,
    and every other stays as the current manifest has it. One the kept manifest does not have is taken out."""
    try:
        key = mpdocs.kept_manifest_key(stamp)
    except ValueError as error:
        raise Stopped(str(error)) from error
    old = read_manifest(bucket, key)
    if old is None:
        raise Stopped(f'the bucket holds no {key}')
    theirs = lambda entries: {kind: entry for kind, entry in entries.items() if not only or group(kind) in only}       # noqa: E731
    others = lambda entries: {kind: entry for kind, entry in entries.items() if only and group(kind) not in only}       # noqa: E731
    for kind, found in sorted(theirs(old['documents']).items()):
        there = bucket.get(found['key'])
        problems = [f'{kind}: {found["key"]} is no longer in the bucket'] if there is None else mpdocs.check_entry(kind, found, there)
        if problems:
            raise Stopped('the set cannot be put back: ' + '; '.join(problems))
    say(f'every object to be put back from {key} is in the bucket with the bytes it names')
    current = read_manifest(bucket)
    removed = []
    if only:
        now_named = (current or {}).get('documents', {})
        removed = sorted({group(kind) for kind in theirs(now_named) if kind not in old['documents']})
        old = dict(old, documents={**others(now_named), **theirs(old['documents'])}, held=others((current or {}).get('held', {})))
        for name in removed:
            say(f'{key} is from before some {name} documents were published: the manifest will not name them')
    manifest = {'schema': mpdocs.SCHEMA, 'published_at': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'harvester': old.get('harvester'),
                'documents': old['documents'], 'held': old.get('held', {}) if only else {}, 'rolled_back_to': stamp}
    if only:
        manifest['rolled_back_only'] = sorted(only)
    before = (current or {}).get('documents', {})
    report = {'ok': True, 'changed': True, 'manifest': None,
              'published': sorted(kind for kind, found in old['documents'].items() if (before.get(kind) or {}).get('content') != found['content']),
              'same': sorted(kind for kind, found in old['documents'].items() if (before.get(kind) or {}).get('content') == found['content']),
              'held': {}, 'notes': [f'rolled back to the manifest of {stamp}' + (f', the {", ".join(sorted(only))} documents alone' if only else '')]
              + [f'the manifest now names none of some {name} documents it did' for name in removed],
              'seats_changed': {}, 'rolled_back_to': stamp,
              'documents': {kind: {'before': (before.get(kind) or {}).get('content'), 'after': (old['documents'].get(kind) or {}).get('content')}
                            for kind in sorted(set(before) | set(old['documents']))}}
    try:
        report['manifest'] = write_manifest(bucket, manifest, now.strftime('%Y%m%dT%H%M%SZ'), say)
    except Unconfirmed as error:
        return unconfirmed(report, error)
    return report


def check(bucket, say=print, published=None):
    """Whether the key can read the bucket: its manifest, or that there is none yet. Returns the report. Raises Stopped.

    `published`: a file to write that manifest into (`null` for none), for the Harvester's job, which has no key."""
    current = read_manifest(bucket)
    say('the key reads the bucket: ' + ('no manifest is published yet' if current is None else f'its manifest was published {current.get("published_at")}'))
    if published:
        Path(published).parent.mkdir(parents=True, exist_ok=True)
        Path(published).write_text(json.dumps(current) + '\n', encoding='utf-8')
        say('the manifest as it is published is handed to the harvest job, which has no key')
    return {'ok': True, 'changed': False, 'checked': True}


def main(argv=None, bucket=None, now=None, say=None, env=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument('--check', action='store_true', help='only: the guard, the key, and one read of the bucket')
    what.add_argument('--documents', help='a Harvester\'s output directory: the documents and index.json')
    what.add_argument('--rollback-to', help='the time of a kept manifest, as in its name: 20261230T211700Z')
    ap.add_argument('--only', action='append', metavar='KIND', help='with --rollback-to: put back the documents of this name alone; may be repeated')
    ap.add_argument('--instance', required=True, choices=sorted(instances.INSTANCES), help='the instance of the job')
    ap.add_argument('--bucket', required=True, help='the bucket to publish to; it must be the instance\'s own')
    ap.add_argument('--published', help='with --check: write the manifest that was read here, for the harvest job')
    ap.add_argument('--report', help='write what happened here as JSON')
    args = ap.parse_args(argv)
    if args.published and not args.check:
        ap.error('--published goes with --check')
    if args.only and not args.rollback_to:
        ap.error('--only goes with --rollback-to')
    say = say or (lambda line='': print(line, flush=True))
    now = now or dt.datetime.now(dt.timezone.utc)
    env = os.environ if env is None else env
    try:
        # the guard and the key come first, also when a test hands in a bucket of its own
        opened = open_bucket(args.instance, args.bucket, env)
        bucket = bucket or opened
        say(f'instance: {args.instance}; bucket: {bucket.name}')
        if args.check:
            report = check(bucket, say, args.published)
        else:
            report = rollback(args.rollback_to, bucket, now, say, args.only) if args.rollback_to else publish(args.documents, bucket, now, say)
    except Stopped as stopped:
        say(f'STOPPED: {stopped.logged}')
        report = {'ok': False, 'changed': False, 'failure': str(stopped)}
    if report.get('manifest') and report['manifest'].get('confirmed') is False:
        say(f'UNCONFIRMED: {report["failure"]}')
    if report['ok'] is False and report.get('held'):
        say(f'HELD: {", ".join(sorted({mpdocs.family(kind)[0] for kind in report["held"]}))}. The manifest keeps the version it had.')
    for kind, why in sorted(report.get('unbuilt', {}).items()):
        if not mpdocs.family(kind)[1]:
            say(f'NOT BUILT: {kind}: {why}. The manifest keeps the {kind} document it names, or names none, and this run fails.')
    for kind in sorted({mpdocs.family(kind)[0] for kind in report.get('unbuilt', {}) if mpdocs.family(kind)[1]}):
        say(f'NOT BUILT: {kind}, for some seats: the alert issue says which and why. The manifest keeps what it names for them, and this run fails.')
    for kind, found in sorted(report.get('sets', {}).items()):
        if found['failing']:
            say(f'SEATS FAILED OR HELD: {kind}. Each keeps the record that is published for it, and this run fails; the alert issue says which and why.')
    for kind in sorted(report.get('stale', {})):
        say(f'STALE: no run has found a new {kind} record for longer than {sets.STALE_DAYS} days. This run does not fail for it; the alert issue is opened.')
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, indent=1) + '\n', encoding='utf-8')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
