/* The member-of-Parliament page's data adapters: which seat a query names (and
   what the page says when it names none), who holds it on the page's evidence,
   the MPLADS fund and works, the Lok Sabha record, and the assembly seats under
   the constituency. Every function takes its inputs explicitly and returns what
   the page renders; nothing here fetches or holds state. */
import { DEFAULT_STATE, countOf, fold, notAvailable, seatFold, titleCase } from './atlas.ts';
import { partyAt } from './parties.ts';
import { MEMBER_YEAR } from './state.ts';
import type { Party } from './types.ts';

/* ── the data files this page reads (fields it uses only) ─────────────── */

/* parliament/{S}/{c}.json: the member's Lok Sabha record from sansad.in. */
export type Bill = { billNumber?: string | number | null; billName?: string; introducedOn?: string; status?: string; sourceUrl?: string };
export type Question = {
  questionNumber?: number;
  subject?: string;
  ministry?: string;
  type?: string;
  date?: string;
  pdfUrl?: string;
  sourceUrl?: string;
  replyText?: string;
};
export type ParliamentDoc = {
  mpsno?: number | string;
  profile?: { name?: string; party?: string; constituency?: string; state?: string; dateOfBirth?: string };
  attendance?: { signedDays?: number; totalDays?: number };
  bills?: Bill[];
  questions?: Question[];
};

/* mplads/{S}/{c}.json: the eSAKSHI portal's tiles, charts and works ledger. */
export type Work = {
  category?: string;
  description?: string;
  agency?: string;
  recommended_amount?: number;
  stage?: string;
  recommended_date?: string;
};
export type MpladsDoc = {
  tiles?: Record<string, unknown[]>;
  charts?: Record<string, Record<string, number | string>>;
  works?: Work[];
};

/* results/ls/detail/2024.json: every candidate in each seat. */
export type Candidate = { n: string; p: string; v: number };
export type DetailDoc = { constituencies: Record<string, { pc?: string; c: Candidate[] }> };

/* members/ls/2024.json: each seat's 2024 winner with their Sansad member number. */
export type LsMember = { name?: string; party?: string; mpsno?: number | string };
export type MembersDoc = { members?: Record<string, LsMember> };

/* mp/v1/manifest.json and the roster it names: who sits for each seat today,
   per the Lok Sabha's member list. The Parliament-record Harvester publishes
   both to the environment's bucket (harvest/parliament.py, harvest/publish.py)
   and the Worker serves them (backend/src/mpdocs.js). An environment no
   Harvester has published to has neither. */
export type Sitting = { mpsno: number; name: string; party: { short: string; name: string } };
export type Former = { mpsno: number; name: string; status: string };
export type SeatHolder = { sitting: Sitting | null; others: Former[] };
export type RosterDoc = { data: { seats: Record<string, unknown> } };

/* geo/ls/{S}.json and geo/ac/{S}.json: only the properties the page reads. A
   Lok Sabha seat's ls_seat_code is its number within the state, which an
   assembly seat carries as pcno. */
export type PcGeomProps = { ls_seat_name: string; unique_id: string; ls_seat_code?: string | number };
export type AcGeomProps = { ac: string; no?: number; pc?: string; pcno?: number | string };
type TopoWith<K extends string, P> = { objects?: Partial<Record<K, { geometries?: { properties?: P }[] }>> };
export type PcTopo = TopoWith<'pcs', PcGeomProps>;
export type AcTopo = TopoWith<'acs', AcGeomProps>;

/* ── the query ────────────────────────────────────────────────────────── */
export const DEFAULT_SEAT = 'gorakhpur';

/* Addresses the atlas itself gave a seat's page before the seat's files took
   the map's spelling: each still opens that seat's page (parseQuery reads `from`
   as `to`). Only an address that was renamed belongs here. A spelling the atlas
   never linked is no seat, and the page says so; nothing is matched by likeness. */
