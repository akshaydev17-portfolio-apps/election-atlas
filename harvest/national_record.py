"""The national record: the one shape a country's harvester writes for one election.

A harvester under countries/<CC>/harvest/ fetches the official file, cross-checks it
against each second official table its registry names, and writes one record:

    {"schema": 1, "provenance": "published", "country": "GB",
     "house": {"id": "GB:commons", "kind": "lower", "name": "House of Commons",
               "system": "fptp", "national": true, "region": "GB"},
     "election": {"year": 2024, "label": null, "held_from": "2024-07-04",
                  "held_to": "2024-07-04", "status": "certified"},
     "path": "national/GB/commons/2024.json",
     "note": "...", "licence": {"name": ..., "url": ..., "attribution": ...},
     "source": {publisher, url, sha256, fetched_at},      the file the contests come from
     "sources": [{...}, ...],                              each second table
     "cross_checks": [{"check": "seats-by-party", "second": 0, "outcome": "match", "detail": "..."}],
     "regions": [{"code": "GB", "name": "United Kingdom", "kind": "nation"}, ...],
     "parties": [{"code": "GB:Lab", "name": "Labour", "abbreviation": "Lab"}, ...],
     "seat_defaults": {"tier": "district", "magnitude": 1, "delimitation": 2024},
     "totals": {...},                                      published totals, optional
     "contests": [{"seat": {"number": "E14001063", "name": "Aldershot", "region": "GB-ENG"},
                   "held_on": "2024-07-04", "extra": {...},
                   "candidacies": [{"party": "GB:Lab", "candidate": "Alex Baker", "votes": 19764}, ...],
                   "elected": [{"member": "Alex Baker", "party": "GB:Lab"}]}, ...]}

Ids outside India carry the country's ISO code (`GB:commons`, `GB:Lab`), and a
record's path is national/<CC>/<house>/<year>.json, so nothing a record writes can
meet a row or a file of another country.

The raw official files are never committed, and neither is the record. Its bytes
(`serialize`) go to R2 under `key_of(sha256)`, and countries/<CC>/inputs/manifest.json,
which is committed, names it: the record's sha256 and size, and each source's
publisher, url, sha256, fetched_at and size. The import reads the record back from R2
and refuses bytes the manifest does not name (backend/national_store.py,
backend/d1/ingest_national.py); the export refuses to publish a national file whose
bytes are not the manifest's (backend/d1/export_national.py).

`problems` is the shape gate: it lists everything wrong with a record. It is run by
the harvester before it writes and by the import before any SQL exists, beside
harvest/validate.py, which checks provenance and sources. What this importer does not
carry yet is refused, never dropped: an electoral system other than first past the
post, a list or electors' allocation, a later count.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from harvest.registry import COUNTRIES, publishers  # noqa: E402

SCHEMA = 1
BODY = 'contests'
LAYOUT = {'indent': None, 'ascii': False, 'newline': True}
KEY_PREFIX = 'national-records/'

# the vocabularies of backend/migrations/0003_countries.sql
HOUSE_KINDS = ('lower', 'upper', 'unicameral', 'president')
SYSTEMS = ('fptp', 'irv', 'list-pr', 'parallel', 'mmp', 'two-round', 'electoral-college', 'stv')
REGION_KINDS = ('nation', 'state', 'ut', 'province', 'prefecture', 'region', 'territory', 'district',
                'constituent-country', 'autonomous-region', 'federal-district')
TIERS = ('district', 'list', 'at-large')
STATUSES = ('certified', 'declared')
# Electoral systems this importer carries: every seat returns the candidates named in
# `elected`. A system that allocates seats to lists or electors needs the `allocation`
# table, and one with a later count needs `contest_round`; neither is written yet.
SUPPORTED_SYSTEMS = ('fptp',)

TOP = ('schema', 'provenance', 'country', 'house', 'election', 'path', 'note', 'licence', 'source', 'sources',
       'cross_checks', 'regions', 'parties', 'seat_defaults', 'contests')
TOP_OPTIONAL = ('totals', 'excerpt')
SHA256 = re.compile(r'^[0-9a-f]{64}$')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
COLOUR = re.compile(r'^#[0-9A-Fa-f]{6}$')


class Held(RuntimeError):
    """A second official table disagrees with the source: nothing is written."""


def serialize(record) -> bytes:
    """The record's bytes: compact JSON, UTF-8, one trailing newline. The same
    function writes the file the export publishes, so the two are byte-identical."""
    return (json.dumps(record, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def key_of(sha256: str) -> str:
    """Where a record lives in R2: under its own sha256."""
    return f'{KEY_PREFIX}{sha256}.json'


def path_of(record) -> str:
    """national/<CC>/<house>/<year>.json for a record's country, house and year."""
    house = str(record['house']['id']).partition(':')[2]
    return f"national/{record['country']}/{house}/{record['election']['year']}.json"


