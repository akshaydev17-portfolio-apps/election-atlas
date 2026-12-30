// The MLA page shows the latest added assembly cycle's result for one seat, or
// the "not available yet" sentence when no added cycle carries it: never a
// name, a number or a zero standing in for a missing result.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { acCycles, fold } from './atlas.ts';
import {
  cyclesOnCurrentMap, findSeat, formatMargin, heroOf, isMapped, parentSeat, partyLook, readQuery, resultMissing,
  seatLink, sharedSeatKeys, shownCycle, stateNameOf, type AcDetailDoc, type AcTopoDoc, type CoverageDoc,
} from './mla.ts';
import { findSeat as findLokSabhaSeat, type PcTopo } from './mp.ts';
import { readData } from './testData.ts';
import type { Availability, PartiesDoc, RegionsDoc, SymbolsDoc } from './types.ts';

const avail = readData<Availability>('availability.json');
const regions = readData<RegionsDoc>('regions.json');
const coverage = readData<CoverageDoc>('geo/ac/coverage.json');
const upTopo = readData<AcTopoDoc>('geo/ac/IN-UP.json');
const upPcs = readData<PcTopo>('geo/ls/IN-UP.json');

test('the query: state upper-cased and defaulting to Uttar Pradesh, seat key lower-cased', () => {
  assert.deepEqual(readQuery('?s=in-br&c=Agiaon'), { state: 'IN-BR', seat: 'agiaon', no: '' });
  assert.deepEqual(readQuery(''), { state: 'IN-UP', seat: '', no: '' });
  assert.deepEqual(readQuery('?s=IN-GJ&c=mandvi&n=157'), { state: 'IN-GJ', seat: 'mandvi', no: '157' });
  assert.equal(readQuery('?s=IN-GJ&c=mandvi&n=1e3').no, '', 'a seat number is digits and nothing else');
});

test('a seat key drops reservation marks and punctuation', () => {
  assert.equal(fold('Rampur Maniharan(SC)'), 'rampurmaniharan');
  assert.equal(fold('SAHARANPUR'), 'saharanpur');
  assert.equal(fold(undefined), '');
});

test('the hero shows the latest cycle whose result has been added', () => {
  const cycles = acCycles(avail, 'IN-UP');
  assert.deepEqual(cycles.map(c => c.year), [2012, 2017, 2022]);
  assert.equal(shownCycle(cycles), 2022);
  assert.equal(shownCycle([{ year: 2017, ok: true }, { year: 2022, ok: false }]), 2017);
  assert.equal(shownCycle([{ year: 2012, ok: false }]), null);
  assert.equal(shownCycle([]), null);
});

test('only a state in coverage.json is looked up in assembly geometry', () => {
  assert.equal(isMapped(coverage, 'IN-UP'), true);
  assert.equal(isMapped(coverage, 'IN-MH'), true);
  assert.equal(isMapped(coverage, 'IN-CH'), false, 'Chandigarh has no legislative assembly');
  assert.equal(isMapped(null, 'IN-UP'), false);
});

test('a seat resolves by its key to its name, its number and the number of its Lok Sabha seat', () => {
  assert.deepEqual(findSeat(upTopo, 'behat'), { name: 'Behat', no: '1', pcno: '1' });
  assert.deepEqual(findSeat(upTopo, 'rampurmaniharan'), { name: 'Rampur Maniharan(SC)', no: '6', pcno: '1' });
});

test('an unknown seat keeps its key as the name, with no number and no parent', () => {
  assert.deepEqual(findSeat(upTopo, 'nosuchseat'), { name: 'nosuchseat', no: '', pcno: '' });
  assert.deepEqual(findSeat(null, 'behat'), { name: 'behat', no: '', pcno: '' });
});

test('Behat 2022: winner, margin over the runner-up as a share of all votes, candidates', () => {
  const detail = readData<AcDetailDoc>('results/ac/IN-UP/2022-detail.json');
  const hero = heroOf({ detail, seatNo: '1', shownYear: 2022, cycles: acCycles(avail, 'IN-UP'), stateName: 'Uttar Pradesh' });
  assert.equal(hero.kind, 'result');
  if (hero.kind !== 'result') return;
  assert.equal(hero.year, 2022);
  assert.equal(hero.winner.n, 'Umar Ali Khan');
  assert.equal(hero.winner.p, 'SP');
  assert.equal(hero.winner.v, 134513);
  assert.equal(hero.candidates, 9);
  assert.equal(formatMargin(hero.marginPct), '+13.5%');
});