export const RENAMED_SEATS: readonly { state: string; from: string; to: string }[] = [
  // the fund portal's spelling of Bathinda, which its two files were named by
  { state: 'IN-PB', from: 'bhatinda', to: 'bathinda' },
];

/* ?s=IN-WB&c=krishnanagar. `text` is the seat as the address spells it and `C`
   that text folded into a seat key, so "Cooch Behar" and "coochbehar" name one
   seat; a renamed address gives the key it was renamed to. The page's bare
   address shows Gorakhpur, Uttar Pradesh; an address that names a state and no
   seat names no seat. */
export function parseQuery(search: string): { S: string; C: string; text: string } {
  const qs = new URLSearchParams(search);
  const text = (qs.get('c') || '').trim();
  const S = (qs.get('s') || DEFAULT_STATE).toUpperCase();
  const key = fold(text);
  return {
    S,
    C: text ? RENAMED_SEATS.find(r => r.state === S && r.from === key)?.to ?? key : qs.get('s') ? '' : DEFAULT_SEAT,
    text,
  };
}

/* ── which seat ───────────────────────────────────────────────────────── *
 * The state's Lok Sabha map (geo/ls/{S}.json) is the list of its seats: the
 * state page links each one from it, and a seat key resolves through it, with
 * the same fold (lowercase, no (SC)/(ST), no trailing state abbreviation); the
 * seat's unique_id then joins the 2024 result. That never depends on how the
 * result file spells the name ("Baharaich"), nor on which seats have a fund or
 * Lok Sabha record. */

/* The key a seat is linked by (?c=) and its per-seat files are named by. */
export const seatKey = (seat: PcGeomProps, state: string): string => seatFold(seat.ls_seat_name, state);

/* null when the map has no seat the key names: a name spelled another way
   ("krishnagar" for Krishnanagar) names no seat. */
export function findSeat(topo: PcTopo | null, state: string, key: string): PcGeomProps | null {
  if (!key) return null;
  const geoms = topo?.objects?.pcs?.geometries ?? [];
  const g = geoms.find(x => x.properties && (seatFold(x.properties.ls_seat_name, state) === key || fold(x.properties.ls_seat_name) === key));
  return g?.properties ?? null;
}

/* Every Lok Sabha seat of the state as a link target, by name. */
export type SeatRef = { name: string; key: string; uid: string };
export function stateSeats(topo: PcTopo | null, state: string): SeatRef[] {
  return (topo?.objects?.pcs?.geometries ?? [])
    .flatMap(g => (g.properties ? [g.properties] : []))
    .map(p => ({ name: p.ls_seat_name, key: seatKey(p, state), uid: p.unique_id }))
    .sort((a, b) => a.name.localeCompare(b.name, 'en'));
}

/* The seat's name as the page shows it: the Lok Sabha record's, then the map's. */
export const constituencyOf = (par: ParliamentDoc | null, seat: PcGeomProps): string =>
  par?.profile?.constituency || seat.ls_seat_name;

/* ── an address that names no seat ────────────────────────────────────── *
 * The page then says so and lists the state's seats; it draws no member and no
 * section, because there is no seat for them to be about. */
export const NO_SEAT_TITLE = 'No such seat';
export const NO_STATE_TITLE = 'No such state';

/* The address's own text is quoted back, cut at 60 characters: longer than any
   seat's name, and short enough to read as a name. */
const quoted = (text: string): string => (text.length > 60 ? `${text.slice(0, 60)}…` : text);

export const noSeatText = (text: string, stateName: string): string => (text
  ? `There is no Lok Sabha seat called “${quoted(text)}” in ${stateName}.`
  : `This address names no Lok Sabha seat in ${stateName}.`);

export const noStateText = (code: string): string =>
  `There is no state or union territory with the code “${quoted(code)}” in the atlas.`;

export const seatsHeading = (stateName: string, n: number): string => `${stateName} has ${countOf(n, 'Lok Sabha seat')}`;

