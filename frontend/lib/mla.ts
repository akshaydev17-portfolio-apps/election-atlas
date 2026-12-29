/* The MLA page's data: which seat the query names, which assembly cycle the hero
   shows, the seat's result in that cycle, and the "not available yet" sentence
   when no added cycle carries it. Every function takes its inputs and returns
   what the page renders; the page holds no arithmetic of its own. */
import { DEFAULT_STATE, ECI, fold, notAvailable } from './atlas.ts';
import { seatKey, type PcTopo } from './mp.ts';
import { partyAt } from './parties.ts';
import type { PartiesDoc, RegionsDoc, SymbolsDoc } from './types.ts';

/* results/ac/{state}/{year}-detail.json: every candidate in every assembly seat,
   keyed by the seat's number. */
export type AcCandidate = { n: string; p: string; v: number };
export type AcDetailDoc = {
  year?: number; constituencies?: Record<string, { ac?: string; c?: AcCandidate[] }>;
  /* Seats whose member was returned unopposed: no poll was held, and the one
     candidate is carried with 0 votes. */
  uncontested?: Record<string, string>;
};

/* geo/ac/{state}.json: one geometry per assembly seat, carrying its name, its
   number, and the Lok Sabha seat it sits inside: that seat's number in the
   state (pcno) and its name (pc), which two seats' entries hold cut short. */
export type AcGeomProps = { ac: string; no: number | string; pc?: string; pcno?: number; dist?: string };
export type AcTopoDoc = { objects?: { acs?: { geometries?: { properties: AcGeomProps }[] } } };

/* geo/ac/coverage.json: the legislatures whose assembly boundaries the atlas
   stands behind. geo/ac/{state}.json is a legislature's current map; `cycles`
   names the map each general election was held on, by its delimitation's year. */
export type CoverageDoc = { checked?: Record<string, unknown> };

/* The cycles held on the legislature's current map. A seat page looks its result
   up by the seat's number on the current map; an election held on an earlier map
   numbered other seats, so its result is never read that way. */
export function cyclesOnCurrentMap<T extends { year: number }>(coverage: CoverageDoc | null, state: string, cycles: readonly T[]): T[] {
  const cover = coverage?.checked?.[state] as { current?: string; cycles?: Record<string, string> } | undefined;
  if (!cover || typeof cover !== 'object' || !cover.current) return [...cycles];
  return cycles.filter(c => (cover.cycles?.[String(c.year)] ?? cover.current) === cover.current);
}

/* ?s=IN-UP&c=behat. The state defaults to Uttar Pradesh, as it always has. Where
   two seats of a state share a name (Gujarat has two Mandvis), the link also
   carries the seat's number: ?s=IN-GJ&c=mandvi&n=157. */
export function readQuery(search: string): { state: string; seat: string; no: string } {
  const qs = new URLSearchParams(search);
  const n = qs.get('n') || '';
  return {
    state: (qs.get('s') || DEFAULT_STATE).toUpperCase(), seat: (qs.get('c') || '').toLowerCase(),
    no: /^\d{1,3}$/.test(n) ? String(Number(n)) : '',
  };
}

/* The name keys two or more seats of this map share. */
type SeatNameNo = { ac?: string; no?: number | string };
export function sharedSeatKeys(topo: { objects?: { acs?: { geometries?: { properties?: SeatNameNo }[] } } } | null): Set<string> {
  const seen = new Set<string>(), shared = new Set<string>();
  for (const g of topo?.objects?.acs?.geometries ?? []) {
    const k = fold(g.properties?.ac);
    (seen.has(k) ? shared : seen).add(k);
  }
  return shared;
}

/* The query that opens a seat's page: its name key, and its number only where
   the name alone would not tell it from another seat of the state. */
export const seatLink = (seat: SeatNameNo, shared: ReadonlySet<string>): { c: string; n?: string } => {
  const c = fold(seat.ac);
  return shared.has(c) && seat.no != null ? { c, n: String(seat.no) } : { c };
};

export const stateNameOf = (regions: RegionsDoc | null, code: string): string =>
  regions?.regions.find(r => r.code === code)?.name || code;

