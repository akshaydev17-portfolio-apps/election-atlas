/* The party list against the results: every party that has won a seat has an
   entry of its own, so no winner is drawn in the fallback grey, and parties
   that win seats together can be told apart on one map.
   Run: npm run test:lib (over the exported results, as CI lays them out). */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { aggregateStates, partyMatches } from './national.ts';
import { partyAt } from './parties.ts';
import { dataFiles, readData } from './testData.ts';
import type { PartiesDoc, StateYearDoc } from './types.ts';

const doc = readData<PartiesDoc>('parties.json');
const byCode = new Map(doc.parties.map(p => [p.code, p]));

/* CIE Lab distance between two #RRGGBB colours (the 1976 formula). */
function lab(hex: string): [number, number, number] {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
    .map(u => (u <= 0.04045 ? u / 12.92 : ((u + 0.055) / 1.055) ** 2.4));
  const f = (t: number) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  const x = f((0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047);
  const y = f(0.2126729 * r + 0.7151522 * g + 0.072175 * b);
  const z = f((0.0193339 * r + 0.119192 * g + 0.9503041 * b) / 1.08883);
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}
const deltaE = (p: string, q: string) => Math.hypot(...lab(p).map((v, i) => v - lab(q)[i]));
const APART = 17.5;   // data/parties.json, note_additions

/* Who won, file by file. `together` holds the parties that won seats in one
   state at one election: one assembly election, one state's Lok Sabha seats
   (by-elections of that term included), or one state's row of a Lok Sabha tally. */
type Seat = { p?: string };
type ResultDoc = {
  region?: string;
  constituencies?: Record<string, Seat>;
  regions?: Record<string, { parties?: { code: string; seats?: number }[] }>;
  seats?: { st?: string; general?: Seat; events?: { winner?: Seat | null }[] }[];
};
const winners = new Map<string, string>();          // code -> the first file it wins in
const together = new Map<string, Set<string>>();     // file and state -> the entries those codes are read as
const unlisted = new Set<string>();
const won = (code: string | undefined, file: string, group: string) => {
  if (!code) return;
  if (!winners.has(code)) winners.set(code, file);
  const party = partyAt(doc.parties, code, Number(/(\d{4})\.json$/.exec(file)![1]));
  if (!party) { unlisted.add(`${code} (${file})`); return; }
  const key = `${file} ${group}`;
  together.set(key, (together.get(key) ?? new Set()).add(party.code));
};
const files = dataFiles('results').filter(f => !f.endsWith('-detail.json'));
for (const file of files) {
  const d = readData<ResultDoc>(file);
  for (const [key, seat] of Object.entries(d.constituencies ?? {})) won(seat.p, file, d.region ?? /^[A-Z]+\d+/.exec(key)?.[0] ?? '');
  for (const [region, r] of Object.entries(d.regions ?? {})) for (const p of r.parties ?? []) if (p.seats) won(p.code, file, region);
  for (const s of Array.isArray(d.seats) ? d.seats : []) {
    won(s.general?.p, file, s.st ?? '');
    for (const e of s.events ?? []) won(e.winner?.p, file, s.st ?? '');
  }
}
const sameParty = (a: string, b: string) => (byCode.get(a)?.same_as ?? a) === (byCode.get(b)?.same_as ?? b);

test('the results were read: assembly and Lok Sabha files, and parties that won in them', () => {
  assert.ok(files.some(f => f.startsWith('results/ac/')) && files.some(f => f.startsWith('results/ls/')), 'both kinds of result file');
  assert.ok(winners.size > 100, `${winners.size} parties have won a seat`);
  assert.ok(winners.has('BJP') && winners.has('IND'));
});

test('every party that won a seat has an entry in the party list', () => {
  assert.deepEqual([...unlisted], [], 'add each to data/parties.json with its colour and source, as note_additions describes');
});

test('no party that won a seat is drawn in the fallback grey', () => {
  const grey = [...winners.keys()].filter(code => code !== 'IND' && byCode.has(code))
    .filter(code => deltaE(byCode.get(code)!.colour, doc.fallback.colour) < APART);
  assert.deepEqual(grey, []);
});

test('parties that won seats in one state at one election can be told apart', () => {
  const close = new Set<string>();
  for (const codes of together.values()) {
    const known = [...codes].sort();
    for (const a of known) for (const b of known) {
      if (a < b && !sameParty(a, b) && deltaE(byCode.get(a)!.colour, byCode.get(b)!.colour) < APART) close.add(`${a} ${b}`);
    }
  }
  assert.deepEqual([...close], []);
});

/* The result files print codes, not names, so a code that changed its party shows
   only in who won where and when; the committed files were read for that by hand on
   2026-12-30 and JnP was the one found. The Lok Sabha files of 2009 to 2024 are not
   in this repository and were not read. */
test('one code names two parties, by the election year: JnP, and no other', () => {
  assert.deepEqual(doc.parties.filter(p => p.before).map(p => [p.code, p.before]), [['JnP', { year: 2014, code: 'JP' }]]);
  const look = (year: number) => { const p = partyAt(doc.parties, 'JnP', year)!; return [p.name, p.colour, p.colour_source]; };
  const entry = (code: string) => { const p = byCode.get(code)!; return [p.name, p.colour, p.colour_source]; };
  assert.equal(entry('JP')[0], 'Janata Party');
  assert.equal(entry('JnP')[0], 'Janasena Party');
  for (const year of [1980, 1984, 1991, 2013]) assert.deepEqual(look(year), entry('JP'), String(year));
  for (const year of [2014, 2019, 2024]) assert.deepEqual(look(year), entry('JnP'), String(year));
  assert.equal(partyAt(doc.parties, 'BJP', 1980), byCode.get('BJP'));
  assert.equal(partyAt(doc.parties, 'ZZZ', 1980), undefined);
});

test('the party search finds JnP as the Janata Party before 2014 and as Janasena since', () => {
  for (const year of [1980, 1984, 1991]) {
    const held = aggregateStates(readData<StateYearDoc>(`results/ls/${year}.json`)).national;
    assert.ok(held.has('JnP'), `${year} carries the code`);
    assert.ok(partyMatches('janata party', 'JnP', year, doc.parties) && partyMatches('jnp', 'JnP', year, doc.parties), String(year));
    assert.ok(!partyMatches('janasena', 'JnP', year, doc.parties), String(year));
  }
  for (const year of [2019, 2024]) {
    assert.ok(partyMatches('janasena', 'JnP', year, doc.parties) && !partyMatches('janata', 'JnP', year, doc.parties), String(year));
  }
});

test('a second code of a listed party carries that party\u2019s name and colour', () => {
  const second = doc.parties.filter(p => p.same_as);
  assert.ok(second.length > 0);
  for (const p of second) {
    const first = byCode.get(p.same_as!);
    assert.ok(first && !first.same_as, `${p.code}: same_as names a listed party`);
    assert.deepEqual([p.name, p.colour], [first.name, first.colour], p.code);
  }
});

test('an entry added without aliases says where its colour comes from, or which entry it stands for', () => {
  const added = doc.parties.filter(p => !p.aliases);
  assert.ok(added.length > 100);
  for (const p of added) {
    if (p.same_as) { assert.equal(p.colour_source, undefined, p.code); continue; }
    assert.match(p.colour_source ?? '', /^https:\/\/\S+$/, `${p.code}: the page its colour was read from`);
    assert.ok(p.colour_at_source, `${p.code}: the colour that page gives`);
    // a hex colour at the source is the colour itself unless it had to be moved apart from another
    if (/^#[0-9A-Fa-f]{6}$/.test(p.colour_at_source!)) assert.ok(deltaE(p.colour, p.colour_at_source!) < 25, `${p.code} stays near its source`);
  }
});

test('the list itself: one entry per code, a colour each, and a source for every party', () => {
  assert.equal(byCode.size, doc.parties.length, 'no code twice');
  for (const p of doc.parties) {
    assert.match(p.colour, /^#[0-9A-Fa-f]{6}$/, p.code);
    if (p.code !== 'IND' && p.code !== 'NOTA') assert.match(p.wikipedia_link ?? '', /^https:\/\/en\.wikipedia\.org\/wiki\/\S+$/, p.code);
  }
});
