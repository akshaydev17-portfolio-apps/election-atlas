// The member page names a member only on evidence: the published roster (the
// sitting member and party as the Lok Sabha's member list gives them, or that
// the seat has no sitting member), else the Sansad record, else the
// 2024 winner (said to be the general-election winner), else "not available
// yet" and nobody. The rosters here are made up, in the shape the Harvester
// writes (harvest/parliament.py), for real seats of the map: no real member's
// row is in this file. A seat resolves through the state's own geometry, never
// through how the result file spells it, and an address that names no seat of
// that geometry gets no page of its own: the page says so and lists the seats.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fold, notAvailable, seatFold } from './atlas.ts';
import {
  GOVERNMENT_BILLS, MPLADS_MISSING, MP_MANIFEST, NO_BILLS, RECORD_MISSING, RENAMED_SEATS, ageFrom, answerOf, asRoster, assemblySeats, attendanceLine,
  attendanceModel, billsHeading, billsModel, caveatText, constituencyOf, dataOf, docRef, filterQuestions, filterWorks, findSeat, fmtDate, fundModel,
  noSeatText, noStateText, pageOf, parseQuery, partyCodeFor, questionsModel, readOn, recordKinds, recordModel, recordShown, resolveMember, rosterRef,
  seatHolder, seatKey, seatsHeading, sectionUnavailable, sessionsText, splitReply, stageKey, stageLabel, stateSeats, tile, vacantLine, winnerOf,
  FUND_UNREAD, NO_FUND_RECORD, accountLabel, asFundSeat, committedFundModel, fundEntry, fundRef, openingAccount, sameName,
  type AcTopo, type DetailDoc, type MembersDoc, type MpladsDoc, type ParliamentDoc, type PcTopo, type SeatHolder, type FundAccount, type Work,
} from './mp.ts';
import { readData } from './testData.ts';
import type { Availability, PartiesDoc, RegionsDoc } from './types.ts';

const NOW = new Date(2026, 10, 2);
const avail = readData<Availability>('availability.json');
const upPcs = readData<PcTopo>('geo/ls/IN-UP.json');
const upAcs = readData<AcTopo>('geo/ac/IN-UP.json');
const detail = readData<DetailDoc>('results/ls/detail/2024.json');
const members = readData<MembersDoc>('members/ls/2024.json');
const gorakhpurPar = readData<ParliamentDoc>('parliament/IN-UP/gorakhpur.json');
const gorakhpurMplads = readData<MpladsDoc>('mplads/IN-UP/gorakhpur.json');

/* A seat's fund document in the shape the fund Harvester publishes (harvest/fund.py). Every name and figure is made up. */
const WORKS: Work[] = [
  { id: 11, category: 'Normal/Others', description: 'made-up road', agency: 'MADE UP AGENCY', recommended_amount: 500000, stage: 'Work Completed', recommended_date: '02-Dec-2024' },
  { id: 12, category: 'Normal/Others', description: 'made-up hall', agency: 'MADE UP AGENCY', recommended_amount: 300000, stage: 'Work partially Completed', recommended_date: '03-Dec-2024' },
  { id: 13, category: 'Repair and Renovation', description: 'made-up repair', agency: 'MADE UP AGENCY', recommended_amount: 200000, stage: 'Pending for Sanction', recommended_date: '04-Dec-2024' },
  { id: 14, category: 'Normal/Others', description: 'made-up lamp', agency: 'MADE UP AGENCY', recommended_amount: 100000, stage: 'NA', recommended_date: null },
  { id: 15, category: 'Normal/Others', description: 'made-up well', agency: 'MADE UP AGENCY', recommended_amount: 100000, stage: 'Physical Inspection', recommended_date: '06-Dec-2024' },
  { id: 16, category: 'Normal/Others', description: 'made-up shed', agency: 'MADE UP AGENCY', recommended_amount: 100000, stage: 'Work Completed', recommended_date: '07-Dec-2024' },
];
const ACCOUNT = {
  id: 3000001, name: 'Smt MADE UP MEMBER(17th Lok Sabha)', name_on_works: 'Made Up Member', tenure: { start: '2024-06-04', end: '2029-06-03' },
  tiles: { allocated: 147000000, expenditure: 15400000, recommended: { works: 6, rupees: 1300000 }, sanctioned: { works: 4, rupees: 1000000 },
    completed: { works: 2, rupees: 600000 }, calamity: { count: 0, rupees: 0 } },
  charts: {
    'Development Fund': { 'Allocated Limit': 1300000, 'Available Limit': 145700000 },
    'Location wise Development Work Recommendation': { Rural: 975000, Urban: 325000 },
    'Development Work Recommendation Status': { Unsanctioned: 300000, Completed: 600000, 'On Going': 400000 },
    'Work Category wise Development Work Recommendation': { 'Normal and Others': 1100000, 'Trust or Society | Bar Association': 0, 'Repair and Renovation': 200000 },
  },
  works: WORKS,
};
const fundDoc = (accounts: unknown[], seat = 'S24_64') => ({
  schema: 'mp/v1', kind: 'fund-seat', provenance: 'published',
  source: { publisher: 'mospi-mplads', url: 'https://mplads.mospi.gov.in/rest/PreLoginDashboardData/getMpAndConstCombo', sha256: 'a'.repeat(64),
    fetched_at: '2027-01-02T20:43:00Z', request: { method: 'POST', body: '{"const_combo":"1,2,"}' } },
  sources: [], data: { seat, state: 'IN-UP', loksabha: 18, term: '18th Lok Sabha', accounts, empty: [] },
});
const account = asFundSeat(fundDoc([ACCOUNT]), 'S24_64')!.accounts[0] as FundAccount;

const regions = readData<RegionsDoc>('regions.json').regions;
const pcsOf = (state: string) => readData<PcTopo>(`geo/ls/${state}.json`);
const acStates = Object.keys(readData<{ checked: Record<string, unknown> }>('geo/ac/coverage.json').checked);

function memberFor(S: string, C: string, pcs: PcTopo, results: DetailDoc | null = detail, par: ParliamentDoc | null = null) {
  const seat = findSeat(pcs, S, C);
  assert.ok(seat, `${S} ${C}`);
  return resolveMember({
    par, seat, winner: winnerOf(results, seat.unique_id),
    lsMember: members.members?.[seat.unique_id] ?? null, regionName: 'Uttar Pradesh', now: NOW,
  });
}

test('the bare address is Gorakhpur, Uttar Pradesh; a state with no seat names no seat', () => {
  assert.deepEqual(parseQuery(''), { S: 'IN-UP', C: 'gorakhpur', text: '' });
  assert.deepEqual(parseQuery('?s=IN-WB'), { S: 'IN-WB', C: '', text: '' });
  assert.deepEqual(parseQuery('?c=aligarh'), { S: 'IN-UP', C: 'aligarh', text: 'aligarh' });
});

test('the seat in the address is folded into a key, and kept as written for the page to quote', () => {
  assert.deepEqual(parseQuery('?s=in-pb&c=Bathinda'), { S: 'IN-PB', C: 'bathinda', text: 'Bathinda' });
  assert.deepEqual(parseQuery('?s=IN-WB&c=Cooch%20Behar'), { S: 'IN-WB', C: 'coochbehar', text: 'Cooch Behar' });
  assert.deepEqual(parseQuery('?s=IN-UP&c=Bansgaon+(SC)'), { S: 'IN-UP', C: 'bansgaon', text: 'Bansgaon (SC)' });
  // text no key can be made of still reads as a name that was asked for
  assert.deepEqual(parseQuery('?s=IN-WB&c=%E0%A4%95'), { S: 'IN-WB', C: '', text: 'क' });
});

test('the seat key folds the way the state page links: no (SC), no trailing state abbreviation', () => {
  assert.equal(fold('Bansgaon (SC)'), 'bansgaon');
  assert.equal(seatFold('Pratapgarhup', 'IN-UP'), 'pratapgarh');
  assert.equal(seatFold('Gorakhpur', 'IN-UP'), 'gorakhpur');
});

test('a seat resolves through the state geometry, then joins the result by unique_id', () => {
  const seat = findSeat(upPcs, 'IN-UP', 'gorakhpur');
  assert.ok(seat);
  assert.equal(seat.ls_seat_name, 'Gorakhpur');
  const w = winnerOf(detail, seat.unique_id);
  assert.ok(w);
  assert.equal(w.p, 'BJP');
  // The winner is the top vote-getter of that seat, not of any other.
  const top = Math.max(...detail.constituencies[seat.unique_id].c.map(c => c.v));
  assert.equal(w.v, top);
});

