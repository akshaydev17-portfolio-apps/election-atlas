// The member page names a member only on evidence: the Sansad record, else the
// 2024 winner (said to be the general-election winner), else "not available
// yet" and nobody. A seat resolves through the state's own geometry, never
// through how the result file spells it, and an address that names no seat of
// that geometry gets no page of its own: the page says so and lists the seats.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fold, notAvailable, seatFold } from './atlas.ts';
import {
  MPLADS_MISSING, RECORD_MISSING, RENAMED_SEATS, ageFrom, answerOf, assemblySeats, caveatText, constituencyOf, filterQuestions, filterWorks,
  findSeat, fmtDate, fundModel, noSeatText, noStateText, pageOf, parseQuery, recordModel, resolveMember, seatKey,
  seatsHeading, splitReply, stageKey, stageLabel, stateSeats, tile, winnerOf,
  type AcTopo, type DetailDoc, type MembersDoc, type MpladsDoc, type ParliamentDoc, type PcTopo,
} from './mp.ts';
import { readData } from './testData.ts';
import type { Availability, RegionsDoc } from './types.ts';

const NOW = new Date(2026, 10, 2);
const avail = readData<Availability>('availability.json');
const upPcs = readData<PcTopo>('geo/ls/IN-UP.json');
const upAcs = readData<AcTopo>('geo/ac/IN-UP.json');
const detail = readData<DetailDoc>('results/ls/detail/2024.json');
const members = readData<MembersDoc>('members/ls/2024.json');
const gorakhpurPar = readData<ParliamentDoc>('parliament/IN-UP/gorakhpur.json');
const gorakhpurMplads = readData<MpladsDoc>('mplads/IN-UP/gorakhpur.json');

const regions = readData<RegionsDoc>('regions.json').regions;
const pcsOf = (state: string) => readData<PcTopo>(`geo/ls/${state}.json`);
const acStates = Object.keys(readData<{ checked: Record<string, unknown> }>('geo/ac/coverage.json').checked);

function memberFor(S: string, C: string, par: ParliamentDoc | null, pcs: PcTopo, results: DetailDoc | null = detail) {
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
  const m = memberFor('IN-UP', 'gorakhpur', gorakhpurPar, upPcs);
  assert.equal(m.evidence, 'record');
  assert.equal(m.displayName, 'Ravindra Shukla Alias Ravi Kishan');
  assert.equal(m.roleLine, 'MP · Lok Sabha · Age 57');
  assert.equal(m.mpsno, '5144');
  assert.equal(m.profileURL, 'https://sansad.in/ls/members/biography/5144?locale=en');
  assert.equal(m.stateName, 'Uttar Pradesh');
});

test('without the record the page says who won the seat at the 2024 general election', () => {
  const m = memberFor('IN-UP', 'aligarh', null, upPcs);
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
});

test('with neither record nor result the page names nobody and says the result is not available yet', () => {
  const m = memberFor('IN-UP', 'aligarh', null, upPcs, null);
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

test('age counts a birthday only once it has passed', () => {
  assert.equal(ageFrom('17-Jul-1969', new Date(2026, 6, 16)), 56);
  assert.equal(ageFrom('17-Jul-1969', new Date(2026, 6, 17)), 57);
  assert.equal(ageFrom('', NOW), '');
});

test('the caveat always credits the ECI for the result, then only the sources the page actually used', () => {
  const eci = 'Result: Election Commission of India statistical reports. ';
  assert.equal(caveatText(false, false),
    eci + 'Where a section says “not available yet”, that data has not been added.');
  assert.equal(caveatText(true, true),
    eci + 'Figures from official sources: the Lok Sabha record (sansad.in) and MPLADS (eSAKSHI portal). ' +
    'Every question and bill links to its official document. Where a section says “not available yet”, that data has not been added.');
  assert.equal(caveatText(false, true),
    eci + 'Figures from official sources: MPLADS (eSAKSHI portal). Where a section says “not available yet”, that data has not been added.');
  assert.match(caveatText(true, false), /^Result: Election Commission of India statistical reports\. Figures from official sources: the Lok Sabha record \(sansad\.in\)\. Every question and bill/);
});

test('a missing section says "not available yet" and carries no figure', () => {
  assert.equal(MPLADS_MISSING, notAvailable('this member’s MPLADS record', 'the eSAKSHI MPLADS portal'));
  assert.equal(RECORD_MISSING, notAvailable('this member’s Sansad record', 'the Lok Sabha Secretariat (sansad.in)'));
  assert.doesNotMatch(MPLADS_MISSING + RECORD_MISSING, /\d/);
});

test('optional files are fetched only for the seats availability.json lists', () => {
  assert.deepEqual(avail.parliament?.['IN-UP'], ['gorakhpur']);
  assert.ok(avail.mplads?.['IN-UP']?.includes('aligarh'));
  assert.equal(avail.parliament?.['IN-UP']?.includes('aligarh'), false);
});

test('MPLADS tiles: a count only when the tile has one; the crore string is last', () => {
  assert.deepEqual(tile(gorakhpurMplads, 'Works Recommended'), { count: '107', rupees: 101886258.78, crore: '10.19 Crore' });
  assert.deepEqual(tile(gorakhpurMplads, 'Allocated Limit for Hon\'ble MPs'), { count: null, rupees: 147000000, crore: '14.70 Crore' });
  assert.deepEqual(tile({}, 'Works Recommended'), { count: null, rupees: null, crore: '' });
});

test('MPLADS fund: the pipeline, the gauges and the bars as shares of the total recommended', () => {
  const f = fundModel(gorakhpurMplads);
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
  assert.ok(fundModel({ charts: gorakhpurMplads.charts }).panels.every(p => p.rows.every(r => r.pct === 0)));
});

test('works: stages, filters and paging', () => {
  assert.equal(stageKey('Work partially Completed'), 'partial');
  assert.equal(stageKey('Work Completed'), 'done');
  assert.equal(stageKey('Pending for Sanction'), 'pending');
  // The original's strip is case-sensitive, so the portal's capitalised "Work" stays.
  assert.equal(stageLabel('Work partially Completed'), 'Work Partially Completed');
  assert.equal(stageLabel('work completed'), 'Completed');
  const works = gorakhpurMplads.works ?? [];
  assert.equal(filterWorks(works, 'All').length, works.length);
  assert.ok(filterWorks(works, 'Completed').every(w => /completed/i.test(w.stage ?? '')));
  assert.ok(filterWorks(works, 'Partially').every(w => stageKey(w.stage) === 'partial'));
  const p = pageOf(works, 999, 5);
  assert.equal(p.count, Math.ceil(works.length / 5));
  assert.equal(p.page, p.count - 1);
  assert.deepEqual(pageOf([], 3, 5), { page: 0, count: 1, rows: [] });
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

test('a question date reads as a day, month and year; the letterhead is split off the answer', () => {
  assert.equal(fmtDate('12.08.2026'), '12 Aug 2026');
  assert.equal(fmtDate('2026-08-12'), '2026-08-12');
  assert.deepEqual(splitReply('MINISTER OF COAL\n(SHRI X)\n(a) Yes.\n(b) No.'), { who: 'MINISTER OF COAL (SHRI X)', body: '(a) Yes.\n(b) No.' });
  assert.equal(answerOf('MINISTER\n(SHRI X)\nShort.'), null);
  assert.equal(answerOf('MINISTER OF COAL\n(SHRI X)\n' + 'a'.repeat(50))?.label, 'Answer · Minister Of Coal (Shri X)');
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