/* The candidate with most votes in the seat, or null when the result file has no
   such seat. */
export function winnerOf(results: DetailDoc | null, seatKey: string): Candidate | null {
  const seat = seatKey && results ? results.constituencies[seatKey] : undefined;
  if (!seat || !seat.c.length) return null;
  return [...seat.c].sort((a, b) => b.v - a.v)[0];
}

/* ── the roster ───────────────────────────────────────────────────────── *
 * The page reads the manifest, then the roster the manifest names. Anything
 * that is not exactly what the Harvester writes is treated as no roster at all,
 * and the page shows what it showed before there was one: a roster is never
 * half-read. */
export const MP_MANIFEST = 'mp/v1/manifest.json';       // under the data directory
const ROSTER_KEY = /^data\/mp\/v1\/roster\.[0-9a-f]{12}\.json$/;
const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const isText = (v: unknown): v is string => typeof v === 'string' && v.trim() !== '';

/* The roster a manifest names: its path under the atlas root and when the list
   it was built from was read. null when the manifest names none. */
export function rosterRef(manifest: unknown): { key: string; fetchedAt: string } | null {
  if (!isObject(manifest) || manifest.schema !== 'mp/v1' || !isObject(manifest.documents)) return null;
  const entry = manifest.documents.roster;
  if (!isObject(entry) || typeof entry.key !== 'string' || !ROSTER_KEY.test(entry.key)) return null;
  return { key: entry.key, fetchedAt: typeof entry.fetched_at === 'string' ? entry.fetched_at : '' };
}

/* A document as a roster, or null when it is not one. */
export function asRoster(doc: unknown): RosterDoc | null {
  if (!isObject(doc) || doc.schema !== 'mp/v1' || doc.kind !== 'roster' || doc.provenance !== 'published') return null;
  return isObject(doc.data) && isObject(doc.data.seats) ? (doc as RosterDoc) : null;
}

/* The roster's entry for a seat, by the map's id. null when the roster has none
   for the seat, or one that is not in the shape the Harvester writes. A sitting
   member's party may be blank, in full or in part: the member is still named,
   and partyLabelOf says what the page shows of the party. */
export function seatHolder(roster: RosterDoc | null, uid: string): SeatHolder | null {
  const entry = roster && Object.hasOwn(roster.data.seats, uid) ? roster.data.seats[uid] : null;
  if (!isObject(entry) || !Array.isArray(entry.others)) return null;
  const others = entry.others.filter((o): o is Former => isObject(o) && Number.isInteger(o.mpsno) && isText(o.name) && isText(o.status));
  if (others.length !== entry.others.length) return null;
  const s = entry.sitting;
  if (s === null) return { sitting: null, others };
  if (!isObject(s) || !Number.isInteger(s.mpsno) || !isText(s.name) || !isObject(s.party)) return null;
  if (typeof s.party.short !== 'string' || typeof s.party.name !== 'string') return null;
  return { sitting: s as Sitting, others };
}

/* "30 Dec 2026" for the moment a list was read, as a day in India; '' when the
   time cannot be read. */
export function readOn(fetchedAt: string): string {
  const at = new Date(fetchedAt);
  if (!fetchedAt || Number.isNaN(at.getTime())) return '';
  return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata' }).format(at);
}

export const MEMBER_LIST = 'the Lok Sabha’s member list';
export const NO_SITTING_MEMBER = 'No sitting member';

/* What the page says of a seat nobody sits for: the member the list still has
   for it, with the list's own word for what happened. When the list has more
   than one, all of them: it gives no dates, so which was last is not ours to say. */
export function vacantLine(others: readonly Former[]): string {
  const said = others.map(o => `${o.name} (${o.status.toLowerCase()})`).join(', ');
  if (!others.length) return `Per ${MEMBER_LIST}.`;
  return `${others.length === 1 ? 'Last member' : 'Former members'}: ${said}, per ${MEMBER_LIST}.`;
}