test('every Uttar Pradesh seat the state page can link to resolves to a seat with a 2024 winner', () => {
  const geoms = upPcs.objects?.pcs?.geometries ?? [];
  assert.equal(geoms.length, 80);
  for (const g of geoms) {
    const key = seatFold(g.properties!.ls_seat_name, 'IN-UP');
    const seat = findSeat(upPcs, 'IN-UP', key);
    assert.equal(seat?.unique_id, g.properties!.unique_id, key);
    assert.ok(winnerOf(detail, seat!.unique_id), key);
  }
});

test('an unknown seat key resolves to nothing; there is no winner to show', () => {
  assert.equal(findSeat(upPcs, 'IN-UP', 'nowhere'), null);
  assert.equal(findSeat(upPcs, 'IN-UP', ''), null);
  assert.equal(findSeat(null, 'IN-UP', 'gorakhpur'), null);
  assert.equal(winnerOf(detail, ''), null);
  assert.equal(winnerOf(null, 'S24_64'), null);
});

// The state page links each seat of geo/ls/{state}.json by seatKey, and the MP
// page resolves that key through the same file: every one of the 543 must come
// back as the seat it was made from, in every state and territory.
test('all 543 seats of the 36 Lok Sabha maps resolve from the key the state page links them by', () => {
  assert.equal(regions.length, 36);
  let seats = 0;
  for (const { code } of regions) {
    const pcs = pcsOf(code);
    const list = stateSeats(pcs, code);
    assert.equal(new Set(list.map(s => s.key)).size, list.length, `${code}: two seats share a key`);
    for (const s of list) {
      assert.match(s.key, /^[a-z0-9]+$/, `${code} ${s.name}`);
      const seat = findSeat(pcs, code, s.key);
      assert.equal(seat?.unique_id, s.uid, `${code} ${s.name}`);
      assert.equal(seatKey(seat!, code), s.key);
      // however the address spells it: as the map does, or in capitals
      assert.equal(findSeat(pcs, code, parseQuery(`?s=${code}&c=${encodeURIComponent(s.name)}`).C)?.unique_id, s.uid, s.name);
      assert.equal(findSeat(pcs, code, parseQuery(`?s=${code}&c=${encodeURIComponent(s.name.toUpperCase())}`).C)?.unique_id, s.uid, s.name);
    }
    seats += list.length;
  }
  assert.equal(seats, 543);
  assert.equal(stateSeats(pcsOf('IN-WB'), 'IN-WB').length, 42);
  assert.deepEqual(stateSeats(pcsOf('IN-PB'), 'IN-PB').slice(0, 3).map(s => s.name), ['Amritsar', 'Anandpur Sahib', 'Bathinda']);
  assert.deepEqual(stateSeats(null, 'IN-UP'), []);
});

test('a name the map spells another way names no seat, and the page says which name and which state', () => {
  const wb = pcsOf('IN-WB');
  assert.equal(findSeat(wb, 'IN-WB', 'krishnagar'), null);
  assert.equal(findSeat(wb, 'IN-WB', 'krishnanagar')?.unique_id, 'S25_12');
  assert.equal(findSeat(pcsOf('IN-MH'), 'IN-MH', 'ahmednagar')?.ls_seat_name, 'Ahmednagar');
  assert.equal(noSeatText('krishnagar', 'West Bengal'), 'There is no Lok Sabha seat called “krishnagar” in West Bengal.');
  assert.equal(noSeatText('', 'West Bengal'), 'This address names no Lok Sabha seat in West Bengal.');
  assert.equal(noSeatText('x'.repeat(200), 'Goa'), `There is no Lok Sabha seat called “${'x'.repeat(60)}…” in Goa.`);
  assert.equal(noStateText('IN-XX'), 'There is no state or union territory with the code “IN-XX” in the atlas.');
  assert.equal(seatsHeading('West Bengal', 42), 'West Bengal has 42 Lok Sabha seats');
  assert.equal(seatsHeading('Sikkim', 1), 'Sikkim has 1 Lok Sabha seat');
});

test('a seat\'s fund and Lok Sabha files are named by the key the map gives the seat', () => {
  for (const kind of ['mplads', 'parliament'] as const) {
    for (const [state, keys] of Object.entries(avail[kind] ?? {})) {
      const pcs = pcsOf(state);
      for (const key of keys) assert.ok(findSeat(pcs, state, key), `${kind}/${state}/${key}.json is no seat of the ${state} map`);
    }
  }
  // Bathinda, which the fund portal spells BHATINDA
  assert.ok(avail.mplads?.['IN-PB']?.includes('bathinda'));
  assert.deepEqual(avail.parliament?.['IN-PB'], ['bathinda']);
});

/* The seat an address opens: the page reads its query, then looks the key up in the state's map. */
const seatAt = (search: string) => {
  const { S, C } = parseQuery(search);
  return findSeat(pcsOf(S), S, C);
};

test('an address the atlas gave a seat before its files were renamed still opens that seat', () => {
  // Bathinda's fund and Lok Sabha files were named by the fund portal's spelling
  assert.deepEqual(parseQuery('?s=IN-PB&c=bhatinda'), { S: 'IN-PB', C: 'bathinda', text: 'bhatinda' });
  assert.deepEqual(parseQuery('?s=in-pb&c=BHATINDA'), { S: 'IN-PB', C: 'bathinda', text: 'BHATINDA' });
  assert.equal(seatAt('?s=IN-PB&c=bhatinda')?.unique_id, 'S19_11');
  assert.ok(avail.mplads?.['IN-PB']?.includes(parseQuery('?s=IN-PB&c=bhatinda').C), 'its fund file is found under the key the address now gives');
  // the old name is that one state's: elsewhere it is a seat nobody has
  assert.equal(parseQuery('?s=IN-UP&c=bhatinda').C, 'bhatinda');
  assert.equal(seatAt('?s=IN-UP&c=bhatinda'), null);
  // and nothing is matched by likeness: one letter off the old name is no seat
  assert.equal(seatAt('?s=IN-PB&c=bhatindaa'), null);
  assert.equal(seatAt('?s=IN-PB&c=batinda'), null);

  // the list holds renamed addresses only: each names a seat of the map, from a key that is no seat itself
  for (const { state, from, to } of RENAMED_SEATS) {
    const pcs = pcsOf(state);
    assert.match(from, /^[a-z0-9]+$/);
    assert.equal(findSeat(pcs, state, from), null, `${state} ${from} is a seat's own key`);
    assert.equal(seatKey(findSeat(pcs, state, to)!, state), to, `${state} ${to} is no seat`);
  }
  assert.equal(new Set(RENAMED_SEATS.map(r => `${r.state} ${r.from}`)).size, RENAMED_SEATS.length);
});

/* Before every seat was a link, a state page linked the seats of its fund
   directory, by the directory's own keys (data/mplads/{state}/index.json). Those
   are the MP addresses that were in use; each must still open a seat. */
test('every address the fund directories gave a seat still opens that seat', () => {
  type Index = { mps: { constituency_key: string; constituency: string }[] };
  let addresses = 0;
  for (const state of Object.keys(avail.mplads ?? {})) {
    for (const mp of readData<Index>(`mplads/${state}/index.json`).mps) {
      const seat = seatAt(`?s=${state}&c=${mp.constituency_key}`);
      assert.ok(seat, `${state} ${mp.constituency_key} (${mp.constituency}) opens no seat`);
      assert.ok(avail.mplads?.[state]?.includes(seatKey(seat, state)), `${state} ${mp.constituency_key}: no fund file under the seat's key`);
      addresses++;
    }
  }
  assert.ok(addresses >= 82, `${addresses} addresses read from the fund directories`);
  assert.equal(seatAt('?s=IN-PB&c=bhatinda')?.ls_seat_name, 'Bathinda');
});

test('with the Sansad record the page names the sitting member and their age', () => {
  const m = memberFor('IN-UP', 'gorakhpur', upPcs, detail, gorakhpurPar);
  assert.equal(m.evidence, 'record');
  assert.equal(m.displayName, 'Ravindra Shukla Alias Ravi Kishan');
  assert.equal(m.roleLine, 'MP · Lok Sabha · Age 57');
  assert.equal(m.mpsno, '5144');
  assert.equal(m.profileURL, 'https://sansad.in/ls/members/biography/5144?locale=en');
  assert.equal(m.stateName, 'Uttar Pradesh');
});

test('without a roster the page says who won the seat at the 2024 general election', () => {
  const m = memberFor('IN-UP', 'aligarh', upPcs);
  assert.equal(m.stateName, 'Uttar Pradesh');
  assert.equal(m.evidence, 'winner');
  assert.equal(m.roleLine, 'Won the seat · 2024 general election');
  assert.ok(m.name);
  assert.equal(m.constituency, 'Aligarh');
  // The Sansad member number comes from the same seat's entry in the members file.
  const key = findSeat(upPcs, 'IN-UP', 'aligarh')!.unique_id;
  assert.equal(m.mpsno, String(members.members![key].mpsno));
});

