"""A document that is a set of parts, one for each seat: the fund record.

The manifest (harvest/mpdocs.py) names one document of each kind. A record kept
seat by seat would put 543 entries of a kind into it, and every MP page reads
the manifest. So such a record is one document, its *index*, which the manifest
names like any other, and one object for each seat, a *part*, which the index
names:

    data/mp/v1/fund.<12 hex>.json              the index: {"seats": {"S19_11": {"key": ..., "content": ..., "works": ...}}}
    data/mp/v1/fund/S19_11.<12 hex>.json       a part: that seat's document, of kind `fund-seat`

A part is named, like every document, by the first 12 hex digits of the sha256
of its bytes, and is never written over. Its content hash (over its schema,
kind and data, not over when it was fetched) is in the index, and decides
whether the seat changed.

The Harvester (harvest/fund.py) cannot read the bucket, so it does not write the
index. It hands on the parts it built, and index.json names them under `sets`:

    "sets": {"fund": {"source": {...}, "sources": [...], "data": {"loksabha": 18, "term": "18th Lok Sabha"},
                      "parts": {"S19_11": {"key", "content", "sha256", "bytes", "fetched_at", "works"}},
                      "failed": {"S25_18": "why this seat's part was not built"}}}

harvest/publish.py puts the index together, with plan() and index_document()
here: a seat whose part is the published one, fact for fact, keeps the entry it
has; a seat whose part was not built keeps the entry it has; a changed seat gets
the new part, unless the change is one a fund record does not make by itself.

What a fund record does not do by itself (CHECKS): go from works to none, or
lose more than a tenth of its works. Such a part is *held*: the seat keeps the
entry it has. The same shrunken count for the seat, seen on three different
days, is taken to be the world and is published. And when more than LIMIT seats
of one run failed or are held, nothing of that run is published at all: that
many at once is a block or a change in what the portal sends, not the world.

Standard library only.
"""
import json
import re

if __package__ in (None, ''):       # pragma: no cover
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest import mpdocs  # noqa: E402

FUND = 'fund'
PART_KIND = {FUND: 'fund-seat'}       # the kind a part says it is
SEAT = r'[SU]\d\d_\d+'                # a seat id of the atlas map
LIMIT = 11                            # seats: 2% of the 543. More than this failing in one run publishes nothing of the run
DAYS_TO_ACCEPT = 3
LOST = 10                             # a record may lose up to one work in this many
STALE_DAYS = 15                       # the index older than this, while runs pass, is an alert
PART_KEYS = ('key', 'content', 'sha256', 'bytes', 'fetched_at', 'works')      # a part's entry in index.json
SEAT_KEYS = ('key', 'content', 'works')                                       # a seat's entry in the published index


def part_key(kind, uid, stored):
    return f'{mpdocs.PREFIX}{kind}/{uid}.{mpdocs.sha256(stored)[:12]}.json'


def part_document(kind, source, sources, data):
    """A seat's document: `source` is the seat's own first request, `sources` every other request it was built from."""
    return {'schema': mpdocs.SCHEMA, 'kind': PART_KIND[kind], 'provenance': 'published', 'source': source, 'sources': sources, 'data': data}


def part_entry(kind, uid, doc, works):
    """(the bytes to store, the part's entry in index.json)."""
    stored = mpdocs.encode(doc)
    return stored, {'key': part_key(kind, uid, stored), 'content': mpdocs.content_hash(doc), 'sha256': mpdocs.sha256(stored),
                    'bytes': len(stored), 'fetched_at': doc['source']['fetched_at'], 'works': works}


def check_seat(kind, uid, found, keys=SEAT_KEYS):
    """What is wrong with a seat's entry, in index.json (keys=PART_KEYS) or in a published index."""
    where = f'{kind}/{uid}'
    if kind not in PART_KIND or not re.fullmatch(SEAT, str(uid)):
        return [f'{where}: not a seat of a set this job knows']
    if not isinstance(found, dict):
        return [f'{where}: the entry is not an object']
    problems = [f'{where}: no {name}' for name in keys if name not in found]
    if problems:
        return problems
    if not isinstance(found['content'], str) or not mpdocs.SHA256.match(found['content']):
        problems.append(f'{where}: content is not 64 lower-case hex digits')
    if not isinstance(found['key'], str) or not re.fullmatch(re.escape(f'{mpdocs.PREFIX}{kind}/{uid}.') + r'[0-9a-f]{12}\.json', found['key']):
        problems.append(f'{where}: the key {found["key"]!r} is not {mpdocs.PREFIX}{kind}/{uid}.<12 hex>.json')
    if isinstance(found['works'], bool) or not isinstance(found['works'], int) or found['works'] < 0:
        problems.append(f'{where}: works is not a count')
    return problems


def check_part(kind, uid, found, stored):
    """What is wrong with a part's entry in index.json and with the bytes it names."""
    where = f'{kind}/{uid}'
    problems = check_seat(kind, uid, found, PART_KEYS)
    if problems:
        return problems
    if mpdocs.sha256(stored) != found['sha256'] or len(stored) != found['bytes'] or not found['key'].endswith(f'.{found["sha256"][:12]}.json'):
        return [f'{where}: the bytes are not the ones the entry names, by hash or by length']
    try:
        doc = json.loads(stored.decode('utf-8'))
    except ValueError:
        return [f'{where}: the bytes are not JSON']
    if not isinstance(doc, dict) or doc.get('schema') != mpdocs.SCHEMA or doc.get('kind') != PART_KIND[kind]:
        return [f'{where}: the document does not say it is a {mpdocs.SCHEMA} {PART_KIND[kind]}']
    data = doc.get('data')
    if not isinstance(data, dict) or data.get('seat') != uid:
        return [f'{where}: the document is not of the seat it is named by']
    if mpdocs.content_hash(doc) != found['content']:
        return [f'{where}: the content hash is not the one the entry names']
    return []