test('every mapped seat in every covered state has a result in its shown cycle', () => {
  for (const state of Object.keys(coverage.checked ?? {})) {
    const cycles = acCycles(avail, state);
    const year = shownCycle(cycles);
    assert.ok(year, `${state} has an added cycle`);
    const detail = readData<AcDetailDoc>(`results/ac/${state}/${year}-detail.json`);
    const topo = readData<AcTopoDoc>(`geo/ac/${state}.json`);
    const shared = sharedSeatKeys(topo);
    for (const g of topo.objects?.acs?.geometries ?? []) {
      // by the address the MP page links the seat with, so a shared name reaches its own seat
      const link = seatLink(g.properties, shared);
      const seat = findSeat(topo, link.c, link.n ?? '');
      assert.equal(seat.no, String(g.properties.no), `${state} ${g.properties.ac}: its link opens it and no other seat`);
      const hero = heroOf({ detail, seatNo: seat.no, shownYear: year, cycles, stateName: state });
      assert.equal(hero.kind, 'result', `${state} ${g.properties.ac}`);
    }
  }
});

test('a lone candidate wins by no margin rather than an invented one', () => {
  const detail: AcDetailDoc = { constituencies: { 7: { c: [{ n: 'A B', p: 'X', v: 100 }] } } };
  const hero = heroOf({ detail, seatNo: '7', shownYear: 2022, cycles: [], stateName: 'S' });
  assert.equal(hero.kind === 'result' && formatMargin(hero.marginPct), '+0.0%');
});

test('no result for the seat: the sentence names the latest cycle and the state, and holds no other figure', () => {
  const cycles = acCycles(avail, 'IN-UP');
  const detail = readData<AcDetailDoc>('results/ac/IN-UP/2022-detail.json');
  const hero = heroOf({ detail, seatNo: '', shownYear: 2022, cycles, stateName: 'Uttar Pradesh' });
  assert.deepEqual(hero, {
    kind: 'missing',
    message: 'Not available yet — the 2022 Uttar Pradesh assembly result for this seat has not been added from the Election Commission of India.',
  });
  assert.doesNotMatch(hero.kind === 'missing' ? hero.message.replace('2022', '') : '', /\d/);
});

test('no added cycle at all: the latest listed cycle is named', () => {
  const cycles = [{ year: 2012, ok: false }, { year: 2017, ok: false }];
  const hero = heroOf({ detail: null, seatNo: '1', shownYear: shownCycle(cycles), cycles, stateName: 'Uttar Pradesh' });
  assert.equal(hero.kind === 'missing' && hero.message,
    'Not available yet — the 2017 Uttar Pradesh assembly result for this seat has not been added from the Election Commission of India.');
});

test('a state with no assembly cycles on record: the sentence names no year', () => {
  const name = stateNameOf(regions, 'IN-CH');
  assert.equal(name, 'Chandigarh');
  const cycles = acCycles(avail, 'IN-CH');
  assert.deepEqual(cycles, []);
  const hero = heroOf({ detail: null, seatNo: '', shownYear: null, cycles, stateName: name });
  assert.equal(hero.kind === 'missing' && hero.message,
    'Not available yet — the Chandigarh assembly result for this seat has not been added from the Election Commission of India.');
  assert.equal(resultMissing(null, 'X'), 'Not available yet — the X assembly result for this seat has not been added from the Election Commission of India.');
});

test('a state outside regions.json is named by its code', () => {
  assert.equal(stateNameOf(regions, 'IN-ZZ'), 'IN-ZZ');
  assert.equal(stateNameOf(null, 'IN-UP'), 'IN-UP');
});

test('the parent Lok Sabha seat is the one with that number on the state map, linked by the key the MP page resolves', () => {
  assert.deepEqual(parentSeat('1', upPcs, 'IN-UP'), { title: 'Saharanpur', key: 'saharanpur' });
  // no number, no such number, or no map: the link is left out
  assert.equal(parentSeat('', upPcs, 'IN-UP'), null);
  assert.equal(parentSeat('999', upPcs, 'IN-UP'), null);
  assert.equal(parentSeat('1', null, 'IN-UP'), null);
});

