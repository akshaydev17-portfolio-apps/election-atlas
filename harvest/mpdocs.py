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

The manifest:

    {"schema": "mp/v1", "published_at": ..., "harvester": {"commit": ..., "run": ...},
     "documents": {"roster": {"key": ..., "content": ..., "sha256": ..., "bytes": ..., "fetched_at": ...}, ...},
     "held": {"roster": {"floor": ..., "value": ..., "days": [...]}}}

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
KIND = re.compile(r'^[a-z][a-z0-9-]*$')
SHA256 = re.compile(r'^[0-9a-f]{64}$')
ENTRY_KEYS = ('key', 'content', 'sha256', 'bytes', 'fetched_at')


def canonical(value):
    """A JSON value as bytes that depend only on what it holds: keys sorted, no spaces, UTF-8."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def document(kind, source, data):
    if not KIND.match(kind):
        raise ValueError(f'not a document kind: {kind!r}')
    return {'schema': SCHEMA, 'kind': kind, 'provenance': 'published', 'source': source, 'data': data}


def content_hash(doc):
    """The hash two documents share exactly when they state the same facts."""
    return sha256(canonical({'schema': doc.get('schema'), 'kind': doc.get('kind'), 'data': doc.get('data')}))


def encode(doc):
    """The bytes stored for a document."""
    return canonical(doc) + b'\n'


def key_for(kind, stored):
    return f'{PREFIX}{kind}.{sha256(stored)[:12]}.json'


def kept_manifest_key(stamp):
    if not STAMP.match(stamp):
        raise ValueError(f'not a manifest time (20261230T211700Z): {stamp!r}')
    return f'{KEPT_MANIFESTS}{stamp}.json'


def entry(doc):
    """(the bytes to store, the manifest's entry for them)."""
    stored = encode(doc)
    return stored, {'key': key_for(doc['kind'], stored), 'content': content_hash(doc), 'sha256': sha256(stored),
                    'bytes': len(stored), 'fetched_at': doc['source']['fetched_at']}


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