def _keys(where, obj, required, optional=()):
    if not isinstance(obj, dict):
        return [f'{where} must be an object']
    out = [f'{where} lacks {k}' for k in required if k not in obj]
    out += [f'{where} has {k!r}, which this importer does not carry' for k in obj if k not in required + tuple(optional)]
    return out


def problems(record, allow_excerpt=False) -> list:
    """Everything wrong with a record's shape (empty when it can be imported)."""
    out = _keys('record', record, TOP, TOP_OPTIONAL)
    if out:
        return out
    if record['schema'] != SCHEMA:
        out.append(f'schema is {record["schema"]!r}, not {SCHEMA}')
    if record['provenance'] != 'published':
        out.append(f'provenance is {record["provenance"]!r}, not \'published\'')
    cc = record['country']
    if not (isinstance(cc, str) and re.fullmatch(r'[A-Z]{2}', cc)):
        return out + [f'country {cc!r} is not an ISO 3166-1 alpha-2 code']
    if 'excerpt' in record and not allow_excerpt:
        out.append('the record is an excerpt (a test fixture), not an election')
    if 'totals' in record and not (isinstance(record['totals'], dict)
                                  and all(isinstance(v, int) for v in record['totals'].values())):
        out.append('totals must be an object of whole numbers')

    house = record['house']
    out += _keys('house', house, ('id', 'kind', 'name', 'system', 'national', 'region'))
    election = record['election']
    out += _keys('election', election, ('year', 'label', 'held_from', 'held_to', 'status'))
    out += _keys('licence', record['licence'], ('name', 'url', 'attribution'), ('checked',))
    out += _keys('seat_defaults', record['seat_defaults'], ('tier', 'magnitude', 'delimitation'))
    if out:
        return out
    if not (isinstance(house['id'], str) and re.fullmatch(rf'{cc}:[a-z0-9-]+', house['id'])):
        out.append(f'house.id {house["id"]!r} is not {cc}:<body>')
    if house['kind'] not in HOUSE_KINDS:
        out.append(f'house.kind {house["kind"]!r} is not one of {", ".join(HOUSE_KINDS)}')
    if house['system'] not in SYSTEMS:
        out.append(f'house.system {house["system"]!r} is not an electoral system the schema knows')
    elif house['system'] not in SUPPORTED_SYSTEMS:
        out.append(f'house.system {house["system"]!r}: this importer carries only {", ".join(SUPPORTED_SYSTEMS)} yet')
    if not isinstance(house['national'], bool):
        out.append('house.national must be true or false')
    if not (isinstance(house['name'], str) and house['name']):
        out.append('house.name is empty')
    if not isinstance(election['year'], int) or isinstance(election['year'], bool):
        out.append('election.year must be a whole number')
    if election['status'] not in STATUSES:
        out.append(f'election.status {election["status"]!r} is not one of {", ".join(STATUSES)}')
    for k in ('held_from', 'held_to'):
        if election[k] is not None and not (isinstance(election[k], str) and DATE.match(election[k])):
            out.append(f'election.{k} {election[k]!r} is not an ISO date')
    if election['label'] is not None and not isinstance(election['label'], str):
        out.append('election.label must be text or null')
    if out:
        return out
    if record['path'] != path_of(record):
        out.append(f'path is {record["path"]!r}, not {path_of(record)!r}')
    if not (isinstance(record['note'], str) and record['note']):
        out.append('note is empty')

    # sources: every one a publisher of this country, and the licence its publisher's
    registry = publishers()
    blocks = [record['source']] + list(record['sources'] if isinstance(record['sources'], list) else [])
    for i, block in enumerate(blocks):
        where = 'source' if i == 0 else f'sources[{i - 1}]'
        entry = registry.get(block.get('publisher')) if isinstance(block, dict) else None
        if entry is None:
            out.append(f'{where}.publisher is not registered')         # harvest/validate.py says which
        elif entry['country'] != cc:
            out.append(f'{where}.publisher {block["publisher"]!r} is {entry["country"]}\'s, not {cc}\'s')
    licence = record['licence']
    primary = registry.get(record['source'].get('publisher')) if isinstance(record['source'], dict) else None
    if not all(isinstance(licence[k], str) and licence[k] for k in ('name', 'url', 'attribution')):
        out.append('licence needs a name, a url and an attribution statement')
    elif primary is not None and licence['url'] != primary['licence_url']:
        out.append(f'licence.url {licence["url"]!r} is not the registered licence of {primary["id"]} '
                   f'({primary["licence_url"]!r})')

    checks = record['cross_checks']
    if not isinstance(checks, list) or not checks:
        out.append('cross_checks is empty: an election is imported only after a second official table agrees')
    else:
        seen = set()
        for i, c in enumerate(checks):
            bad = _keys(f'cross_checks[{i}]', c, ('check', 'second', 'outcome', 'detail'))
            out += bad
            if bad:
                continue
            if c['outcome'] != 'match':
                out.append(f'cross_checks[{i}] ({c["check"]}) is {c["outcome"]!r}: a held election is not imported')
            if not (isinstance(c['second'], int) and 0 <= c['second'] < len(blocks) - 1):
                out.append(f'cross_checks[{i}].second {c["second"]!r} names no entry of sources')
            if c['check'] in seen:
                out.append(f'cross_checks names {c["check"]!r} twice')
            seen.add(c['check'])

    regions = {}
    for i, r in enumerate(record['regions'] if isinstance(record['regions'], list) else []):
        bad = _keys(f'regions[{i}]', r, ('code', 'name', 'kind'))
        out += bad
        if bad:
            continue
        if not (r['code'] == cc or str(r['code']).startswith(cc + '-')):
            out.append(f'region {r["code"]!r} is not {cc} or {cc}-<code>')
        if r['kind'] not in REGION_KINDS:
            out.append(f'region {r["code"]!r} kind {r["kind"]!r} is not a kind the schema knows')
        if r['code'] in regions:
            out.append(f'region {r["code"]!r} is listed twice')
        regions[r['code']] = r
    if regions.get(house['region'], {}).get('kind') != 'nation':
        out.append(f'house.region {house["region"]!r} is not a region of kind nation in regions')

    parties = {}
    for i, p in enumerate(record['parties'] if isinstance(record['parties'], list) else []):
        bad = _keys(f'parties[{i}]', p, ('code', 'name'), ('abbreviation', 'colour', 'extra'))
        out += bad
        if bad:
            continue
        if not (isinstance(p['code'], str) and p['code'].startswith(cc + ':') and len(p['code']) > 3):
            out.append(f'party {p["code"]!r} is not {cc}:<code>')
        if not (isinstance(p['name'], str) and p['name']):
            out.append(f'party {p["code"]!r} has no name')
        if p.get('colour') is not None and not COLOUR.match(str(p['colour'])):
            out.append(f'party {p["code"]!r} colour {p["colour"]!r} is not #RRGGBB')
        if p['code'] in parties:
            out.append(f'party {p["code"]!r} is listed twice')
        parties[p['code']] = p

    defaults = record['seat_defaults']
    out += _seat_fields('seat_defaults', defaults)
    contests = record['contests']
    if not isinstance(contests, list) or not contests:
        return out + ['contests is empty']
    seats = set()
    for i, c in enumerate(contests):
        where = f'contests[{i}]'
        bad = _keys(where, c, ('seat', 'held_on', 'candidacies', 'elected'), ('extra',))
        bad += _keys(f'{where}.seat', c.get('seat'), ('number', 'name', 'region'),
                     ('tier', 'magnitude', 'delimitation')) if not bad else []
        out += bad
        if bad:
            continue
        seat = {**defaults, **c['seat']}
        where = f'contests[{i}] ({seat["name"]})'
        out += _seat_fields(where, seat)
        if seat['region'] not in regions:
            out.append(f'{where}: region {seat["region"]!r} is not in regions')
        if not (isinstance(seat['number'], str) and seat['number']) or not (isinstance(seat['name'], str) and seat['name']):
            out.append(f'{where}: a seat needs a number (as text) and a name')
        key = (seat['region'], seat['number'], seat.get('delimitation'))
        if key in seats:
            out.append(f'{where}: seat {seat["number"]!r} of {seat["region"]} appears twice')
        seats.add(key)
        if c['held_on'] is not None and not (isinstance(c['held_on'], str) and DATE.match(c['held_on'])):
            out.append(f'{where}: held_on {c["held_on"]!r} is not an ISO date')
        if 'extra' in c and not isinstance(c['extra'], dict):
            out.append(f'{where}: extra must be an object')
        cands = c['candidacies']
        if not isinstance(cands, list) or not cands:
            out.append(f'{where}: no candidacies')
            continue
        ok = True
        for j, k in enumerate(cands):
            bad = _keys(f'{where} candidacy {j}', k, ('party', 'candidate', 'votes'), ('extra',))
            out += bad
            ok = ok and not bad
            if bad:
                continue
            if k['party'] not in parties:
                out.append(f'{where}: party {k["party"]!r} is not in parties')
            if not (isinstance(k['candidate'], str) and k['candidate']):
                out.append(f'{where}: candidacy {j} names no candidate')
            if not isinstance(k['votes'], int) or isinstance(k['votes'], bool) or k['votes'] < 0:
                out.append(f'{where}: candidacy {j} votes {k["votes"]!r} is not a count')
                ok = False
            if 'extra' in k and not isinstance(k['extra'], dict):
                out.append(f'{where}: candidacy {j} extra must be an object')
        elected = c['elected']
        if not isinstance(elected, list) or any(_keys('x', e, ('member', 'party')) for e in elected):
            out.append(f'{where}: elected must list {{member, party}}')
            continue
        if not ok:
            continue
        if isinstance(seat.get('magnitude'), int) and len(elected) != seat['magnitude']:
            out.append(f'{where}: {len(elected)} elected for a seat of magnitude {seat["magnitude"]}')
        standing = [(k['candidate'], k['party']) for k in cands]
        for e in elected:
            if (e['member'], e['party']) not in standing:
                out.append(f'{where}: elected {e["member"]!r} ({e["party"]}) is not one of its candidates')
        if house['system'] == 'fptp' and len(elected) == 1:
            # first past the post: the one member is the candidate with the most votes, and only one has them
            top = max(k['votes'] for k in cands)
            leaders = [(k['candidate'], k['party']) for k in cands if k['votes'] == top]
            if leaders != [(elected[0]['member'], elected[0]['party'])]:
                out.append(f'{where}: elected {elected[0]["member"]!r} is not the one candidate with the most votes')
    if 'excerpt' in record:
        ex = record['excerpt']
        if _keys('excerpt', ex, ('of', 'contests')) or not SHA256.match(str(ex.get('of'))) or ex.get('contests') != len(contests):
            out.append('excerpt must name the sha256 of the record it was cut from and its number of contests')
    return out