test('the seat is named by its Lok Sabha record, else by the map; never by the address', () => {
  const seat = findSeat(upPcs, 'IN-UP', 'gorakhpur')!;
  assert.equal(constituencyOf(null, seat), 'Gorakhpur');
  assert.equal(constituencyOf({ profile: { constituency: 'Gorakhpur (as recorded)' } }, seat), 'Gorakhpur (as recorded)');
  assert.equal(memberFor('IN-UP', 'gorakhpur', upPcs).constituency, 'Gorakhpur');
});

test('with neither roster nor result the page names nobody and says the result is not available yet', () => {
  const m = memberFor('IN-UP', 'aligarh', upPcs, null);
  assert.equal(m.evidence, 'none');
  assert.equal(m.name, '');
  assert.equal(m.party, '');
  assert.equal(m.nameLine, 'Result not available yet');
  assert.equal(m.roleLine, 'Member of Parliament · Lok Sabha');
  assert.equal(m.constituency, 'Aligarh');
  const noNumber = resolveMember({
    par: null, seat: findSeat(upPcs, 'IN-UP', 'aligarh')!, winner: null, lsMember: null, regionName: 'Uttar Pradesh', now: NOW,
  });
  assert.equal(noNumber.mpsno, '');
  assert.equal(noNumber.profileURL, 'https://sansad.in/ls/members');
});

/* ── the roster ───────────────────────────────────────────────────────── */
const parties = readData<PartiesDoc>('parties.json').parties;
const ROSTER_KEY = 'data/mp/v1/roster.0123456789ab.json';
const manifestOf = (roster: unknown) => ({ schema: 'mp/v1', published_at: '2026-12-30T21:20:00Z', documents: { roster }, held: {} });
const rosterOf = (seats: Record<string, unknown>) => ({
  schema: 'mp/v1', kind: 'roster', provenance: 'published',
  source: { publisher: 'sansad', url: 'https://sansad.in/api_ls/member?lang=en&loksabha=18&page=1&size=600', sha256: 'a'.repeat(64), fetched_at: '2026-12-30T21:17:05Z' },
  data: { loksabha: 18, seats },
});
const GORAKHPUR = 'S24_64';
const sits = (name: string, short: string, party: string, mpsno = 9001): SeatHolder => ({ sitting: { mpsno, name, party: { short, name: party } }, others: [] });
function rostered(S: string, C: string, holder: SeatHolder | null, results: DetailDoc | null = detail, par: ParliamentDoc | null = null) {
  const seat = findSeat(pcsOf(S), S, C);
  assert.ok(seat, `${S} ${C}`);
  return resolveMember({
    par, seat, winner: winnerOf(results, seat.unique_id), lsMember: members.members?.[seat.unique_id] ?? null,
    regionName: 'the state', now: NOW, holder, listFetchedAt: '2026-12-30T21:17:05Z', parties,
  });
}

test('the manifest names the roster by its path under the atlas root, and anything else names none', () => {
  assert.equal(MP_MANIFEST, 'mp/v1/manifest.json');
  assert.deepEqual(rosterRef(manifestOf({ key: ROSTER_KEY, fetched_at: '2026-12-30T21:17:05Z', sha256: 'b'.repeat(64) })),
    { key: ROSTER_KEY, fetchedAt: '2026-12-30T21:17:05Z' });
  assert.deepEqual(rosterRef(manifestOf({ key: ROSTER_KEY })), { key: ROSTER_KEY, fetchedAt: '' });
  const refused = [
    'https://example.org/roster.0123456789ab.json', '//example.org/data/mp/v1/roster.0123456789ab.json', '/data/mp/v1/roster.0123456789ab.json',
    'data/mp/v1/../../state-legislation/roster.0123456789ab.json', 'data/mp/v1/seats.0123456789ab.json', 'data/mp/v1/roster.json',
    'data/mp/v1/roster.0123456789AB.json', 'data/mp/v2/roster.0123456789ab.json', `${ROSTER_KEY}?x=1`, '', 7, null,
  ];
  for (const key of refused) assert.equal(rosterRef(manifestOf({ key })), null, String(key));
  for (const manifest of [null, undefined, '', [], {}, { schema: 'mp/v1' }, { schema: 'mp/v1', documents: {} }, { schema: 'mp/v1', documents: { roster: null } },
    { ...manifestOf({ key: ROSTER_KEY }), schema: 'mp/v2' }, { documents: { roster: { key: ROSTER_KEY } } }]) {
    assert.equal(rosterRef(manifest), null, JSON.stringify(manifest));
  }
});

test('a document is a roster only in the shape the Harvester writes, and a seat\'s entry is read whole or not at all', () => {
  const roster = asRoster(rosterOf({
    [GORAKHPUR]: sits('Member One', 'BJP', 'Bharatiya Janata Party'),
    S15_1: { sitting: null, others: [{ mpsno: 9002, name: 'Member Two', status: 'Died' }] },
    S24_1: { sitting: { mpsno: 9003, name: 'Member Three' }, others: [] },                                   // no party
    S24_2: { sitting: { mpsno: '9004', name: 'Member Four', party: { short: 'X', name: 'Party X' } }, others: [] },   // a number as text
    S24_3: { sitting: null, others: [{ mpsno: 9005, name: 'Member Five' }] },                                // no status
    S24_4: { sitting: { mpsno: 9006, name: '  ', party: { short: 'X', name: 'Party X' } }, others: [] },      // no name
    S24_5: { sitting: null },                                                                                // no list of others
    S24_6: 'Member Six',
    S24_7: { sitting: { mpsno: 9007, name: 'Member Seven', party: { short: 'X', name: null } }, others: [] },   // a party name that is not text
  }));
  assert.ok(roster);
  assert.deepEqual(seatHolder(roster, GORAKHPUR), sits('Member One', 'BJP', 'Bharatiya Janata Party'));
  assert.deepEqual(seatHolder(roster, 'S15_1'), { sitting: null, others: [{ mpsno: 9002, name: 'Member Two', status: 'Died' }] });
  for (const uid of ['S24_1', 'S24_2', 'S24_3', 'S24_4', 'S24_5', 'S24_6', 'S24_7', 'S99_9', 'constructor', '__proto__']) assert.equal(seatHolder(roster, uid), null, uid);
  assert.equal(seatHolder(null, GORAKHPUR), null);
  const good = rosterOf({});
  for (const doc of [null, 'x', [], {}, { ...good, kind: 'seats' }, { ...good, schema: 'mp/v2' }, { ...good, provenance: 'draft' }, { ...good, data: null },
    { ...good, data: { seats: [] } }, { ...good, data: {} }]) {
    assert.equal(asRoster(doc), null, JSON.stringify(doc));
  }
});

test('with a roster the page names the sitting member and party as the Lok Sabha\'s member list gives them', () => {
  const m = rostered('IN-UP', 'aligarh', sits('Member One', 'Made Up (X)', 'Made Up Party (X)', 9001));
  assert.equal(m.evidence, 'roster');
  assert.equal(m.nameLine, 'Member One');                 // the list's own text, character for character
  assert.equal(m.name, 'Member One');
  assert.equal(m.partyLabel, 'Made Up Party (X)');        // the list's full name, never a bare code
  assert.equal(m.party, '', 'no entry of the atlas is this party: no colour of another party, and no symbol');
  assert.equal(m.roleLine, 'Sitting member · Lok Sabha');
  assert.equal(m.mpsno, '9001');
  assert.equal(m.profileURL, 'https://sansad.in/ls/members/biography/9001?locale=en');
  assert.equal(m.listLine, 'Member and party, per the Lok Sabha’s member list, read 31 Dec 2026');
  assert.equal(m.constituency, 'Aligarh');
});

test('a sitting member whose party the list leaves blank is still named, with no party and not as the 2024 winner', () => {
  const party = { short: '', name: '' };
  const roster = asRoster(rosterOf({ S24_15: { sitting: { mpsno: 9001, name: 'Member One', party }, others: [] } }));
  const holder = seatHolder(roster, 'S24_15');
  assert.deepEqual(holder, { sitting: { mpsno: 9001, name: 'Member One', party }, others: [] });
  const m = rostered('IN-UP', 'aligarh', holder);
  assert.deepEqual([m.evidence, m.nameLine, m.mpsno], ['roster', 'Member One', '9001']);
  assert.deepEqual([m.party, m.partyLabel], ['', ''], 'no party, and not the 2024 winner\'s');
});