// The assembly files hold two Lok Sabha seat names cut short ("JANJGIR-CHAMPA (SC",
// "FATEHGARH SAHIB (SC"), so a link made from the name led to no seat.
test('every assembly seat of every mapped state links to a Lok Sabha seat its state map has', () => {
  let seats = 0;
  for (const state of Object.keys(coverage.checked ?? {})) {
    const acs = readData<AcTopoDoc>(`geo/ac/${state}.json`);
    const pcs = readData<PcTopo>(`geo/ls/${state}.json`);
    for (const g of acs.objects?.acs?.geometries ?? []) {
      const parent = parentSeat(String(g.properties.pcno ?? ''), pcs, state);
      assert.ok(parent, `${state} ${g.properties.ac}`);
      assert.ok(findLokSabhaSeat(pcs, state, parent.key), `${state} ${g.properties.ac} → ${parent.key}`);
      seats++;
    }
  }
  assert.equal(seats, 4123, 'the 1,618 seats of the first eight legislatures and the 2,505 of the other 23');
  const akaltara = findSeat(readData<AcTopoDoc>('geo/ac/IN-CT.json'), 'akaltara');
  assert.deepEqual(parentSeat(akaltara.pcno, readData<PcTopo>('geo/ls/IN-CT.json'), 'IN-CT'), { title: 'Janjgir-Champa', key: 'janjgirchampa' });
});

test('a party: registry name and colour, symbol file under the data root; fallback colour outside the registry', () => {
  const parties = readData<PartiesDoc>('parties.json');
  const symbols = readData<SymbolsDoc>('parties-symbols.json');
  const sp = partyLook('SP', 2022, parties, symbols, '/d/');
  assert.equal(sp.name, parties.parties.find(p => p.code === 'SP')!.name);
  assert.equal(sp.colour, parties.parties.find(p => p.code === 'SP')!.colour);
  const file = symbols.symbols?.SP?.file;
  assert.equal(sp.symbol, file ? '/d/' + file : null);
  assert.equal(partyLook('JnP', 2024, parties, symbols, '/d/').name, 'Janasena Party');
  assert.deepEqual(partyLook('ZZZ', 2022, parties, symbols, '/d/'), { name: 'ZZZ', colour: parties.fallback.colour, symbol: null });
  assert.deepEqual(partyLook('ZZZ', 2022, null, null, '/d/'), { name: 'ZZZ', colour: '#888', symbol: null });
});

// ── every legislature, and the map each election was held on ─────────────

type Cover = { current: string; maps: Record<string, { file: string; acs: number; no_territory?: Record<string, string> }>; cycles: Record<string, string> };
const covered = coverage.checked as Record<string, Cover>;

test('all 31 legislatures are mapped, and each map holds seats 1 to N once', () => {
  assert.equal(Object.keys(covered).length, 31);
  for (const [state, cover] of Object.entries(covered)) {
    assert.equal(cover.maps[cover.current].file, `geo/ac/${state}.json`, `${state}: the current map keeps the plain name`);
    for (const [version, map] of Object.entries(cover.maps)) {
      const nos = (readData<AcTopoDoc>(map.file).objects?.acs?.geometries ?? []).map(g => Number(g.properties.no));
      assert.deepEqual([...nos].sort((a, b) => a - b), Array.from({ length: map.acs }, (_, i) => i + 1), `${state} ${version}`);
    }
  }
});

test('every listed cycle with a result joins its map by seat number: no seat of the result is off the map', () => {
  const failed: string[] = [];
  let cycles = 0, joined = 0;
  for (const [state, cover] of Object.entries(covered)) {
    for (const c of acCycles(avail, state).filter(x => x.ok)) {
      const map = cover.maps[cover.cycles[String(c.year)] ?? cover.current];
      const onMap = new Set((readData<AcTopoDoc>(map.file).objects?.acs?.geometries ?? []).map(g => String(g.properties.no)));
      const doc = readData<AcDetailDoc & { no_result?: Record<string, string> }>(`results/ac/${state}/${c.year}-detail.json`);
      const got = new Set([...Object.keys(doc.constituencies ?? {}), ...Object.keys(doc.no_result ?? {})]);
      for (const no of got) (onMap.has(no) ? joined++ : failed.push(`${state} ${c.year} seat ${no}: not on the map`));
      for (const no of onMap) if (!got.has(no)) failed.push(`${state} ${c.year} seat ${no}: on the map, absent from the result`);
      cycles++;
    }
  }
  assert.deepEqual(failed, []);
  assert.ok(cycles >= 40 && joined > 6000, `${cycles} cycles, ${joined} seats joined`);
});