/* A sitting member's party as the page names it: the list's full name, or its
   short name when it gives no full one; '' when it gives neither. The sweep
   holds the pages to this same rule. */
export const partyLabelOf = (party: { short: string; name: string }): string => party.name || party.short;

/* The atlas's own party entry for a party as the member list names it: only
   when the list's short name is the entry's code letter for letter and the two
   full names are the same words. Then the entry's colour and symbol are that
   party's. Otherwise none: a symbol is never matched by likeness. */
export function partyCodeFor(party: { short: string; name: string }, parties: readonly Party[]): string {
  const found = parties.find(p => p.code === party.short);
  return found && fold(found.name) === fold(party.name) ? found.code : '';
}

/* ── who, and on what evidence ────────────────────────────────────────── *
 * With a roster the page names the sitting member and their party as the Lok
 * Sabha's member list gives them, or says the seat has no sitting member and who
 * the list still has for it; the 2024 result is then a line of its own, labelled.
 * Without one (no Harvester has published to this environment, or the roster
 * could not be read) it is as it was: with the Sansad record the page names the
 * member and their age; with only the 2024 result it names who won the seat at
 * that general election, and says so: a later by-election would not be
 * reflected. With neither it says the result is not available yet, and names
 * nobody. */
export type Evidence = 'roster' | 'vacant' | 'record' | 'winner' | 'none';
export type Member = {
  evidence: Evidence;
  constituency: string;
  stateName: string;
  name: string;          // the raw name the monogram is drawn from ('' when none)
  displayName: string;   // honorific dropped, title case; the roster's name as the list prints it
  party: string;         // the atlas's party code, for the colour and the symbol ('' when none)
  partyLabel: string;    // the party as the page names it ('' when none)
  mpsno: string;
  nameLine: string;
  roleLine: string;
  profileURL: string;
  listLine: string;      // whose word the member and party are, and when it was read ('' without a roster)
  result2024: string;    // the 2024 result, labelled, when the header is the roster's ('' otherwise)
};

export const stripHonorific = (name: string): string => titleCase(String(name).replace(/^(shri|smt|dr|prof)\.?\s+/i, ''));

export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/* Age in whole years on `now` from a sansad.in date of birth ("17-Jul-1969");
   '' when the date cannot be read. */
export function ageFrom(dob: string | undefined, now: Date): number | '' {
  const m = String(dob || '').match(/(\d{1,2})-(\w{3})-(\d{4})/);
  if (!m) return '';
  const month = Math.max(0, MONTHS.indexOf(m[2]));
  const d = new Date(+m[3], month, +m[1]);
  let a = now.getFullYear() - d.getFullYear();
  if (now.getMonth() < d.getMonth() || (now.getMonth() === d.getMonth() && now.getDate() < d.getDate())) a--;
  return a;
}

const MEMBERS_URL = 'https://sansad.in/ls/members';
const biography = (mpsno: string): string => (mpsno ? `https://sansad.in/ls/members/biography/${mpsno}?locale=en` : MEMBERS_URL);