/* Only a state listed in coverage.json has assembly geometry to look a seat up in. */
export const isMapped = (coverage: CoverageDoc | null, state: string): boolean => !!coverage?.checked?.[state];

/* The hero shows the latest assembly cycle whose result has been added. */
export const shownCycle = (cycles: readonly { year: number; ok: boolean }[]): number | null =>
  cycles.filter(c => c.ok).pop()?.year ?? null;

export type Seat = { name: string; no: string; pcno: string };

/* The seat the key names. When the geometry has no such seat the key stands as
   the name, with no number (so no result is read) and no parent seat. */
export function findSeat(topo: AcTopoDoc | null, key: string, no = ''): Seat {
  const named = (topo?.objects?.acs?.geometries ?? []).filter(x => fold(x.properties.ac) === key);
  const g = (no && named.find(x => String(x.properties.no) === no)) || named[0];
  return g ? { name: g.properties.ac, no: String(g.properties.no), pcno: String(g.properties.pcno ?? '') } : { name: key, no: '', pcno: '' };
}

/* The hero: the shown cycle's winner with their margin over the runner-up as a
   share of all votes polled, or, when no added cycle carries this seat's result,
   the sentence saying so and nothing that would read as one. */
export type Hero =
  | { kind: 'result'; year: number; winner: AcCandidate; marginPct: number; candidates: number; unopposed: boolean }
  | { kind: 'missing'; message: string };

export function heroOf(opts: {
  detail: AcDetailDoc | null;
  seatNo: string;
  shownYear: number | null;
  cycles: readonly { year: number; ok: boolean }[];
  stateName: string;
}): Hero {
  const { detail, seatNo, shownYear, cycles, stateName } = opts;
  const cands = (seatNo && detail?.constituencies?.[seatNo]?.c) || [];
  const sorted = [...cands].sort((a, b) => (b.v || 0) - (a.v || 0));
  const [winner, runner] = sorted;
  if (winner && shownYear != null) {
    const totalV = sorted.reduce((n, c) => n + (c.v || 0), 0);
    const marginPct = runner && totalV ? (((winner.v || 0) - (runner.v || 0)) / totalV) * 100 : 0;
    return {
      kind: 'result', year: shownYear, winner, marginPct, candidates: sorted.length,
      unopposed: !!detail?.uncontested && seatNo in detail.uncontested,
    };
  }
  const latest = cycles.length ? cycles[cycles.length - 1].year : null;
  return { kind: 'missing', message: resultMissing(latest, stateName) };
}

export const resultMissing = (latest: number | null, stateName: string): string =>
  notAvailable(`${latest ? `the ${latest} ` : 'the '}${stateName} assembly result for this seat`, ECI);

export const formatMargin = (pct: number): string => `+${pct.toFixed(1)}%`;

/* The Lok Sabha seat this assembly seat sits inside, for the cross-link to its
   MP page: the seat of the state's Lok Sabha map with that number, under the
   name and key the MP page knows it by. null when the assembly geometry gives no
   number or the map has no such seat, so the link is left out, never guessed. */
export function parentSeat(pcno: string, pcTopo: PcTopo | null, state: string): { title: string; key: string } | null {
  if (!pcno) return null;
  const pc = (pcTopo?.objects?.pcs?.geometries ?? []).map(g => g.properties)
    .find(p => !!p && String(p.ls_seat_code ?? '') === pcno);
  return pc ? { title: pc.ls_seat_name, key: seatKey(pc, state) } : null;
}

/* A party as the hero shows it for an election of `year`: name, colour (the registry's fallback colour for
   a party outside it), and its symbol file when one is listed. */
export function partyLook(code: string, year: number, parties: PartiesDoc | null, symbols: SymbolsDoc | null, dataRoot: string) {
  const p = partyAt(parties?.parties ?? [], code, year);
  const file = symbols?.symbols?.[code]?.file;
  return {
    name: p?.name || code,
    colour: p?.colour || parties?.fallback?.colour || '#888',
    symbol: file ? dataRoot + file : null,
  };
}