test('a sitting member whose party has only a short name in the list is shown with that, and a full name is always shown before it', () => {
  const read = (short: string, name: string) => {
    const party = { short, name };
    const roster = asRoster(rosterOf({ S24_15: { sitting: { mpsno: 9001, name: 'Member One', party }, others: [] } }));
    const m = rostered('IN-UP', 'aligarh', seatHolder(roster, 'S24_15'));
    return [m.nameLine, m.partyLabel, m.party];
  };
  assert.deepEqual(read('MUP', ''), ['Member One', 'MUP', '']);
  assert.deepEqual(read('BJP', ''), ['Member One', 'BJP', ''], 'no symbol on the short name alone');
  assert.deepEqual(read('MUP', 'Made Up Party'), ['Member One', 'Made Up Party', '']);
  assert.deepEqual(read('', 'Made Up Party'), ['Member One', 'Made Up Party', '']);
});

test('the list\'s name is shown as it is: no case changed, no word dropped', () => {
  for (const name of ['D K Member', 'Dr. Member McName', 'MEMBER O’Name', 'Shri Member']) {
    assert.equal(rostered('IN-UP', 'aligarh', sits(name, 'X', 'Party X')).nameLine, name);
  }
});

test('the roster decides who is named, not the 2024 result and not the members file', () => {
  const winner = winnerOf(detail, findSeat(upPcs, 'IN-UP', 'aligarh')!.unique_id)!;
  const before = memberFor('IN-UP', 'aligarh', upPcs);
  const m = rostered('IN-UP', 'aligarh', sits('Member One', 'X', 'Party X', 9001));
  assert.notEqual(m.nameLine, before.nameLine);
  assert.notEqual(m.mpsno, before.mpsno, 'the member number is the roster\'s, not the 2024 winner\'s');
  // the 2024 result stays, as a line of its own that says what it is
  assert.equal(m.result2024, `2024 general election: won by ${before.displayName} (${parties.find(p => p.code === winner.p)?.name ?? winner.p})`);
  assert.match(m.result2024, /^2024 general election: won by \S/);
  assert.notEqual(m.roleLine, 'Won the seat · 2024 general election');
});

test('a seat with no 2024 result in the data still names its sitting member, and shows no 2024 line', () => {
  const m = rostered('IN-GJ', 'surat', sits('Member One', 'X', 'Party X'));
  assert.equal(winnerOf(detail, findSeat(pcsOf('IN-GJ'), 'IN-GJ', 'surat')!.unique_id), null, 'Surat was returned unopposed: the data holds no poll');
  assert.equal(m.nameLine, 'Member One');
  assert.equal(m.partyLabel, 'Party X');
  assert.equal(m.result2024, '');
});

test('a seat with no sitting member says so, and names the member the list still has with the list\'s own word', () => {
  const died = rostered('IN-ML', 'shillong', { sitting: null, others: [{ mpsno: 9002, name: 'Member Two', status: 'Died' }] });
  assert.equal(died.evidence, 'vacant');
  assert.equal(died.nameLine, 'No sitting member');
  assert.equal(died.roleLine, 'Last member: Member Two (died), per the Lok Sabha’s member list.');
  assert.deepEqual([died.name, died.party, died.partyLabel, died.mpsno], ['', '', '', ''], 'no monogram, no party and no profile of a member who does not sit');
  assert.equal(died.profileURL, 'https://sansad.in/ls/members');
  assert.equal(died.listLine, 'The list was read on 31 Dec 2026');
  assert.match(died.result2024, /^2024 general election: won by /);
  assert.equal(rostered('IN-JK', 'srinagar', { sitting: null, others: [{ mpsno: 9003, name: 'Member Three', status: 'Resigned' }] }).roleLine,
    'Last member: Member Three (resigned), per the Lok Sabha’s member list.');
});

test('with more than one former member and nobody sitting, all are named: the list gives no dates to say who was last', () => {
  const others = [{ mpsno: 9002, name: 'Member Two', status: 'Died' }, { mpsno: 9007, name: 'Member Seven', status: 'Resigned' }];
  assert.equal(vacantLine(others), 'Former members: Member Two (died), Member Seven (resigned), per the Lok Sabha’s member list.');
  assert.equal(vacantLine([]), 'Per the Lok Sabha’s member list.');
});

test('after a by-election the header is the new sitting member\'s, whoever the list still has beside them', () => {
  const m = rostered('IN-KL', 'wayanad', { sitting: { mpsno: 9010, name: 'Member Ten', party: { short: 'X', name: 'Party X' } },
    others: [{ mpsno: 9009, name: 'Member Nine', status: 'Resigned' }] });
  assert.equal(m.evidence, 'roster');
  assert.equal(m.nameLine, 'Member Ten');
  assert.equal(m.mpsno, '9010');
  assert.doesNotMatch(m.roleLine + m.listLine, /Member Nine/);
});

test('a party gets the atlas\'s colour and symbol only when the list\'s short name is its code and the full names are the same words', () => {
  const bjp = parties.find(p => p.code === 'BJP')!;
  assert.equal(partyCodeFor({ short: 'BJP', name: bjp.name }, parties), 'BJP');
  assert.equal(partyCodeFor({ short: 'BJP', name: bjp.name.toUpperCase() }, parties), 'BJP');
  assert.equal(partyCodeFor({ short: 'BJP', name: 'Another Party Altogether' }, parties), '', 'the same letters, another party');
  assert.equal(partyCodeFor({ short: 'bjp', name: bjp.name }, parties), '', 'letter for letter');
  assert.equal(partyCodeFor({ short: 'Ind.', name: 'Independent' }, parties), '');
  assert.equal(partyCodeFor({ short: '', name: '' }, parties), '');
  const m = rostered('IN-UP', 'aligarh', sits('Member One', 'BJP', bjp.name));
  assert.deepEqual([m.party, m.partyLabel], ['BJP', bjp.name]);
});

test('the Sansad record\'s age is shown only for the member the record is of', () => {
  const same = rostered('IN-UP', 'gorakhpur', sits('Member One', 'X', 'Party X', Number(gorakhpurPar.mpsno)), detail, gorakhpurPar);
  assert.match(same.roleLine, /^MP · Lok Sabha · Age \d+$/);
  assert.equal(same.nameLine, 'Member One', 'and still the roster names them');
  const other = rostered('IN-UP', 'gorakhpur', sits('Member One', 'X', 'Party X', 9001), detail, gorakhpurPar);
  assert.equal(other.roleLine, 'Sitting member · Lok Sabha', 'another member number: the record is not this member\'s');
});

test('with no roster the page names the 2024 winner, said to be so', () => {
  const seat = findSeat(upPcs, 'IN-UP', 'aligarh')!;
  const args = { par: null, seat, winner: winnerOf(detail, seat.unique_id), lsMember: members.members?.[seat.unique_id] ?? null, regionName: 'Uttar Pradesh', now: NOW };
  const before = resolveMember(args);
  assert.deepEqual(resolveMember({ ...args, holder: null, listFetchedAt: '', parties: [] }), before);
  assert.equal(before.evidence, 'winner');
  assert.equal(before.roleLine, 'Won the seat · 2024 general election');
  assert.deepEqual([before.listLine, before.result2024], ['', '']);
  // the party label is the atlas's name for the winner's code, or the bare code when it has none: as before the roster
  const named = resolveMember({ ...args, parties });
  assert.equal(named.partyLabel, parties.find(p => p.code === named.party)?.name ?? named.party);
  assert.equal(resolveMember({ ...args, parties: [] }).partyLabel, before.party);
  assert.equal(memberFor('IN-UP', 'gorakhpur', upPcs).evidence, 'winner');
  assert.equal(memberFor('IN-UP', 'gorakhpur', upPcs, detail, gorakhpurPar).evidence, 'record');
});

test('the day a list was read is the day in India, and a time that cannot be read is no day', () => {
  assert.equal(readOn('2026-12-30T21:17:05Z'), '31 Dec 2026');       // 02:47 the next morning in India
  assert.equal(readOn('2026-12-30T10:00:00Z'), '30 Dec 2026');
  assert.equal(readOn(''), '');
  assert.equal(readOn('yesterday'), '');
  const m = resolveMember({ par: null, seat: findSeat(upPcs, 'IN-UP', 'aligarh')!, winner: null, lsMember: null, regionName: 'Uttar Pradesh', now: NOW,
    holder: sits('Member One', 'X', 'Party X') });
  assert.equal(m.listLine, 'Member and party, per the Lok Sabha’s member list');
});