export function resolveMember(input: {
  par: ParliamentDoc | null;
  seat: PcGeomProps;
  winner: Candidate | null;
  lsMember: LsMember | null;
  regionName: string;
  now: Date;
  holder?: SeatHolder | null;          // the roster's entry for the seat; null or absent without a roster
  listFetchedAt?: string;              // when the list the roster was built from was read
  parties?: readonly Party[];       // the atlas's party entries (parties.json)
}): Member {
  const { par, seat, winner, lsMember, regionName, now, holder = null, listFetchedAt = '', parties = [] } = input;
  const profile = par?.profile ?? {};
  const partyName = (code: string): string => partyAt(parties, code, MEMBER_YEAR)?.name || code;
  const place = { constituency: constituencyOf(par, seat), stateName: profile.state || regionName };
  if (holder) {
    const read = readOn(listFetchedAt);
    const won = winner ? `2024 general election: won by ${stripHonorific(winner.n)} (${partyName(winner.p)})` : '';
    const sitting = holder.sitting;
    if (!sitting) {
      return {
        ...place, evidence: 'vacant', name: '', displayName: '', party: '', partyLabel: '', mpsno: '',
        nameLine: NO_SITTING_MEMBER, roleLine: vacantLine(holder.others), profileURL: MEMBERS_URL,
        listLine: read ? `The list was read on ${read}` : '', result2024: won,
      };
    }
    const mpsno = String(sitting.mpsno);
    // the Sansad record's age is this member's only when the record is of the same member number
    const age = par && String(par.mpsno ?? '') === mpsno ? ageFrom(profile.dateOfBirth, now) : '';
    return {
      ...place, evidence: 'roster', name: sitting.name, displayName: sitting.name,
      party: partyCodeFor(sitting.party, parties), partyLabel: partyLabelOf(sitting.party), mpsno,
      nameLine: sitting.name,
      roleLine: age === '' ? 'Sitting member · Lok Sabha' : `MP · Lok Sabha · Age ${age}`,
      profileURL: biography(mpsno),
      listLine: `Member and party, per ${MEMBER_LIST}${read ? `, read ${read}` : ''}`, result2024: won,
    };
  }
  const name = profile.name || (winner ? winner.n : '');
  const mpsno = String(par?.mpsno || lsMember?.mpsno || '');
  const evidence: Evidence = par ? 'record' : winner ? 'winner' : 'none';
  const displayName = stripHonorific(name);
  const party = profile.party || (winner ? winner.p : '');
  return {
    ...place,
    evidence,
    name,
    displayName,
    party,
    partyLabel: party ? partyName(party) : '',
    mpsno,
    nameLine: evidence === 'none' ? 'Result not available yet' : displayName,
    roleLine: evidence === 'record' ? `MP · Lok Sabha · Age ${ageFrom(profile.dateOfBirth, now)}`
      : evidence === 'winner' ? 'Won the seat · 2024 general election'
      : 'Member of Parliament · Lok Sabha',
    profileURL: biography(mpsno),
    listLine: '',
    result2024: '',
  };
}

/* The result shown is the Election Commission of India's, so the ECI is
   named as its publisher in every branch, in the same words the national,
   state and MLA pages use; the other sources follow. */
export function caveatText(hasRecord: boolean, hasMplads: boolean, hasRoster = false): string {
  const sources = [
    hasRecord ? 'the Lok Sabha record (sansad.in)' : null,
    hasMplads ? 'MPLADS (eSAKSHI portal)' : null,
  ].filter(Boolean);
  return 'Result: Election Commission of India statistical reports. ' +
    (hasRoster ? 'Sitting member and party: the Lok Sabha’s member list (sansad.in). ' : '') +
    (sources.length ? `Figures from official sources: ${sources.join(' and ')}. ` : '') +
    (hasRecord ? 'Every question and bill links to its official document. ' : '') +
    'Where a section says “not available yet”, that data has not been added.';
}

export const MPLADS_MISSING = notAvailable('this member’s MPLADS record', 'the eSAKSHI MPLADS portal');
export const RECORD_MISSING = notAvailable('this member’s Sansad record', 'the Lok Sabha Secretariat (sansad.in)');

/* ── MPLADS ───────────────────────────────────────────────────────────── */
export const cr = (v: number): string => '₹' + (v / 1e7).toFixed(2) + ' Cr';
const clampPct = (pct: number): number => Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));

/* A portal tile is [count?, rupees, "x.xx Crore"]: a count only when it has
   three entries; the crore string is always last. */
export function tile(doc: MpladsDoc, key: string): { count: string | null; rupees: number | null; crore: string } {
  const a = doc.tiles?.[key] ?? [];
  const rupees = a.length >= 2 ? parseFloat(String(a[a.length - 2]).replace(/,/g, '')) : NaN;
  return {
    count: a.length >= 3 ? String(a[0]) : null,
    rupees: Number.isFinite(rupees) ? rupees : null,
    crore: a.length ? String(a[a.length - 1] ?? '') : '',
  };
}

