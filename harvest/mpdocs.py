"""The MP documents the scheduled Harvesters publish, and the manifest that names the current set.

A document is one JSON object in an environment's R2 bucket:

    {"schema": "mp/v1", "kind": "roster", "provenance": "published",
     "source": {"publisher": ..., "url": ..., "sha256": ..., "fetched_at": ...},
     "data": {...}}

Two hashes are taken of it, and they answer different questions:

  * its *content* hash is over `schema`, `kind` and `data` alone: not over the
    fetch time, not over the hash of the response it was built from. The same
    facts fetched on two days have the same content hash, which is how a run
    that finds nothing new comes to publish nothing;
  * its *name* ends in the first 12 hex digits of the sha256 of the bytes
    stored, so reading an object back proves it is the object named, and two
    different objects never share a name: nothing is written over.

Keys are the path the Worker serves the object at, relative to the atlas root
(/elections/india/), the rule the bill PDFs in the same bucket already follow:

    data/mp/v1/manifest.json                 the current set; the one name written over
    data/mp/v1/manifests/<time>.json         each manifest as it was published, for a rollback
    data/mp/v1/<kind>.<12 hex>.json          a document

A kind is a name (`roster`, `bills`), a name and a part (`attendance.open`), or
either of those for one seat of the atlas map, by the map's id
(`questions/S19_11.open`): never by a spelling of the seat's name. family()
gives the kind without its seat, and the seat.

A document built from more than one answer names the first as `source` and the
rest as `sources`; the provenance gate (harvest/validate.py) checks every one.

The manifest:

    {"schema": "mp/v1", "published_at": ..., "harvester": {"commit": ..., "run": ...},
     "documents": {"roster": {"key": ..., "content": ..., "sha256": ..., "bytes": ..., "fetched_at": ...}, ...},
     "held": {"roster": {"floor": ..., "value": ..., "days": [...]}}}

An entry may also carry `covers`: a few characters in which the Harvester notes
what the document is of (whose questions, for which sessions), so that its next
run can tell from the manifest alone what is published, without reading a
thousand documents. Only a published document's entry changes, so `covers` is
always true of the object the entry names.

Standard library only.
"""
import hashlib
import json
import re

SCHEMA = 'mp/v1'
PREFIX = 'data/mp/v1/'
MANIFEST_KEY = PREFIX + 'manifest.json'
KEPT_MANIFESTS = PREFIX + 'manifests/'
INDEX = 'index.json'                      # in a run's output directory: what the run built
STAMP = re.compile(r'^\d{8}T\d{6}Z$')     # 20261230T211700Z
SEAT = r'[A-Z][0-9]{2}_[0-9]+'             # a seat's id on the atlas map: S19_11, U08_2
KIND = re.compile(rf'^[a-z][a-z0-9-]*(?:/({SEAT}))?(?:\.[a-z]+)?$')
SHA256 = re.compile(r'^[0-9a-f]{64}$')
ENTRY_KEYS = ('key', 'content', 'sha256', 'bytes', 'fetched_at')
COVERS = 'covers'                         # an entry's optional note of what the document is of
TOTAL = 'question-total'
MAX_SEATS_FAILED = 11                     # 2% of the 543 seats: more failing in one run is a block or a changed answer, not the world