test('age counts a birthday only once it has passed', () => {
  assert.equal(ageFrom('17-Jul-1969', new Date(2026, 6, 16)), 56);
  assert.equal(ageFrom('17-Jul-1969', new Date(2026, 6, 17)), 57);
  assert.equal(ageFrom('', NOW), '');
});

test('the caveat always credits the ECI for the result, then only the sources the page actually used', () => {
  const eci = 'Result: Election Commission of India statistical reports. ';
  assert.equal(caveatText(false, false),
    eci + 'Where a section says “not available yet”, that data has not been added.');
  assert.equal(caveatText('published', true),
    eci + 'Figures from official sources: the Lok Sabha’s questions, attendance registers and bills (sansad.in) and MPLADS (eSAKSHI portal). ' +
    'Every question and bill links to its official document on sansad.in. Where a section says “not available yet”, that data has not been added.');
  assert.equal(caveatText(false, true),
    eci + 'Figures from official sources: MPLADS (eSAKSHI portal). Where a section says “not available yet”, that data has not been added.');
  assert.match(caveatText(true, false), /Figures from official sources: the Lok Sabha record \(sansad\.in\)\. Every question and bill links to its official document\. /);
  assert.match(caveatText('published', false), /^Result: Election Commission of India statistical reports\. Figures from official sources: the Lok Sabha’s questions, attendance registers and bills \(sansad\.in\)\. Every question and bill/);
  // with a roster the page says whose word the member and party are
  assert.equal(caveatText(false, false, true),
    eci + 'Sitting member and party: the Lok Sabha’s member list (sansad.in). Where a section says “not available yet”, that data has not been added.');
  assert.equal(caveatText(false, false, false), caveatText(false, false));
});

test('a missing section says "not available yet" and carries no figure', () => {
  assert.equal(MPLADS_MISSING, notAvailable('this seat’s MPLADS record', 'the eSAKSHI MPLADS portal'));
  assert.equal(RECORD_MISSING, notAvailable('this member’s Sansad record', 'the Lok Sabha Secretariat (sansad.in)'));
  assert.doesNotMatch(MPLADS_MISSING + RECORD_MISSING + NO_FUND_RECORD + FUND_UNREAD, /\d/);
  assert.equal(NO_FUND_RECORD, 'No fund record on the portal for this term.');
  assert.match(FUND_UNREAD, /could not be read right now/);
});

test('optional files are fetched only for the seats availability.json lists', () => {
  assert.deepEqual(avail.parliament?.['IN-UP'], ['gorakhpur']);
  assert.equal(avail.parliament?.['IN-UP']?.includes('aligarh'), false);
  assert.ok(avail.mplads?.['IN-UP']?.includes('aligarh'));
  assert.equal(avail.mplads?.['IN-UP']?.includes('no-such-seat'), false);
});

/* ── the committed fund record: shown where none is published ─────────── */
test('MPLADS tiles: a count only when the tile has one; the crore string is last', () => {
  assert.deepEqual(tile(gorakhpurMplads, 'Works Recommended'), { count: '107', rupees: 101886258.78, crore: '10.19 Crore' });
  assert.deepEqual(tile(gorakhpurMplads, 'Allocated Limit for Hon\'ble MPs'), { count: null, rupees: 147000000, crore: '14.70 Crore' });
  assert.deepEqual(tile({}, 'Works Recommended'), { count: null, rupees: null, crore: '' });
});

test('the committed MPLADS record: the pipeline, the gauges and the bars as shares of the total recommended', () => {
  const f = committedFundModel(gorakhpurMplads);
  assert.deepEqual(f.steps.map(s => [s.k, s.v]), [
    ['Allocated limit', '14.70 Crore'], ['Recommended', '107'], ['Sanctioned', '9'], ['Completed', '0'], ['Expenditure', '1.54 Crore'],
  ]);
  assert.equal(f.gauges[0].pct.toFixed(1), '10.5');
  assert.equal(f.gauges[1].pct, 0);
  assert.equal(f.gauges[1].sub, '0 of 107');
  const loc = f.panels[0].rows;
  assert.equal(Math.round(loc[0].pct + loc[1].pct), 100);
  assert.equal(f.panels[2].rows[0].pct, 100);
  assert.equal(f.panels[1].rows[2].pct, 0);
  // Without a total recommended, no bar is drawn rather than a guessed one.
  assert.ok(committedFundModel({ charts: gorakhpurMplads.charts }).panels.every(p => p.rows.every(r => r.pct === 0)));
});

/* ── the fund record: manifest, then index, then the seat's document ──── */
const FUND_INDEX_KEY = 'data/mp/v1/fund.0123456789ab.json';
const SEAT_DOC_KEY = 'data/mp/v1/fund/S24_64.ba9876543210.json';
const fundIndex = (seats: Record<string, unknown>) => ({ schema: 'mp/v1', kind: 'fund', provenance: 'published', data: { loksabha: 18, term: '18th Lok Sabha', seats } });

test('the manifest names the fund index, and nothing else is taken for one', () => {
  const manifest = (fund: unknown) => ({ schema: 'mp/v1', documents: { fund } });
  assert.deepEqual(fundRef(manifest({ key: FUND_INDEX_KEY, content: 'c', fetched_at: '2027-01-02T20:43:00Z' })), { key: FUND_INDEX_KEY });
  for (const key of ['data/mp/v1/roster.0123456789ab.json', 'data/mp/v1/fund.0123456789AB.json', 'data/mp/v1/fund/S24_64.0123456789ab.json',
    'https://example.org/data/mp/v1/fund.0123456789ab.json', '../fund.0123456789ab.json', 7, null]) {
    assert.equal(fundRef(manifest({ key })), null, String(key));
  }
  assert.equal(fundRef({ schema: 'mp/v2', documents: { fund: { key: FUND_INDEX_KEY } } }), null);
  assert.equal(fundRef({ schema: 'mp/v1', documents: { roster: { key: 'data/mp/v1/roster.0123456789ab.json' } } }), null, 'a manifest with a roster and no fund');
  assert.equal(fundRef(null), null);
});

test('the index names the seat\'s document: no entry is no record yet, and an entry that names anything else is unreadable', () => {
  const entry = { key: SEAT_DOC_KEY, content: 'c'.repeat(64), works: 6 };
  assert.deepEqual(fundEntry(fundIndex({ S24_64: entry }), 'S24_64'), { key: SEAT_DOC_KEY, works: 6 });
  assert.equal(fundEntry(fundIndex({ S24_65: entry }), 'S24_64'), 'absent');
  assert.equal(fundEntry(fundIndex({}), 'S24_64'), 'absent');
  // an entry that names another seat's document, another folder, another host, or no count
  for (const spoiled of [{ ...entry, key: 'data/mp/v1/fund/S24_65.ba9876543210.json' }, { ...entry, key: 'data/mp/v1/roster.ba9876543210.json' },
    { ...entry, key: `https://example.org/${SEAT_DOC_KEY}` }, { ...entry, key: `../${SEAT_DOC_KEY}` }, { ...entry, works: '6' }, { ...entry, works: -1 }, null, 'x']) {
    assert.equal(fundEntry(fundIndex({ S24_64: spoiled }), 'S24_64'), 'unreadable', JSON.stringify(spoiled));
  }
  // a document that is no fund index at all
  for (const doc of [null, {}, { ...fundIndex({ S24_64: entry }), kind: 'roster' }, { ...fundIndex({ S24_64: entry }), provenance: 'derived' },
    { schema: 'mp/v1', kind: 'fund', provenance: 'published', data: {} }]) {
    assert.equal(fundEntry(doc, 'S24_64'), 'unreadable');
  }
  // a seat id is the map's, and a name that only looks like a property is not one
  assert.equal(fundEntry(fundIndex({ S24_64: entry }), 'constructor'), 'unreadable');
  assert.equal(fundEntry(fundIndex({ S24_64: entry }), 'S24_64.*'), 'unreadable');
});