test('an election held on an earlier map is never read by a current seat\'s number', () => {
  const assam = acCycles(avail, 'IN-AS');
  assert.deepEqual(assam.map(c => c.year), [2021, 2026]);
  assert.deepEqual(cyclesOnCurrentMap(coverage, 'IN-AS', assam).map(c => c.year), [2026]);
  assert.deepEqual(cyclesOnCurrentMap(coverage, 'IN-JK', acCycles(avail, 'IN-JK')).map(c => c.year), [2024]);
  assert.deepEqual(cyclesOnCurrentMap(coverage, 'IN-UP', acCycles(avail, 'IN-UP')).map(c => c.year), [2012, 2017, 2022]);
  // a record that names no maps (an older file, a stub) leaves the cycles as they are
  assert.deepEqual(cyclesOnCurrentMap({ checked: { 'IN-BR': true } }, 'IN-BR', [{ year: 2020 }]), [{ year: 2020 }]);
  assert.deepEqual(cyclesOnCurrentMap(null, 'IN-BR', [{ year: 2020 }]), [{ year: 2020 }]);
});

test('two seats of one state that share a name each open their own page', () => {
  const gj = readData<AcTopoDoc>('geo/ac/IN-GJ.json');
  const shared = sharedSeatKeys(gj);
  assert.ok(shared.has('mandvi') && shared.has('kalol'));
  const mandvis = (gj.objects?.acs?.geometries ?? []).map(g => g.properties).filter(p => fold(p.ac) === 'mandvi');
  assert.equal(mandvis.length, 2);
  const opened = mandvis.map(p => {
    const link = seatLink(p, shared);
    assert.deepEqual(link, { c: 'mandvi', n: String(p.no) });
    return findSeat(gj, link.c, link.n).no;
  });
  assert.deepEqual(opened, mandvis.map(p => String(p.no)));
  assert.notEqual(opened[0], opened[1]);
  // a name no other seat has needs no number, and a number that matches no such seat is ignored
  assert.deepEqual(seatLink({ ac: 'Abdasa', no: 1 }, shared), { c: 'abdasa' });
  assert.equal(findSeat(gj, 'abdasa', '999').no, '1');
  // in every state, every seat's own link opens that seat
  for (const state of Object.keys(covered)) {
    const topo = readData<AcTopoDoc>(`geo/ac/${state}.json`);
    const keys = sharedSeatKeys(topo);
    for (const g of topo.objects?.acs?.geometries ?? []) {
      const link = seatLink(g.properties, keys);
      assert.equal(findSeat(topo, link.c, link.n).no, String(g.properties.no), `${state} ${g.properties.ac}`);
    }
  }
});

test('a seat returned unopposed shows its member and says no poll was held', () => {
  const detail = readData<AcDetailDoc>('results/ac/IN-AR/2024-detail.json');
  assert.equal(Object.keys(detail.uncontested ?? {}).length, 10);
  const mukto = findSeat(readData<AcTopoDoc>('geo/ac/IN-AR.json'), 'mukto');
  assert.equal(mukto.no, '3');
  const hero = heroOf({ detail, seatNo: mukto.no, shownYear: 2024, cycles: acCycles(avail, 'IN-AR'), stateName: 'Arunachal Pradesh' });
  assert.ok(hero.kind === 'result' && hero.unopposed);
  assert.equal(hero.kind === 'result' && hero.winner.n, 'PEMA KHANDU');
  assert.equal(hero.kind === 'result' && hero.winner.v, 0);
  const lumla = heroOf({ detail, seatNo: '1', shownYear: 2024, cycles: acCycles(avail, 'IN-AR'), stateName: 'Arunachal Pradesh' });
  assert.ok(lumla.kind === 'result' && !lumla.unopposed && lumla.winner.v > 0);
});

test('the seat with no territory is a seat: it has a page and a result', () => {
  const sk = readData<AcTopoDoc & { objects: { acs: { geometries: { type: string | null }[] } } }>('geo/ac/IN-SK.json');
  assert.deepEqual(covered['IN-SK'].maps['2008'].no_territory, { 32: 'Sangha' });
  assert.equal(sk.objects.acs.geometries.filter(g => g.type === null).length, 1);
  const sangha = findSeat(sk, 'sangha');
  assert.deepEqual(sangha, { name: 'Sangha', no: '32', pcno: '1' });
  const hero = heroOf({ detail: readData<AcDetailDoc>('results/ac/IN-SK/2024-detail.json'), seatNo: sangha.no, shownYear: 2024, cycles: acCycles(avail, 'IN-SK'), stateName: 'Sikkim' });
  assert.equal(hero.kind, 'result');
});