export type FundStep = { k: string; v: string; s?: string };
export type Gauge = { id: 'fun' | 'work'; pct: number; cap: string; sub: string };
export type BarRow = { label: string; value: number; pct: number; cls: '' | 'mid' | 'lo' };
export type Fund = {
  steps: FundStep[];
  gauges: Gauge[];
  panels: { k: string; rows: BarRow[] }[];
};

export function fundModel(doc: MpladsDoc): Fund {
  const allocated = tile(doc, 'Allocated Limit for Hon\'ble MPs').crore;
  const expen = tile(doc, 'Expenditure on Completed and On-going Works as on Date').crore;
  const rec = tile(doc, 'Works Recommended');
  const sanc = tile(doc, 'Works Sanctioned');
  const comp = tile(doc, 'Works Completed');
  const steps: FundStep[] = [
    { k: 'Allocated limit', v: allocated },
    { k: 'Recommended', v: rec.count ?? '', s: rec.crore },
    { k: 'Sanctioned', v: sanc.count ?? '', s: sanc.crore },
    { k: 'Completed', v: comp.count ?? '', s: comp.crore },
    { k: 'Expenditure', v: expen },
  ];
  const gauges: Gauge[] = [
    { id: 'fun', pct: clampPct(100 * (parseFloat(expen) / parseFloat(allocated))), cap: 'Fund utilised', sub: `${expen} of ${allocated}` },
    { id: 'work', pct: clampPct(100 * (parseFloat(comp.count || '0') / parseFloat(rec.count || '1'))), cap: 'Works completed', sub: `${comp.count ?? ''} of ${rec.count ?? ''}` },
  ];

  /* Each bar is its amount's share of the total recommended (the Works
     Recommended tile, in rupees). Without that total no bar is drawn. */
  const ch = doc.charts ?? {};
  const num = (o: Record<string, number | string> | undefined, k: string): number => Number(o?.[k]) || 0;
  const loc = ch['Location wise Development Work Recommendation'];
  const st = ch['Development Work Recommendation Status'];
  const cat = ch['Work Category wise Development Work Recommendation'];
  const total = rec.rupees;
  const row = (label: string, value: number, cls: BarRow['cls'] = ''): BarRow =>
    ({ label, value, pct: total ? clampPct(100 * value / total) : 0, cls });
  return {
    steps,
    gauges,
    panels: [
      { k: 'Location', rows: [row('🏙️ Urban', num(loc, 'Urban')), row('🌾 Rural', num(loc, 'Rural'))] },
      { k: 'Status', rows: [
        row('⏳ Unsanctioned', num(st, 'Unsanctioned')),
        row('🚧 On going', num(st, 'On Going'), 'mid'),
        row('✅ Completed', num(st, 'Completed'), 'lo'),
      ] },
      { k: 'Category', rows: [row('Normal / others', num(cat, 'Normal and Others'))] },
    ],
  };
}

/* ── works ledger ─────────────────────────────────────────────────────── */
export const WORK_FILTERS = ['All', 'Pending', 'Partially', 'Completed'] as const;
export type WorkFilter = typeof WORK_FILTERS[number];

export function stageKey(stage: string | undefined): 'partial' | 'done' | 'pending' {
  const s = (stage || '').toLowerCase();
  if (s.includes('partially')) return 'partial';
  if (s.includes('complete')) return 'done';
  return 'pending';
}
export const stageLabel = (stage: string | undefined): string => titleCase((stage || '').replace(/^work\s+/, ''));

/* A filter matches on the stage's own words, so "Completed" also takes
   "Work partially Completed", as the portal's wording does. */