test('a seat\'s fund document is read whole or not at all', () => {
  const seat = asFundSeat(fundDoc([ACCOUNT]), 'S24_64');
  assert.equal(seat?.accounts.length, 1);
  assert.deepEqual([seat?.seat, seat?.term, seat?.fetchedAt], ['S24_64', '18th Lok Sabha', '2027-01-02T20:43:00Z']);
  assert.equal(seat?.accounts[0].name, 'Smt MADE UP MEMBER(17th Lok Sabha)', 'the name as the portal writes it');
  // no account is a document: the portal has no record for the seat in this term
  assert.deepEqual(asFundSeat(fundDoc([]), 'S24_64')?.accounts, []);
  // another seat's document, another kind, an account without a figure, a figure that is text
  assert.equal(asFundSeat(fundDoc([ACCOUNT], 'S24_65'), 'S24_64'), null);
  assert.equal(asFundSeat({ ...fundDoc([ACCOUNT]), kind: 'fund' }, 'S24_64'), null);
  assert.equal(asFundSeat({ ...fundDoc([ACCOUNT]), provenance: 'estimated' }, 'S24_64'), null);
  const without = (key: string) => ({ ...ACCOUNT, tiles: Object.fromEntries(Object.entries(ACCOUNT.tiles).filter(([k]) => k !== key)) });
  for (const key of ['allocated', 'expenditure', 'recommended', 'sanctioned', 'completed']) assert.equal(asFundSeat(fundDoc([without(key)]), 'S24_64'), null, key);
  assert.equal(asFundSeat(fundDoc([{ ...ACCOUNT, tiles: { ...ACCOUNT.tiles, allocated: '14.70 Crore' } }]), 'S24_64'), null);
  assert.equal(asFundSeat(fundDoc([{ ...ACCOUNT, name: '' }]), 'S24_64'), null);
  assert.equal(asFundSeat(fundDoc([{ ...ACCOUNT, charts: { 'Development Fund': { 'Allocated Limit': 'a lot' } } }]), 'S24_64'), null);
  assert.equal(asFundSeat(fundDoc([ACCOUNT, { ...ACCOUNT, works: 'none' }]), 'S24_64'), null, 'one bad account and the whole document is unread');
});

test('MPLADS fund: the pipeline, the gauges and the bars as shares of the total recommended', () => {
  const f = fundModel(account);
  assert.deepEqual(f.steps.map(s => [s.k, s.v, s.s]), [
    ['Allocated limit', '₹14.70 Cr', undefined], ['Recommended', '6', '₹0.13 Cr'], ['Sanctioned', '4', '₹0.10 Cr'], ['Completed', '2', '₹0.06 Cr'],
    ['Expenditure', '₹1.54 Cr', undefined],
  ]);
  assert.equal(f.gauges[0].pct.toFixed(1), '10.5');
  assert.equal(f.gauges[0].sub, '₹1.54 Cr of ₹14.70 Cr');
  assert.equal(f.gauges[1].pct.toFixed(1), '33.3');
  assert.equal(f.gauges[1].sub, '2 of 6');
  const loc = f.panels[0].rows;
  assert.equal(Math.round(loc[0].pct + loc[1].pct), 100);
  // the categories the portal gives money to, by the portal's names; one with nought is not drawn
  assert.deepEqual(f.panels[2].rows.map(r => [r.label, Math.round(r.pct)]), [['Normal and Others', 85], ['Repair and Renovation', 15]]);
  assert.equal(Math.round(f.panels[1].rows[2].pct), 46);
  // an account with money allocated and nothing recommended yet: no bar is drawn and nothing is divided by nought
  const none = fundModel({ ...account, tiles: { ...account.tiles, recommended: { works: 0, rupees: 0 }, completed: { works: 0, rupees: 0 } }, works: [] });
  assert.ok(none.panels.every(p => p.rows.every(r => r.pct === 0)));
  assert.equal(none.gauges[1].pct, 0);
  assert.equal(fundModel({ ...account, tiles: { ...account.tiles, allocated: 0 } }).gauges[0].pct, 0);
  assert.deepEqual(fundModel({ ...account, charts: {} }).panels[2].rows, []);
});

const sitting = (name: string): SeatHolder => ({ sitting: { mpsno: 1, name, party: { short: 'X', name: 'X Party' } }, others: [] });
test('an account is labelled with the portal\'s name always, and the roster only chooses the words around it', () => {
  const made = { name: 'Smt MADE UP MEMBER(17th Lok Sabha)' };
  assert.equal(accountLabel(made, sitting('Made Up Member')), 'Fund record of Smt MADE UP MEMBER(17th Lok Sabha), the sitting member.');
  assert.equal(accountLabel(made, sitting('Another Person')),
    'Fund record of Smt MADE UP MEMBER(17th Lok Sabha), as the eSAKSHI MPLADS portal names the member. '
    + 'The sitting member, per the Lok Sabha’s member list, is Another Person.');
  assert.equal(accountLabel(made, { sitting: null, others: [] }),
    'Fund record of Smt MADE UP MEMBER(17th Lok Sabha), as the eSAKSHI MPLADS portal names the member. '
    + 'The seat has no sitting member, per the Lok Sabha’s member list.');
  assert.equal(accountLabel(made, null), 'Fund record of Smt MADE UP MEMBER(17th Lok Sabha), as the eSAKSHI MPLADS portal names the member.');
  // every wording holds the portal's own name, letter for letter, and never says two names are two people
  for (const holder of [sitting('Made Up Member'), sitting('Another Person'), { sitting: null, others: [] }, null]) {
    assert.ok(accountLabel(made, holder).includes(made.name));
    assert.doesNotMatch(accountLabel(made, holder), /former|not the sitting|no record yet/i);
  }
});

test('two names are one member\'s only when they are the same words, titles and brackets aside', () => {
  assert.ok(sameName('Smt MADE UP MEMBER(17th Lok Sabha)', 'Made Up Member'));
  assert.ok(sameName('Dr. Made Up Member', 'Shri MEMBER, Made Up'));
  assert.ok(sameName('S. Madeup', 'Madeup S'));
  assert.equal(sameName('Junior Made Up Member', 'Made Up Member'), false, 'one name holding every word of the other is not the same name');
  assert.equal(sameName('Late Made Up Member', 'Made Up Member'), false, 'a word that is no title is part of the name');
  assert.equal(sameName('Made Up Member', 'Made Up Membr'), false, 'never by likeness of spelling');
  assert.equal(sameName('Member', 'Made Up Member'), false, 'one shared word is not a person');
  assert.equal(sameName('Made Up Member', 'Another Person'), false);
  assert.equal(sameName('Shri', 'Smt'), false, 'titles alone are no name');
  assert.equal(sameName('', ''), false);
});

test('the page opens on the sitting member\'s account when the portal has one in that name, else on the first', () => {
  const accounts = [{ name: 'Late FORMER PERSON' }, { name: 'Shri MADE UP MEMBER' }];
  assert.equal(openingAccount(accounts, sitting('Made Up Member')), 1);
  assert.equal(openingAccount(accounts, sitting('Somebody Else')), 0);
  assert.equal(openingAccount(accounts, { sitting: null, others: [] }), 0);
  assert.equal(openingAccount(accounts, null), 0);
});

test('works: stages, filters and paging', () => {
  assert.equal(stageKey('Work partially Completed'), 'partial');
  assert.equal(stageKey('Work Completed'), 'done');
  assert.equal(stageKey('Pending for Sanction'), 'pending');
  // The original's strip is case-sensitive, so the portal's capitalised "Work" stays.
  assert.equal(stageLabel('Work partially Completed'), 'Work Partially Completed');
  assert.equal(stageLabel('work completed'), 'Completed');
  const works = account.works;
  assert.equal(filterWorks(works, 'All').length, 6);
  assert.deepEqual(filterWorks(works, 'Completed').map(w => w.id), [11, 12, 16], 'the stage\'s own words: "partially Completed" too');
  assert.deepEqual(filterWorks(works, 'Partially').map(w => w.id), [12]);
  assert.deepEqual(filterWorks(works, 'Pending').map(w => w.id), [13]);
  assert.equal(stageKey('NA'), 'pending', 'a work with no stage yet is drawn as pending');
  const p = pageOf(works, 999, 5);
  assert.equal(p.count, Math.ceil(works.length / 5));
  assert.equal(p.page, p.count - 1);
  assert.deepEqual(pageOf([], 3, 5), { page: 0, count: 1, rows: [] });
});

/* ── the Parliament record ────────────────────────────────────────────── *
 * Documents in the shape harvest/parliament.py writes (tools/test_harvest_parliament.py
 * holds the Harvester to it), with made-up members. */
const published = (kind: string, data: unknown) => ({ schema: 'mp/v1', kind, provenance: 'published', source: {}, data });
const question = (session: number, date: string, type: string, number: number, pdf: string | null = `https://sansad.in/getFile/q${number}.pdf`) =>
  ({ session, date, type, number, subject: ` Subject ${number}  `, ministry: 'MADE-UP AFFAIRS', pdf });
const KINDS = recordKinds(GORAKHPUR);
const openDoc = published(KINDS.questionsOpen, { loksabha: 18, seat: GORAKHPUR, mpsno: 9001, sessions: [9],
  questions: [question(9, '2026-12-22', 'UNSTARRED', 12), question(9, '2026-12-24', 'STARRED', 3)] });