def canonical(value):
    """A JSON value as bytes that depend only on what it holds: keys sorted, no spaces, UTF-8."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def family(kind):
    """(the kind without its seat, the seat's id or None): `questions/S19_11.open` is ('questions.open', 'S19_11')."""
    found = KIND.match(kind) if isinstance(kind, str) else None
    if not found or not found.group(1):
        return kind, None
    return kind.replace('/' + found.group(1), ''), found.group(1)


def document(kind, source, data, sources=()):
    """A document built from the answer `source` names, and from those `sources` name when there was more than one."""
    if not KIND.match(kind):
        raise ValueError(f'not a document kind: {kind!r}')
    doc = {'schema': SCHEMA, 'kind': kind, 'provenance': 'published', 'source': source, 'data': data}
    if sources:
        doc['sources'] = list(sources)
    return doc


def content_hash(doc):
    """The hash two documents share exactly when they state the same facts."""
    return sha256(canonical({'schema': doc.get('schema'), 'kind': doc.get('kind'), 'data': doc.get('data')}))


def encode(doc):
    """The bytes stored for a document."""
    return canonical(doc) + b'\n'


def key_for(kind, stored):
    return f'{PREFIX}{kind}.{sha256(stored)[:12]}.json'


def filename(key):
    """Where a document is in a run's output directory: its key without the prefix, so a seat's documents are under their kind."""
    if not key.startswith(PREFIX) or '..' in key:
        raise ValueError(f'not a key under {PREFIX}: {key!r}')
    return key[len(PREFIX):]


def kept_manifest_key(stamp):
    if not STAMP.match(stamp):
        raise ValueError(f'not a manifest time (20261230T211700Z): {stamp!r}')
    return f'{KEPT_MANIFESTS}{stamp}.json'


def entry(doc, covers=None):
    """(the bytes to store, the manifest's entry for them). `covers` is the Harvester's note of what the document is of."""
    stored = encode(doc)
    found = {'key': key_for(doc['kind'], stored), 'content': content_hash(doc), 'sha256': sha256(stored),
             'bytes': len(stored), 'fetched_at': doc['source']['fetched_at']}
    if covers is not None:
        found[COVERS] = covers
    return stored, found


def measures(doc):
    """What a document must never have fewer of than the version published before it: {name: count}.

    A member's questions: how many, session by session, under that member's number,
    so another member's document for the same seat is not compared with it. A
    register: the rows of each sitting date, 0 for a date with no register yet.
    harvest/publish.py holds a document back when a name both versions have has
    a lower count in the new one. Any other document has none."""
    data = doc.get('data') if isinstance(doc, dict) else None
    kind = family(doc.get('kind'))[0] if isinstance(doc, dict) else None
    try:
        if kind in ('questions.open', 'questions.past'):
            counts = {f'{data["loksabha"]}/{data["mpsno"]}/session {number}': 0 for number in data['sessions']}
            for question in data['questions']:
                counts[f'{data["loksabha"]}/{data["mpsno"]}/session {question["session"]}'] += 1
            return counts
        if kind in ('attendance.open', 'attendance.past'):
            dates = [day for session in data['sessions'] for day in session['dates']]
            counts = {day: sum(1 for marks in data['members'].values() if marks[at] != '-') for at, day in enumerate(dates)}
            counts.update({day: 0 for day in data['pending']})
            return counts
    except (KeyError, TypeError, IndexError):
        pass
    return {}


def check_entry(kind, found, stored=None):
    """What is wrong with a manifest's (or an index's) entry for `kind`, and with the bytes it names when given."""
    if not isinstance(found, dict):
        return [f'{kind}: the entry is not an object']
    problems = [f'{kind}: no {name}' for name in ENTRY_KEYS if name not in found]
    if problems:
        return problems
    for name in ('content', 'sha256'):
        if not isinstance(found[name], str) or not SHA256.match(found[name]):
            problems.append(f'{kind}: {name} is not 64 lower-case hex digits')
    if COVERS in found and not isinstance(found[COVERS], str):
        problems.append(f'{kind}: {COVERS} is not text')
    if not KIND.match(kind) or not isinstance(found['key'], str) or not re.fullmatch(re.escape(f'{PREFIX}{kind}.') + r'[0-9a-f]{12}\.json', found['key']):
        problems.append(f'{kind}: the key {found["key"]!r} is not {PREFIX}{kind}.<12 hex>.json')
    elif not problems and not found['sha256'].startswith(found['key'][len(f'{PREFIX}{kind}.'):-len('.json')]):
        problems.append(f'{kind}: the key does not name the sha256 beside it')
    if problems or stored is None:
        return problems
    if sha256(stored) != found['sha256'] or len(stored) != found['bytes']:
        return [f'{kind}: the bytes are not the ones the entry names, by hash or by length (sha256 {sha256(stored)[:12]}…)']
    try:
        doc = json.loads(stored.decode('utf-8'))
    except ValueError:
        return [f'{kind}: the bytes are not JSON']
    if not isinstance(doc, dict) or doc.get('schema') != SCHEMA or doc.get('kind') != kind:
        return [f'{kind}: the document does not say it is a {SCHEMA} {kind}']
    if content_hash(doc) != found['content']:
        return [f'{kind}: the content hash is not the one the entry names']
    return []