def _seat_fields(where, seat):
    out = []
    if seat.get('tier') not in TIERS:
        out.append(f'{where}: tier {seat.get("tier")!r} is not one of {", ".join(TIERS)}')
    m = seat.get('magnitude')
    if not isinstance(m, int) or isinstance(m, bool) or m < 1:
        out.append(f'{where}: magnitude {m!r} is not a whole number from 1')
    d = seat.get('delimitation')
    if not isinstance(d, int) or isinstance(d, bool):
        out.append(f'{where}: delimitation {d!r} is not a year')
    return out


# ── the committed manifest ────────────────────────────────────────────────────

def manifest_path(country, countries_dir=COUNTRIES) -> Path:
    return Path(countries_dir) / country / 'inputs' / 'manifest.json'


def load_manifest(path) -> dict:
    path = Path(path)
    if not path.is_file():
        return {'schema': 1, 'records': []}
    return json.loads(path.read_text(encoding='utf-8'))


def manifests(countries_dir=COUNTRIES) -> list:
    """[(country, manifest entry)] for every record every country's manifest names."""
    out = []
    for path in sorted(Path(countries_dir).glob('*/inputs/manifest.json')):
        for entry in load_manifest(path).get('records') or []:
            out.append((path.parent.parent.name, entry))
    return out