const pastDoc = published(KINDS.questionsPast, { loksabha: 18, seat: GORAKHPUR, mpsno: 9001, sessions: [7, 8],
  questions: [question(8, '2026-08-12', 'UNSTARRED', 40, 'http://sansad.in/not-https.pdf')] });
const both = [{ doc: openDoc, kind: KINDS.questionsOpen }, { doc: pastDoc, kind: KINDS.questionsPast }];

test('a seat\'s record is read from five documents, each named by the manifest under its own kind', () => {
  assert.deepEqual(KINDS, { bills: 'bills', attendanceOpen: 'attendance.open', attendancePast: 'attendance.past',
    questionsOpen: 'questions/S24_64.open', questionsPast: 'questions/S24_64.past' });
  const documents = {
    bills: { key: 'data/mp/v1/bills.0123456789ab.json', fetched_at: '2026-12-30T21:17:05Z' },
    'attendance.open': { key: 'data/mp/v1/attendance.open.0123456789ab.json' },
    'questions/S24_64.open': { key: 'data/mp/v1/questions/S24_64.open.0123456789ab.json' },
    'questions/S24_64.past': { key: 'data/mp/v1/questions/S24_65.past.0123456789ab.json' },      // another seat's document under this seat's kind
    'attendance.past': { key: 'data/mp/v1/roster.0123456789ab.json' },                           // another kind's
  };
  const manifest = { schema: 'mp/v1', documents };
  assert.deepEqual(docRef(manifest, 'bills'), { key: documents.bills.key, fetchedAt: '2026-12-30T21:17:05Z' });
  assert.deepEqual(docRef(manifest, 'attendance.open'), { key: documents['attendance.open'].key, fetchedAt: '' });
  assert.equal(docRef(manifest, KINDS.questionsOpen)?.key, 'data/mp/v1/questions/S24_64.open.0123456789ab.json');
  assert.equal(docRef(manifest, KINDS.questionsPast), null);
  assert.equal(docRef(manifest, 'attendance.past'), null);
  assert.equal(docRef(manifest, 'toString'), null);
  assert.equal(docRef({ schema: 'mp/v2', documents }, 'bills'), null);
  assert.equal(dataOf(openDoc, KINDS.questionsPast), null, 'a document is read only as the kind it says it is');
  assert.equal(dataOf({ ...openDoc, provenance: 'derived' }, KINDS.questionsOpen), null);
});

test('questions: both documents of the sitting member, newest first, counted by type', () => {
  const q = questionsModel(both, 9001, 18)!;
  assert.deepEqual(q.rows.map(r => r.number), [3, 12, 40]);
  assert.deepEqual([q.starred, q.unstarred, q.sessions], [1, 2, [7, 8, 9]]);
  assert.equal(q.rows[0].subject, 'Subject 3');
  assert.equal(q.rows[0].pdf, 'https://sansad.in/getFile/q3.pdf');
  assert.equal(q.rows[2].pdf, null, 'a link that is not https to sansad.in is not given');
  assert.equal(filterQuestions(q.rows, 'Starred').length, 1);
  assert.equal(filterQuestions(q.rows, 'Unstarred').length, 2);
  assert.equal(sessionsText(q.sessions), 'sessions 7 to 9');
  assert.equal(sessionsText([9]), 'session 9');
  assert.equal(sessionsText([2, 4, 5]), 'sessions 2, 4 and 5');
});

test('questions: one document alone is shown as what it is, and another member\'s is no record of this one', () => {
  const open = questionsModel([both[0], { doc: null, kind: KINDS.questionsPast }], 9001, 18)!;
  assert.deepEqual([open.rows.length, open.sessions], [2, [9]]);
  assert.equal(questionsModel(both, 9002, 18), null, 'the seat changed hands and the next pass has not run');
  assert.equal(questionsModel([], 9001, 18), null);
  assert.equal(questionsModel(both, 9001, 19), null, 'questions of another Lok Sabha than the roster\'s');
  const broken = published(KINDS.questionsOpen, { loksabha: 18, seat: GORAKHPUR, mpsno: 9001, sessions: [9], questions: [question(9, '2026-12-22', 'STARRED', 1), { number: 2 }] });
  assert.equal(questionsModel([{ doc: broken, kind: KINDS.questionsOpen }], 9001, 18), null, 'never part of a document');
  const none = published(KINDS.questionsOpen, { loksabha: 18, seat: GORAKHPUR, mpsno: 9001, sessions: [9], questions: [] });
  assert.deepEqual(questionsModel([{ doc: none, kind: KINDS.questionsOpen }], 9001, 18), { rows: [], starred: 0, unstarred: 0, sessions: [9] });
  assert.equal(questionsModel([{ doc: none, kind: KINDS.questionsOpen }, { doc: null, kind: KINDS.questionsPast }], 9001, 18), null,
    'no question in the one that was read says nothing of the one that was not');
});

const MARKS = ['S', 'S*', 'S#', 'NS', 'NS@', 'NR'];
const registers = (kind: string, sessions: { number: number; dates: string[] }[], members: Record<string, string>, pending: string[] = []) =>
  ({ doc: published(kind, { loksabha: 18, sessions, marks: MARKS, pending, members }), kind });

test('attendance: signed days of the days the register asked for, counted from the marks', () => {
  const open = registers('attendance.open', [{ number: 9, dates: ['2026-12-21', '2026-12-22', '2026-12-23'] }], { 9001: '034', 9002: '555', 9003: '0-0' }, ['2026-12-30']);
  const past = registers('attendance.past', [{ number: 8, dates: ['2026-08-11', '2026-08-12'] }, { number: 7, dates: [] }], { 9001: '12', 9002: '55' });
  const a = attendanceModel([open, past], 9001, 18)!;
  // S, NS, NS@ in the latest session; S*, S# in the one before: signed on 3 of 5, and "present but forgot to sign" is not a signature
  assert.deepEqual([a.signed, a.days, a.notRequired, a.pending, a.sessions], [3, 5, 0, 1, [8, 9]]);
  assert.equal(a.pct, 60);
  assert.equal(a.good, false);
  assert.equal(attendanceLine(a), 'Signed the register on 3 of 5 sitting days');
  const minister = attendanceModel([open, past], 9002, 18)!;
  assert.deepEqual([minister.signed, minister.days, minister.notRequired], [0, 0, 5]);
  assert.equal(attendanceLine(minister), 'Not required to sign the register on any of 5 sitting days');
  const partly = attendanceModel([open], 9003, 18)!;
  assert.deepEqual([partly.signed, partly.days], [2, 2], 'a date with no row for the member is no day of theirs');
  assert.equal(attendanceLine({ ...a, notRequired: 2 }), 'Signed the register on 3 of 5 sitting days · not required on 2 more');
  assert.equal(attendanceLine({ ...a, days: 1, signed: 1 }), 'Signed the register on 1 of 1 sitting day');
  const rebuilt = registers('attendance.past', [{ number: 8, dates: ['2026-08-11', '2026-08-12'] }, { number: 9, dates: ['2026-12-21', '2026-12-22', '2026-12-23', '2026-12-30'] }],
    { 9001: '120340' });
  const twice = attendanceModel([open, rebuilt], 9001, 18)!;
  assert.deepEqual([twice.signed, twice.days, twice.pending, twice.sessions], [4, 6, 0, [8, 9]], 'a sitting date both documents have counts once');
  const unopened = registers('attendance.open', [{ number: 10, dates: [] }], {}, ['2027-02-01', '2027-02-02']);
  assert.equal(attendanceModel([unopened, past], 9001, 18)!.pending, 2, 'a session none of whose registers is out');
  const absent = attendanceModel([unopened, past], 9009, 18)!;
  assert.deepEqual([absent.signed, absent.days, absent.notRequired, absent.pending, absent.sessions], [0, 0, 0, 2, []], 'a member neither register has');
  assert.equal(attendanceLine(absent), 'No register with this member in it yet');
  assert.equal(attendanceModel([open, { doc: null, kind: 'attendance.past' }], 9009, 18), null, 'a register that could not be read may have the member');
  assert.equal(attendanceModel([{ ...open, ref: { key: 'o', fetchedAt: '2026-08-13T21:17:00Z' } }, { ...past, ref: { key: 'p', fetchedAt: '2026-08-12T21:17:00Z' } }], 9001, 18)!.readAt,
    '2026-08-13T21:17:00Z', 'the newest reading of the registers');
  const later = { kind: 'attendance.open', doc: published('attendance.open', { loksabha: 19, sessions: [{ number: 1, dates: ['2029-06-25'] }], marks: MARKS, pending: [], members: { 9001: '0' } }) };
  const next = attendanceModel([later, past], 9001, 19)!;
  assert.equal(attendanceModel([open, past], 9001, 19), null, 'registers of another Lok Sabha than the roster\'s');
  assert.deepEqual([next.signed, next.days, next.sessions], [1, 1, [1]], 'the earlier registers of the last Lok Sabha are not added');
  assert.equal(attendanceModel([{ doc: null, kind: 'attendance.open' }], 9001, 18), null);
  assert.equal(attendanceModel([{ doc: open.doc, kind: 'attendance.past' }], 9001, 18), null);
});