def check_set(kind, found):
    """What is wrong with a set as index.json names it, before any of its parts is read."""
    if kind not in PART_KIND:
        return [f'{kind}: not a set this job knows']
    if not isinstance(found, dict) or not isinstance(found.get('parts'), dict) or not isinstance(found.get('failed'), dict) \
            or not isinstance(found.get('data'), dict) or not isinstance(found.get('sources'), list) or 'source' not in found:
        return [f'{kind}: the set does not have its source, sources, data, parts and failed']
    if 'seats' in found['data']:
        return [f'{kind}: the set\'s data names seats, which the index does']
    if not found['parts'] or set(found['parts']) & set(found['failed']):
        return [f'{kind}: no part was built, or a seat is both built and failed']
    return [f'{kind}/{uid}: not a seat id' for uid in found['failed'] if not re.fullmatch(SEAT, str(uid))]


def published_seats(doc, kind):
    """The seats of a published index, {seat id: entry}. Raises ValueError when it is not an index this job wrote."""
    if not isinstance(doc, dict) or doc.get('schema') != mpdocs.SCHEMA or doc.get('kind') != kind or not isinstance(doc.get('data'), dict) \
            or not isinstance(doc['data'].get('seats'), dict):
        raise ValueError(f'not a {mpdocs.SCHEMA} {kind} index')
    problems = [problem for uid, found in doc['data']['seats'].items() for problem in check_seat(kind, uid, found)]
    if problems:
        raise ValueError('; '.join(problems[:5]))
    return doc['data']['seats']


def shrunk(before, works):
    """The check a seat's new count of works fails against the published one's: (its name, in words) or None."""
    if not before or works >= before:
        return None
    if works == 0:
        return 'works-to-none', f'the published record has {before} works and this one none'
    if (before - works) * LOST > before:
        return 'works-lost', f'the published record has {before} works and this one {works}: more than one in {LOST} is gone'
    return None


def plan(found, before, held_before, today):
    """What to do with a set a run built, against the published index's seats `before` ({} when there is none).

    Returns {'publish': [seat ids whose part is to be written and named], 'same': [...], 'held': {seat id: {...}},
             'released': [...], 'kept': [seat ids that failed in the run and keep what they have], 'absent': [failed, and nothing published],
             'failing': how many seats failed or are held, 'refused': whether that is over LIMIT, 'notes': [...]}.
    `held` is what the manifest is to remember: for each held seat the check, the count, and the days it was seen."""
    held_before = held_before if isinstance(held_before, dict) else {}
    out = {'publish': [], 'same': [], 'held': {}, 'released': [], 'kept': [], 'absent': [], 'notes': []}
    released = {}       # {seat id: (what is held of it if it is not published after all, the check it failed)}
    for uid in sorted(found['parts']):
        new, old = found['parts'][uid], before.get(uid)
        if old and old['content'] == new['content']:
            out['same'].append(uid)
            continue
        check = shrunk(old['works'] if old else 0, new['works'])
        if check is None:
            out['publish'].append(uid)
            continue
        was = held_before.get(uid)
        again = isinstance(was, dict) and was.get('check') == check[0] and was.get('value') == new['works']
        days = sorted(set((was.get('days') or []) if again else []) | {today})
        held = {'check': check[0], 'value': new['works'], 'before': old['works'], 'days': days}
        if len(days) >= DAYS_TO_ACCEPT:
            released[uid] = held, check[1]
        else:
            out['held'][uid] = held
            out['notes'].append(f'{uid}: {check[1]}; held, day {len(days)} of {DAYS_TO_ACCEPT} for this count')
    for uid in sorted(found['failed']):
        out['kept' if uid in before else 'absent'].append(uid)
        if isinstance(held_before.get(uid), dict):       # a seat held before and not built now: what was seen of it stays
            out['held'][uid] = held_before[uid]
    out['failing'] = len(found['failed']) + sum(1 for uid in out['held'] if uid in found['parts'])
    out['refused'] = out['failing'] > LIMIT
    for uid, (held, why) in released.items():
        seen = f'{uid}: {why}; the same count was seen on {len(held["days"])} days ({", ".join(held["days"])})'
        if out['refused']:
            out['held'][uid] = held
            out['notes'].append(f'{seen}; held, as nothing of this run is published')
        else:
            out['publish'].append(uid)
            out['released'].append(uid)
            out['notes'].append(f'{seen}, so it is published')
    out['publish'].sort()
    if out['refused']:
        out['notes'].append(f'{out["failing"]} seats failed or are held, more than the limit of {LIMIT}: nothing of this run is published')
        out['publish'] = []
    return out


def index_document(kind, found, before, publish):
    """The index to publish: every seat's published entry, with the new part's for each seat in `publish`."""
    seats = {uid: {name: entry[name] for name in SEAT_KEYS} for uid, entry in before.items()}
    for uid in publish:
        seats[uid] = {name: found['parts'][uid][name] for name in SEAT_KEYS}
    doc = mpdocs.document(kind, found['source'], dict(found['data'], seats=dict(sorted(seats.items()))))
    doc['sources'] = found['sources']
    return doc
