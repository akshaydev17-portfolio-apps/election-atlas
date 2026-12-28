-- Many countries in one database, without renaming an id India already has and
-- without rebuilding a large table.
--
-- Rebuilt, because SQLite cannot alter a CHECK: source, region, house, document
-- (182 rows when this was written: 80, 37, 9 and 56). Every other table gains
-- columns in place or is new. Row ids stay 48-bit hashes of natural keys
-- (backend/d1/ingest.py), so every India id is what it was and backend/d1/export.py
-- writes the same files, byte for byte (backend/d1/migration_proof.py, run by CI).
--
-- India keeps its ids ('ls', 'vs:IN-UP', party codes as the Election Commission
-- prints them). Another country's ids carry its ISO code: 'GB:commons', 'GB:Lab'.
--
-- How the rebuilds stay honest. D1 enforces foreign keys in every query and
-- migration and runs a migration as one transaction. defer_foreign_keys moves the
-- check to the end of that transaction: dropping a table counts one violation for
-- every row that names it, and each row put back into its replacement settles the
-- rows that name it. So each rebuild holds the old rows aside, drops the table,
-- creates it again under its own name and puts the rows back; if one row anywhere
-- were left naming a row that did not come back, the transaction would fail with
-- "FOREIGN KEY constraint failed" and D1 would roll the whole migration back.
-- Nothing here sets defer_foreign_keys back to off: that discards the violations
-- still outstanding instead of reporting them.

PRAGMA defer_foreign_keys = on;

-- ── countries and publishers: allow-lists that grow are rows, not CHECKs ──────────

CREATE TABLE country (
  code  TEXT PRIMARY KEY CHECK (length(code) = 2 AND code = upper(code)),   -- ISO 3166-1 alpha-2
  name  TEXT NOT NULL,
  -- the country page's address, /elections/<slug>/; never a path of the /elections
  -- page itself (frontend/landing/build.mjs RESERVED)
  slug  TEXT NOT NULL UNIQUE CHECK (slug NOT IN ('page', 'cards', 'img', 'fonts', 'index.json', 'index.html'))
) WITHOUT ROWID;
INSERT INTO country (code, name, slug) VALUES ('IN', 'India', 'india');

-- One row per official publisher: the mirror of countries/<CC>/sources.json, which
-- tools/check_provenance.py --db compares it with, field for field. A publisher
-- enters only by a reviewed migration. `hosts` is the JSON array of the hosts a
-- source URL may be on. `licence` is what the publisher's own terms page said when
-- it was read on `licence_checked`; 'unchecked', with no date, where no terms page
-- was found.
CREATE TABLE publisher (
  id               TEXT PRIMARY KEY,
  country          TEXT NOT NULL REFERENCES country(code),
  name             TEXT NOT NULL,
  hosts            TEXT NOT NULL CHECK (json_valid(hosts) AND json_type(hosts) = 'array'),
  licence          TEXT NOT NULL,
  licence_url      TEXT CHECK (licence_url IS NULL OR licence_url LIKE 'https://%'),
  licence_checked  TEXT
) WITHOUT ROWID;
INSERT INTO publisher (id, country, name, hosts, licence, licence_url, licence_checked) VALUES
  ('eci', 'IN', 'Election Commission of India', '["eci.gov.in","old.eci.gov.in"]',
   'all-rights-reserved', 'https://www.eci.gov.in/terms-and-conditions', '2026-11-07'),
  ('president-secretariat', 'IN', 'President''s Secretariat', '["presidentofindia.gov.in","ramnathkovind.nic.in"]',
   'permission-required-with-attribution', 'https://www.presidentofindia.gov.in/copyright-policy', '2026-11-07'),
  ('pmindia', 'IN', 'Prime Minister''s Office', '["pmindia.gov.in"]',
   'reproduce-free-with-attribution', 'https://www.pmindia.gov.in/en/website-policies/', '2026-11-07'),
  ('pib', 'IN', 'Press Information Bureau', '["pib.gov.in"]', 'unchecked', NULL, NULL),
  ('sansad', 'IN', 'Parliament of India (Sansad)', '["sansad.in"]', 'unchecked', NULL, NULL),
  ('upcmo', 'IN', 'Chief Minister''s Office, Uttar Pradesh', '["upcmo.up.nic.in"]', 'unchecked', NULL, NULL),
  ('mospi-mplads', 'IN', 'MPLADS eSAKSHI portal, Ministry of Statistics and Programme Implementation',
   '["mplads.mospi.gov.in"]', 'unchecked', NULL, NULL);

-- ── source: the publisher CHECK list becomes a foreign key ────────────────────────