test('bills: the private members\' bills attributed to the member, with their statuses counted from the data', () => {
  const bill = (number: string, mpsno: number | null, status: string | null, introduced: string | null = '2026-12-24') =>
    ({ number, year: 2026, title: `The Made-Up Bill (${number})`, category: 'Ordinary Bill', ministry: 'X', introduced, status,
      text: `https://sansad.in/getFile/${number}.pdf`, by: 'Member One Shri', mpsno });
  const doc = published('bills', { loksabha: 18, bills: [bill('1', 9001, 'Pending'), bill('2', 9002, 'Pending'), bill('3', 9001, 'Removed', '2026-08-01'),
    bill('4', 9001, null), bill('5', null, 'Pending'), bill('6', 9001, 'Pending')] });
  const b = billsModel(doc, 9001, 18)!;
  assert.deepEqual(b.rows.map(r => r.number), ['6', '4', '1', '3']);
  assert.equal(b.statusLine, '2 pending · 1 removed · 1 with no status given');
  assert.equal(billsHeading(b.rows.length), 'Private members’ bills introduced: 4');
  assert.deepEqual(billsModel(doc, 9003, 18), { rows: [], statusLine: '' }, 'no bill matched to the member');
  assert.equal(NO_BILLS, 'No bill in the list could be matched to this member by name.');
  assert.equal(GOVERNMENT_BILLS, 'Government bills are listed by ministry on sansad.in, not by member, so they are not shown here.');
  assert.equal(billsModel(null, 9001, 18), null);
  assert.equal(billsModel(doc, 9001, 19), null, 'bills of another Lok Sabha than the roster\'s');
  assert.equal(billsModel(published('bills', { bills: [{ number: 7 }] }), 9001, 18), null);
  assert.equal(sectionUnavailable('questions are'), 'This member’s questions are not available right now.');
});

test('a date reads as a day, month and year; the letterhead is split off the answer of the record collected by hand', () => {
  assert.equal(fmtDate('2026-08-12'), '12 Aug 2026');
  assert.equal(fmtDate('12.08.2026'), '12 Aug 2026');
  assert.equal(fmtDate(null), '');
  assert.deepEqual(splitReply('MINISTER OF COAL\n(SHRI X)\n(a) Yes.\n(b) No.'), { who: 'MINISTER OF COAL (SHRI X)', body: '(a) Yes.\n(b) No.' });
  assert.equal(answerOf('MINISTER\n(SHRI X)\nShort.'), null);
  assert.equal(answerOf('MINISTER OF COAL\n(SHRI X)\n' + 'a'.repeat(50))?.label, 'Answer · Minister Of Coal (Shri X)');
});

test('the Lok Sabha record: attendance, question counts and filters', () => {
  const r = recordModel(gorakhpurPar);
  assert.equal(r.attPct.toFixed(1), '69.2');
  assert.equal(r.attGood, false);
  assert.equal(r.starred + r.unstarred, r.questions.length);
  assert.equal(filterQuestions(r.questions, 'Starred').length, r.starred);
  assert.equal(filterQuestions(r.questions, 'Unstarred').length, r.unstarred);
  assert.equal(recordModel({}).attPct, 0);
});

/* ── which record a page shows ────────────────────────────────────────── */
const sitsAs = (mpsno: number) => sits('Member One', 'X', 'Party X', mpsno);
const which = (over: Partial<Parameters<typeof recordShown>[0]>) =>
  recordShown({ used: 0, whole: false, named: false, committed: null, holder: null, ...over });
const own = Number(gorakhpurPar.mpsno);

test('where nothing is published for the seat, the page shows the record collected by hand, for the member it is of', () => {
  assert.equal(which({ committed: gorakhpurPar }), 'committed', 'no manifest: the live site');
  assert.equal(which({ committed: gorakhpurPar, holder: sitsAs(own) }), 'committed', 'a roster, and no record documents');
  assert.equal(which({ committed: gorakhpurPar, holder: sitsAs(own), named: true }), 'committed', 'documents named and none readable');
  assert.equal(which({ committed: gorakhpurPar, holder: sitsAs(9001) }), 'missing', 'another member sits now');
  assert.equal(which({ committed: gorakhpurPar, holder: { sitting: null, others: [] } }), 'vacant');
});

test('where the record is published and there is no file, the page shows what can be drawn of it', () => {
  assert.equal(which({ used: 1, named: true, holder: sitsAs(9001) }), 'published');
  assert.equal(which({ used: 5, whole: true, named: true, holder: sitsAs(9001) }), 'published');
  assert.equal(which({ named: true, holder: sitsAs(9001) }), 'unavailable');
  assert.equal(which({ holder: sitsAs(9001) }), 'missing');
  assert.equal(which({ holder: { sitting: null, others: [] } }), 'vacant');
});

test('the switch: a seat with a file shows the published record once it is whole, and not before', () => {
  const seat = { committed: gorakhpurPar, holder: sitsAs(own), named: true };
  assert.equal(which(seat), 'committed');
  assert.equal(which({ ...seat, used: 1 }), 'committed', 'the bills alone would take the attendance and questions off the page');
  assert.equal(which({ ...seat, used: 5, whole: true }), 'published');
  assert.equal(which({ ...seat, holder: sitsAs(9001), used: 1 }), 'published', 'the file is not this member\'s');
});

test('assembly seats: the ones under this constituency, in seat order; unmapped is not "none"', () => {
  const gorakhpur = findSeat(upPcs, 'IN-UP', 'gorakhpur')!;
  const seats = assemblySeats(upAcs, gorakhpur)!;
  assert.equal(seats.length, 5);
  assert.ok(seats.every(s => fold(s.pc) === 'gorakhpur'));
  assert.deepEqual([...seats].sort((a, b) => (a.no ?? 0) - (b.no ?? 0)), seats);
  assert.deepEqual(assemblySeats(upAcs, { ls_seat_name: 'Nowhere', unique_id: 'S24_999', ls_seat_code: '999' }), []);
  assert.deepEqual(assemblySeats(upAcs, { ls_seat_name: 'Gorakhpur', unique_id: 'S24_64' }), [], 'no seat number, no join');
  assert.equal(assemblySeats(null, gorakhpur), null);
});

// The join is the seat's number. By name, two seats listed nothing: the assembly
// files hold their names cut short ("JANJGIR-CHAMPA (SC", "FATEHGARH SAHIB (SC").
test('assembly seats: every Lok Sabha seat of the 31 legislatures lists its own, 537 seats in all', () => {
  assert.equal(acStates.length, 31);
  let listing = 0, listed = 0;
  for (const state of acStates) {
    const acs = readData<AcTopo>(`geo/ac/${state}.json`);
    for (const g of pcsOf(state).objects?.pcs?.geometries ?? []) {
      const seats = assemblySeats(acs, g.properties!)!;
      assert.ok(seats.length > 0, `${state} ${g.properties!.ls_seat_name}`);
      listing++;
      listed += seats.length;
    }
  }
  assert.equal(listing, 537, 'the 543 Lok Sabha seats less the 6 of the union territories with no assembly');
  assert.equal(listed, 4123, 'every assembly seat of the 31 legislatures, each under one Lok Sabha seat');
  const under = (state: string, key: string) =>
    assemblySeats(readData<AcTopo>(`geo/ac/${state}.json`), findSeat(pcsOf(state), state, key)!)!.map(s => s.ac);
  assert.deepEqual(under('IN-CT', 'janjgirchampa'),
    ['Akaltara', 'Janjgir-Champa', 'Sakti', 'Chandrapur', 'Jaijaipur', 'Pamgarh (SC)', 'Bilaigarh (SC)', 'Kasdol']);
  assert.deepEqual(under('IN-PB', 'fatehgarhsahib'),
    ['Bassi Pathana (SC)', 'Fatehgarh Sahib', 'Amloh', 'Khanna', 'Samrala', 'Sahnewal', 'Payal (SC)', 'Raikot (SC)', 'Amargarh']);
  assert.equal(under('IN-GJ', 'surat').length, 7, 'Surat, which the Commission\'s 2024 table leaves out');
  assert.deepEqual(under('IN-GA', 'northgoa').length + under('IN-GA', 'southgoa').length, 40);
});