export const filterWorks = (works: readonly Work[], filter: WorkFilter): Work[] =>
  filter === 'All' ? [...works] : works.filter(w => (w.stage || '').toLowerCase().includes(filter.toLowerCase()));

export const WORKS_PAGE = 5;
export const QUESTIONS_PAGE = 10;

/* One page of rows: the requested page clamped into range, its rows, and the
   page count (at least 1). */
export function pageOf<T>(rows: readonly T[], page: number, size: number): { page: number; count: number; rows: T[] } {
  const count = Math.max(1, Math.ceil(rows.length / size));
  const p = Math.max(0, Math.min(page, count - 1));
  return { page: p, count, rows: rows.slice(p * size, p * size + size) };
}

/* ── the Lok Sabha record ─────────────────────────────────────────────── */
export const GOOD_ATTENDANCE = 85;

export function recordModel(par: ParliamentDoc) {
  const att = par.attendance ?? {};
  const attPct = att.totalDays ? 100 * (att.signedDays ?? 0) / att.totalDays : 0;
  const questions = (par.questions ?? []).map(q => ({
    ...q, subject: String(q.subject || '').trim(), ministry: String(q.ministry || '').trim(),
  }));
  const starred = questions.filter(q => q.type === 'STARRED').length;
  return {
    attPct,
    attGood: attPct >= GOOD_ATTENDANCE,
    signedDays: att.signedDays,
    totalDays: att.totalDays,
    bills: par.bills ?? [],
    questions,
    starred,
    unstarred: questions.length - starred,
  };
}

export const QUESTION_FILTERS = ['All', 'Starred', 'Unstarred'] as const;
export type QuestionFilter = typeof QUESTION_FILTERS[number];
export const filterQuestions = <T extends { type?: string }>(qs: readonly T[], filter: QuestionFilter): T[] =>
  filter === 'All' ? [...qs] : qs.filter(q => q.type === filter.toUpperCase());

/* "12.08.2026" → "12 Aug 2026"; anything else unchanged. */
export function fmtDate(s: string | undefined): string {
  const m = String(s || '').match(/(\d{2})\.(\d{2})\.(\d{4})/);
  return m ? `${+m[1]} ${MONTHS[+m[2] - 1]} ${m[3]}` : (s ?? '');
}

/* The minister's letterhead (name line, then a bracketed line) is split off the
   reply, so the clamped preview shows the reply itself. */
export function splitReply(rt: string | undefined): { who: string; body: string } {
  const lines = String(rt || '').split('\n').map(l => l.trim()).filter(Boolean);
  if (lines.length >= 2 && /^\([^)]*\)$/.test(lines[1])) return { who: lines[0] + ' ' + lines[1], body: lines.slice(2).join('\n') };
  return { who: '', body: lines.join('\n') };
}

/* An answer is shown only when its body is more than a fragment. */
export function answerOf(rt: string | undefined): { label: string; body: string } | null {
  const r = splitReply(rt);
  if (!r.body || r.body.length <= 40) return null;
  return { label: r.who ? 'Answer · ' + titleCase(r.who) : 'Answer', body: r.body };
}

/* ── assembly seats ───────────────────────────────────────────────────── *
 * null when the state's assembly geometry is not mapped; otherwise the seats
 * inside this Lok Sabha seat, in seat-number order. The join is the seat's
 * number (an assembly seat's pcno is its Lok Sabha seat's ls_seat_code), never
 * the name: the assembly file holds two names cut short ("JANJGIR-CHAMPA (SC"). */
export function assemblySeats(topo: AcTopo | null, seat: PcGeomProps): AcGeomProps[] | null {
  const acs = topo?.objects?.acs;
  if (!acs) return null;
  const code = String(seat.ls_seat_code ?? '');
  return (acs.geometries ?? [])
    .map(g => g.properties)
    .filter((p): p is AcGeomProps => !!p && code !== '' && String(p.pcno ?? '') === code)
    .sort((a, b) => (a.no || 0) - (b.no || 0));
}