-- Dropping a source row, and putting it back, makes SQLite look up every row that
-- names it. contest and region_party_tally name a source in a column no index
-- covers, so each of the 80 rows would scan both tables twice: 2.4 million rows
-- read, half of the free plan's 5 million a day. Two indexes that live only for
-- this rebuild bring the whole migration to 0.4 million rows read, for 13,089 more
-- rows written (measured with D1's own counters on a local copy of the import).
CREATE INDEX contest_by_source_0003 ON contest (source_id);
CREATE INDEX region_party_tally_by_source_0003 ON region_party_tally (source_id);

CREATE TABLE source_before_0003 AS SELECT * FROM source;
DROP TABLE source;
CREATE TABLE source (
  id          INTEGER PRIMARY KEY,
  publisher   TEXT NOT NULL REFERENCES publisher(id),
  url         TEXT NOT NULL CHECK (url LIKE 'https://%'),
  sha256      TEXT NOT NULL CHECK (length(sha256) = 64),
  fetched_at  TEXT NOT NULL,
  supersedes  INTEGER REFERENCES source(id),   -- a later official correction names the source it corrects
  UNIQUE (url, sha256)
);
INSERT INTO source (id, publisher, url, sha256, fetched_at)
  SELECT id, publisher, url, sha256, fetched_at FROM source_before_0003;
DROP TABLE source_before_0003;

DROP INDEX contest_by_source_0003;
DROP INDEX region_party_tally_by_source_0003;

-- ── region: every country's places ────────────────────────────────────────────────

-- ISO 3166-2 codes where ISO has one, and the country's own code for the nation. A
-- place with no ISO code (a list tier's block or circle) is a seat, not a region.
CREATE TABLE region_before_0003 AS SELECT * FROM region;
DROP TABLE region;
CREATE TABLE region (
  code     TEXT PRIMARY KEY,
  country  TEXT NOT NULL REFERENCES country(code),
  name     TEXT NOT NULL,
  kind     TEXT NOT NULL CHECK (kind IN ('nation', 'state', 'ut', 'province', 'prefecture',
             'region', 'territory', 'district', 'constituent-country', 'autonomous-region',
             'federal-district'))
) WITHOUT ROWID;
INSERT INTO region (code, country, name, kind) SELECT code, 'IN', name, kind FROM region_before_0003;
DROP TABLE region_before_0003;

-- ── house: one elected body ───────────────────────────────────────────────────────

-- India keeps 'ls' and 'vs:IN-XX'; another country's house is '<CC>:<body>'.
-- `national` marks the body whose latest result is the country's card on /elections
-- (backend/d1/countries.py).
CREATE TABLE house_before_0003 AS SELECT * FROM house;
DROP TABLE house;
CREATE TABLE house (
  id           TEXT PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('ls', 'vs', 'lower', 'upper', 'unicameral', 'president')),
  region_code  TEXT NOT NULL REFERENCES region(code),
  name         TEXT NOT NULL,
  system       TEXT NOT NULL CHECK (system IN ('fptp', 'irv', 'list-pr', 'parallel', 'mmp', 'two-round',
                 'electoral-college', 'stv')),
  national     INTEGER NOT NULL DEFAULT 0 CHECK (national IN (0, 1))
) WITHOUT ROWID;
INSERT INTO house (id, kind, region_code, name, system, national)
  SELECT id, kind, region_code,
         CASE kind WHEN 'ls' THEN 'Lok Sabha' ELSE 'Vidhan Sabha' END,
         'fptp',
         CASE kind WHEN 'ls' THEN 1 ELSE 0 END
  FROM house_before_0003;
DROP TABLE house_before_0003;

-- ── document: the export families gain one national result file per country ───────

CREATE TABLE document_before_0003 AS SELECT * FROM document;
DROP TABLE document;
CREATE TABLE document (
  path        TEXT PRIMARY KEY,            -- relative to data/, e.g. 'results/ls/pc/2024.json'
  family      TEXT NOT NULL CHECK (family IN
                ('ls-rollup', 'ls-pc', 'ls-detail', 'ls-byel', 'ac', 'ac-detail', 'cabinet', 'national')),
  term_id     INTEGER REFERENCES term(id),
  ministry_id INTEGER REFERENCES ministry(id),
  head        TEXT NOT NULL,
  layout      TEXT NOT NULL,               -- JSON: how the file was serialized (indent, ascii, newline)
  provenance  TEXT NOT NULL DEFAULT 'published' CHECK (provenance = 'published'),
  source_id   INTEGER NOT NULL REFERENCES source(id)
) WITHOUT ROWID;
INSERT INTO document (path, family, term_id, ministry_id, head, layout, provenance, source_id)
  SELECT path, family, term_id, ministry_id, head, layout, provenance, source_id FROM document_before_0003;
DROP TABLE document_before_0003;

-- ── columns added in place: no rebuild, and only party's rows are rewritten ───────

ALTER TABLE term ADD COLUMN held_from TEXT;          -- first polling day, ISO date, when published
ALTER TABLE term ADD COLUMN held_to   TEXT;          -- last polling day (India polls in phases)
-- 'declared' = the official count, not yet certified; a card shows certified results only
ALTER TABLE term ADD COLUMN status TEXT NOT NULL DEFAULT 'certified'
  CHECK (status IN ('certified', 'declared'));
-- members a seat returns: 1 for a single-member constituency; a list district's
-- seats; a US state's electoral votes
ALTER TABLE seat ADD COLUMN magnitude INTEGER NOT NULL DEFAULT 1 CHECK (magnitude >= 1);
ALTER TABLE seat ADD COLUMN tier TEXT NOT NULL DEFAULT 'district'
  CHECK (tier IN ('district', 'list', 'at-large'));
-- A column added with a foreign key must default to NULL, so the country is filled
-- in below and by every later import.
ALTER TABLE party ADD COLUMN country TEXT REFERENCES country(code);
UPDATE party SET country = 'IN';

-- ── new tables ────────────────────────────────────────────────────────────────────

-- Later counts of one contest: a runoff, a two-candidate-preferred count, a full
-- preference distribution. The first count stays in candidacy.
CREATE TABLE contest_round (
  contest_id  INTEGER NOT NULL REFERENCES contest(id),
  round       INTEGER NOT NULL CHECK (round >= 2),
  kind        TEXT NOT NULL CHECK (kind IN ('runoff', 'two-candidate-preferred', 'preference-count')),
  held_on     TEXT,
  provenance  TEXT NOT NULL DEFAULT 'published' CHECK (provenance = 'published'),
  source_id   INTEGER NOT NULL REFERENCES source(id),
  PRIMARY KEY (contest_id, round)
) WITHOUT ROWID;

CREATE TABLE round_tally (
  contest_id  INTEGER NOT NULL,
  round       INTEGER NOT NULL,
  position    INTEGER NOT NULL,
  party_code  TEXT NOT NULL REFERENCES party(code),
  candidate   TEXT NOT NULL DEFAULT '',
  votes       INTEGER NOT NULL,
  PRIMARY KEY (contest_id, round, position),
  FOREIGN KEY (contest_id, round) REFERENCES contest_round(contest_id, round)
) WITHOUT ROWID;

-- Seats a list or party won in a multi-member contest: a list district, or a US
-- state's electors. The published allocation, never recomputed by the atlas.
CREATE TABLE allocation (
  contest_id  INTEGER NOT NULL REFERENCES contest(id),
  party_code  TEXT NOT NULL REFERENCES party(code),
  seats       INTEGER NOT NULL CHECK (seats >= 0),
  provenance  TEXT NOT NULL DEFAULT 'published' CHECK (provenance = 'published'),
  source_id   INTEGER NOT NULL REFERENCES source(id),
  PRIMARY KEY (contest_id, party_code)
) WITHOUT ROWID;

-- Party identity across elections and lists. A party code is what one election's
-- source prints; a party line is the continuing identity a reader follows. Each
-- link says why the code belongs to the line, from when to when, and which
-- published source says so.
CREATE TABLE party_line (
  id       TEXT PRIMARY KEY,                 -- '<CC>:<slug>'
  country  TEXT NOT NULL REFERENCES country(code),
  name     TEXT NOT NULL,
  colour   TEXT
) WITHOUT ROWID;

CREATE TABLE party_link (
  party_code  TEXT NOT NULL REFERENCES party(code),
  line_id     TEXT NOT NULL REFERENCES party_line(id),
  relation    TEXT NOT NULL CHECK (relation IN ('same', 'renamed', 'regional-branch',
                'federated', 'coalition-list', 'merged-into', 'split-from')),
  from_year   INTEGER,
  to_year     INTEGER,
  source_id   INTEGER REFERENCES source(id),
  PRIMARY KEY (party_code, line_id)
) WITHOUT ROWID;

-- The parties a coalition list is made of, in the order its registration prints them.
CREATE TABLE list_member (
  list_code    TEXT NOT NULL REFERENCES party(code),
  member_code  TEXT NOT NULL REFERENCES party(code),
  term_id      INTEGER NOT NULL REFERENCES term(id),
  position     INTEGER NOT NULL,
  source_id    INTEGER NOT NULL REFERENCES source(id),
  PRIMARY KEY (list_code, term_id, position)
) WITHOUT ROWID;

-- A cross-check a harvester ran: which second table it compared and what it found.
-- 'held' means the two disagreed and nothing from that election was imported.
CREATE TABLE cross_check (
  term_id      INTEGER NOT NULL REFERENCES term(id),
  check_name   TEXT NOT NULL,                -- 'seats-by-party', 'candidates', 'electoral-votes'
  primary_id   INTEGER NOT NULL REFERENCES source(id),
  second_id    INTEGER NOT NULL REFERENCES source(id),
  outcome      TEXT NOT NULL CHECK (outcome IN ('match', 'held')),
  detail       TEXT,
  PRIMARY KEY (term_id, check_name)
) WITHOUT ROWID;
