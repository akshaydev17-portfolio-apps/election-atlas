# tools

The repository-wide gates and builders. Run from the repository root (paths
below are relative to it). A country's own harvesters live under
`countries/<CC>/harvest/`; India's are documented in
`countries/IN/harvest/README.md`.

## Setup

- Python dependencies are pinned in `requirements.txt`:
  `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`,
  then run the scripts with `.venv/bin/python`.

## The source registry

`countries/<CC>/sources.json`, one file a country, together form the one
allow-list: each publisher's `id`, `hosts`, `licence`, `licence_url` and
`licence_checked` (and, for a publisher that asks to be credited, the
`attribution` statement and the name shown beside it on a national record), and
per election the official table its harvester reads and each second table it
cross-checks before writing. `harvest/registry.py` reads
every country's file. `harvest/validate.py` passes a source URL whose host is
one of its publisher's hosts or a subdomain of one; `check_provenance.py` drops a
leading `www.` and requires the host to be exactly a registered host. Adding a publisher is an edit there plus a migration that
mirrors it into D1, never an edit to a gate. `python3 -m unittest tools/test_registry.py`
checks the registry's shape and that both gates read it.

## The two gates

- `harvest/validate.py`: the per-record gate every harvester runs before writing,
  and that `backend/d1/ingest.py` and `backend/d1/ingest_national.py` run before any SQL
  is written.
  `python3 harvest/validate.py [--cache DIR] <files or dirs>` exits non-zero and
  lists every record that is not published, names a publisher or host the
  registry does not hold, has a sha256 that does not match the cached source, or
  has synthetic/dummy wording in its metadata. `python3 tools/test_validate_records.py`
  shows it failing on such records. Without `--cache` it checks sha256 against
  `_research/harvest/` when that exists, and prints `sha256 NOT checked` for any
  source that cache does not hold (or when there is no cache); with `--cache`
  every source must be in it.