def entry_problems(entry) -> list:
    """What is wrong with one manifest entry's own shape."""
    out = [f'manifest entry lacks {k}' for k in ('election', 'path', 'key', 'sha256', 'size', 'sources') if k not in entry]
    if out:
        return out
    if not SHA256.match(str(entry['sha256'])):
        out.append('manifest sha256 is not 64 lowercase hex characters')
    elif entry['key'] != key_of(entry['sha256']):
        out.append(f'manifest key {entry["key"]!r} is not {key_of(entry["sha256"])!r}')
    if not isinstance(entry['size'], int) or entry['size'] <= 0:
        out.append('manifest size is not a byte count')
    for i, s in enumerate(entry['sources']):
        out += [f'manifest sources[{i}] lacks {k}' for k in ('publisher', 'url', 'sha256', 'fetched_at', 'size') if k not in s]
    return out


def manifest_entry(election_id, record, raw, sizes) -> dict:
    """The manifest entry for a record's bytes; `sizes` is {source url: bytes fetched}."""
    sha = sha256_bytes(raw)
    blocks = [record['source']] + list(record['sources'])
    return {
        'election': election_id,
        'path': record['path'],
        'key': key_of(sha),
        'sha256': sha,
        'size': len(raw),
        'sources': [{'publisher': b['publisher'], 'url': b['url'], 'sha256': b['sha256'],
                     'fetched_at': b['fetched_at'], 'size': sizes[b['url']]} for b in blocks],
    }


def bytes_problems(raw: bytes, entry) -> list:
    """Why `raw` is not the record a manifest entry names (empty when it is)."""
    out = []
    sha = sha256_bytes(raw)
    if sha != entry['sha256']:
        out.append(f'{entry["path"]}: sha256 {sha} is not the manifest\'s {entry["sha256"]}')
    if len(raw) != entry['size']:
        out.append(f'{entry["path"]}: {len(raw)} bytes, the manifest says {entry["size"]}')
    return out


def record_matches_entry(record, entry) -> list:
    """A record's own path and sources must be the ones its manifest entry names."""
    out = []
    if record.get('path') != entry['path']:
        out.append(f'record path {record.get("path")!r} is not the manifest\'s {entry["path"]!r}')
    blocks = [record.get('source') or {}] + list(record.get('sources') or [])
    named = [(s['publisher'], s['url'], s['sha256'], s['fetched_at']) for s in entry['sources']]
    if [(b.get('publisher'), b.get('url'), b.get('sha256'), b.get('fetched_at')) for b in blocks] != named:
        out.append(f'{entry["path"]}: the record\'s sources are not the manifest\'s')
    return out