- `check_provenance.py`: the repository-wide gate CI runs. It fails if anything
  but published data is in `data/`:
  - every `results/**`, `cabinet/**`, `members/**` and `national/**` file must carry `"provenance": "published"`
    and an https source URL on a registered publisher's host
  - no metadata field (`note*`, `source*`, `_note`, `caveat`, `provenance`)
    may say synthetic, dummy, invented, placeholder, fake or mock
  - the four pages (the frontend export's HTML and its `_next/static` chunks) and
    `manifest.json` never say "synthetic"
  - the removed dummy files never come back, by path or by bytes
  - every assembly map under `geo/ac/` is recorded in `geo/ac/coverage.json` with a
    registered boundary publisher (`boundaries` in a country's `sources.json`), an
    https address on that publisher's host, a sha256 and a fetch time, and has the
    bytes and the seats 1 to N the record says; the publishers' words in
    `coverage.json` equal the registry's, a source whose `licence` is
    `owner-held-licence` carries its `published_terms` and `basis`, and every
    assembly result carries the `delimitation` and the seat numbers of the map its
    election was held on
  - with `--db <SQLite copy of D1>`: every fact row is published and names an
    existing source, no other row names a source that does not exist, every source is a registered publisher on one of its https
    hosts with a sha256 and a fetched_at, and D1's own publisher allow-list (the
    `publisher` table) is exactly the registry's publishers, each with the
    registry's country, name, hosts, `licence`, licence_url and licence_checked
  - run: `python3 tools/check_provenance.py data` (add `--db <SQLite copy of D1>` to check D1 too)
  - negative tests: `python3 -m unittest discover -s tools -p 'test_*.py'`
  - CI: `.github/workflows/ci.yml` on every pull request and push to main, and
    `deploy.yml` over the D1 export and D1 itself before every deploy, to pre-prod
    or to the live site

## Tests kept here

- `test_check_provenance.py`: each negative case plants one violation in a clean
  fixture tree (and in a D1 built from the migrations) and asserts the gate fails.
- `test_validate_records.py`: the per-record gate failing on each kind of bad record.
- `test_registry.py`: the registry's shape, and that the gates read it.
- `test_licence_statements.py`: what the repository says on the reuse of Esri
  India's assembly boundary layer is the fixed set of sentences in
  `countries/IN/boundary-licence-statements.json`. The test takes those sentences out
  of ADR 0010, `data/geo/ac/coverage.json`, the layer's entry in `sources.json` and
  every other listed file that names the layer, and fails if one of the words that
  file lists is left. It cannot see a sentence that uses none of those words, a
  test file, or text outside the repository (a pull request, a commit message).
- `test_boundaries_gate.py`: one violation of the assembly-map record at a time
  (an unrecorded map, an unregistered source, a fetch off the publisher's host,
  missing `published_terms`, a result on the wrong map, …), each failing the gate.
- `test_topology.py`: `harvest/topology.py`, which builds the assembly maps: a
  shared border is one arc, a seat in pieces is one seat, a small seat keeps its
  area, no ring is simplified away.
- `test_no_stored_portraits.py`: no portrait files under `data/photos/ls`
  or `data/photos/cabinet`, no `photos` key in `data/availability.json`, no `photo`
  field on any cabinet member, and an integer `mpsno` (and no image field) for every
  2024 Lok Sabha seat.
- `test_politefetch.py`: `harvest/politefetch.py` keeps its rules (the gap, one
  request at a time per host, the retries, the stop after five failed requests,
  the run limit, the one client string, a real host asked only from the caller's own workflow
  on a GitHub runner, and the one host exempt from that). `test_harvest_probe.py`: `harvest/probe.py` sends its
  twelve requests, judges each answer and fails by host and status. Both talk to
  `standin.py`, a server on this machine, and send nothing to a real host.
- `test_harvest_parliament.py`, `test_harvest_publish.py`, `test_harvest_record.py`: the
  Parliament-record Harvester (`harvest/parliament.py`, `publish.py`, `record.py`; the README's
  "The MP documents"). The daily check runs against `mp_standin.py`, a stand-in sansad.in on
  this machine whose member list is made-up members ("Member 1" …) for the atlas map's real
  seats, spelled as sansad.in spelled them on 2026-12-29, with made-up personal fields so a test
  can show none of them reaches a document, a log line or a report. The publish job runs against
  a bucket held in memory and the record job against a stand-in GitHub. Nothing is sent to a
  real host, bucket or repository.
- `test_harvest_passes.py`: the same Harvester's passes, against the same stand-ins, whose
  sansad.in also answers the bills list, the question search and the attendance registers in the
  shapes read on 2026-12-30: what a day calls for (a session pass, a full pass, neither), what a
  pass builds, and what a fault stops (a member list cut short, an HTML page where JSON is
  expected, an empty answer for a register that was published, a question count that falls,
  more than 11 seats failing), through the publish and the alert.
- `test_harvest_log.py`: whole days through those three scripts, with the same stand-ins: no
  measured count, size or seat is in what they print, and the check record and the alert issue
  have them.
- `test_r2s3.py`: `harvest/r2s3.py`, the publish job's client for R2's S3 API. Its signing is
  held to the two worked examples of AWS's Signature Version 4 documentation; the rest, and the
  last class of `test_harvest_publish.py`, talk to `r2_standin.py`, a stand-in for R2's S3 API on
  this machine whose key is limited to one bucket, as the job's is: it works out each request's
  signature again, refuses any other bucket and refuses to write over a name when asked not to.
- `test_harvest_fund.py`, `test_harvest_fund_publish.py`: the fund Harvester
  (`harvest/fund.py`, `sets.py`; the README's "The fund record"), against `fund_standin.py`, a
  stand-in MPLADS portal on this machine with made-up members, works and amounts, then through
  the same publish and record jobs. Nothing is sent to a real host, bucket or repository.
- the pages' own tests live with the frontend (`frontend/lib/*.test.ts`, run with
  `npm --prefix frontend run test:lib`); India's harvester tests live in
  `countries/IN/tests/` and run with
  `python3 -m unittest discover -s countries/IN/tests -p 'test_*.py'`.

## build-availability.py

- writes `data/availability.json`: which optional files exist (by-elections,
  cabinet rosters per tense, assembly cycles per state, Sansad records, MPLADS
  files, the Lok Sabha member record, and which Lok Sabha years have the
  constituency-level or only the state-level result), so the pages show "not
  available yet" instead of probing
- reads years from `manifest.elections.ls.years` and assembly cycles from
  `manifest.elections.ac.cycles`
- run: `python3 tools/build-availability.py`
- verify: `python3 tools/build-availability.py --check` (CI runs this over the
  assembled site, from its copy under `dist/elections/india/tools/`)

## Data file conventions

- each tense of a council of ministers is its own file: `{cycle}.json` is the
  council as it stands, `{cycle}-sworn-in.json` the council as sworn in
- a state council is keyed by the state's assembly cycle, not a Lok Sabha year
- an assembly cycle needs both `results/ac/{S}/{cycle}.json` and
  `{cycle}-detail.json` before the pages draw it
