/* The member-of-Parliament page's data adapters: which seat a query names (and
   what the page says when it names none), who holds it on the page's evidence,
   the MPLADS fund and works, the Parliament record, and the assembly seats under
   the constituency. Every function takes its inputs explicitly and returns what
   the page renders; nothing here fetches or holds state. */
import { DEFAULT_STATE, countOf, fold, notAvailable, seatFold, titleCase } from './atlas.ts';
import { partyAt } from './parties.ts';
import { MEMBER_YEAR } from './state.ts';
import type { Party } from './types.ts';

/* ── the data files this page reads (fields it uses only) ─────────────── */

/* parliament/{S}/{c}.json: a member's Lok Sabha record as it was collected by hand
   from sansad.in, for the few seats that have one. The page shows it only where
   this environment has no published record for the seat (recordShown, below). */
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

/* mplads/{S}/{c}.json, the record committed to the repository for some seats:
   the eSAKSHI portal's tiles, charts and works ledger. The page shows it while
   this environment has no published document for the seat. */
export type MpladsDoc = {
  tiles?: Record<string, unknown[]>;
  charts?: Record<string, Record<string, number | string>>;
  works?: Work[];
};

/* A seat's fund document, as the fund Harvester publishes it (harvest/fund.py):
   every member row the eSAKSHI portal has for the seat with anything in this
   term is an account, with the name the portal gives the row, its tiles as
   numbers, its charts and its works. */
export type Work = {
  id?: number;
  category?: string;
  description?: string;
  agency?: string;
  recommended_amount?: number | null;
  stage?: string;
  recommended_date?: string | null;
};
export type FundCount = { works: number; rupees: number };
export type FundTiles = { allocated: number; expenditure: number; recommended: FundCount; sanctioned: FundCount; completed: FundCount };
export type FundAccount = {
  id: number;
  name: string;                       // the member's name as the portal writes it on the row
  tiles: FundTiles;
  charts: Record<string, Record<string, number>>;
  works: Work[];
};
export type FundSeat = { seat: string; term: string; accounts: FundAccount[]; fetchedAt: string };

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
export type RosterDoc = { data: { loksabha: number; seats: Record<string, unknown> } };

/* The Parliament record, from the documents the same Harvester publishes beside
   the roster. `questions/<seat id>.open` and `.past` are one member's questions
   of the latest session and of the earlier ones; `attendance.open` and `.past`
   the registers of the same sessions, for every member; `bills` every private
   members' bill of the Lok Sabha, each with the number of the member it is
   attributed to, or none. */
export type DocRef = { key: string; fetchedAt: string };
export type RecordKinds = { bills: string; attendanceOpen: string; attendancePast: string; questionsOpen: string; questionsPast: string };
export type AskedQuestion = { session: number; date: string; type: string; number: number; subject: string; ministry: string; pdf: string | null };
export type MemberBill = { number: string; year: number; title: string; introduced: string | null; status: string | null; text: string | null };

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
const DOC_KEY = /^data\/mp\/v1\/([a-z][a-z0-9-]*(?:\/[A-Z][0-9]{2}_[0-9]+)?(?:\.[a-z]+)?)\.[0-9a-f]{12}\.json$/;
const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const isText = (v: unknown): v is string => typeof v === 'string' && v.trim() !== '';

/* The document of a kind that a manifest names: its path under the atlas root
   and when what it was built from was read. null when the manifest names none,
   or names for the kind a key that is not that kind's. */
export function docRef(manifest: unknown, kind: string): DocRef | null {
  if (!isObject(manifest) || manifest.schema !== 'mp/v1' || !isObject(manifest.documents)) return null;
  const entry = Object.hasOwn(manifest.documents, kind) ? manifest.documents[kind] : null;
  if (!isObject(entry) || typeof entry.key !== 'string' || DOC_KEY.exec(entry.key)?.[1] !== kind) return null;
  return { key: entry.key, fetchedAt: typeof entry.fetched_at === 'string' ? entry.fetched_at : '' };
}

/* The roster a manifest names. */
export const rosterRef = (manifest: unknown): DocRef | null => docRef(manifest, 'roster');

/* A document of the kind it is read as, or null: its data. */
export function dataOf(doc: unknown, kind: string): Record<string, unknown> | null {
  if (!isObject(doc) || doc.schema !== 'mp/v1' || doc.kind !== kind || doc.provenance !== 'published') return null;
  return isObject(doc.data) ? doc.data : null;
}

/* A record document's data, or null when it is not of the roster's Lok Sabha. */
export function recordData(doc: unknown, kind: string, loksabha: number): Record<string, unknown> | null {
  const data = dataOf(doc, kind);
  return data && data.loksabha === loksabha ? data : null;
}

/* A document as a roster, or null when it is not one. */
export function asRoster(doc: unknown): RosterDoc | null {
  if (!isObject(doc) || doc.schema !== 'mp/v1' || doc.kind !== 'roster' || doc.provenance !== 'published') return null;
  return isObject(doc.data) && Number.isInteger(doc.data.loksabha) && isObject(doc.data.seats) ? (doc as RosterDoc) : null;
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
export function caveatText(hasRecord: boolean | 'published', hasMplads: boolean, hasRoster = false): string {
  const sources = [
    hasRecord === 'published' ? 'the Lok Sabha’s questions, attendance registers and bills (sansad.in)'
      : hasRecord ? 'the Lok Sabha record (sansad.in)' : null,
    hasMplads ? 'MPLADS (eSAKSHI portal)' : null,
  ].filter(Boolean);
  return 'Result: Election Commission of India statistical reports. ' +
    (hasRoster ? 'Sitting member and party: the Lok Sabha’s member list (sansad.in). ' : '') +
    (sources.length ? `Figures from official sources: ${sources.join(' and ')}. ` : '') +
    (hasRecord === 'published' ? 'Every question and bill links to its official document on sansad.in. '
      : hasRecord ? 'Every question and bill links to its official document. ' : '') +
    'Where a section says “not available yet”, that data has not been added.';
}

export const MPLADS_MISSING = notAvailable('this seat’s MPLADS record', 'the eSAKSHI MPLADS portal');
export const RECORD_MISSING = notAvailable('this member’s Sansad record', 'the Lok Sabha Secretariat (sansad.in)');

/* ── MPLADS ───────────────────────────────────────────────────────────── *
 * The page reads the manifest, then the fund index the manifest names, then
 * the one document that index names for the seat (harvest/sets.py). Each step
 * that is not exactly what the Harvester writes ends the reading: the page then
 * says the record is not available, and never shows part of one. */
const FUND_KEY = /^data\/mp\/v1\/fund\.[0-9a-f]{12}\.json$/;
const SEAT_ID = /^[SU]\d\d_\d{1,3}$/;
const isCount = (v: unknown): v is number => Number.isInteger(v) && (v as number) >= 0;
const isAmount = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);

/* The fund index a manifest names: its path under the atlas root. null when the
   manifest names none. */
export function fundRef(manifest: unknown): { key: string } | null {
  if (!isObject(manifest) || manifest.schema !== 'mp/v1' || !isObject(manifest.documents)) return null;
  const entry = manifest.documents.fund;
  return isObject(entry) && typeof entry.key === 'string' && FUND_KEY.test(entry.key) ? { key: entry.key } : null;
}

/* The document a fund index names for a seat, by the map's id: its path under
   the atlas root and how many works it holds. 'absent' when the index has no
   entry for the seat: no record of it has been published yet. 'unreadable'
   when the document is no fund index, or its entry does not name a document of
   that seat. */
export function fundEntry(index: unknown, uid: string): { key: string; works: number } | 'absent' | 'unreadable' {
  if (!SEAT_ID.test(uid) || !isObject(index) || index.schema !== 'mp/v1' || index.kind !== 'fund' || index.provenance !== 'published') return 'unreadable';
  if (!isObject(index.data) || !isObject(index.data.seats)) return 'unreadable';
  if (!Object.hasOwn(index.data.seats, uid)) return 'absent';
  const entry = index.data.seats[uid];
  if (!isObject(entry) || typeof entry.key !== 'string' || !isCount(entry.works)) return 'unreadable';
  const named = new RegExp(`^data/mp/v1/fund/${uid}\\.[0-9a-f]{12}\\.json$`);
  return named.test(entry.key) ? { key: entry.key, works: entry.works } : 'unreadable';
}

const asCount = (v: unknown): FundCount | null => (isObject(v) && isCount(v.works) && isAmount(v.rupees) ? { works: v.works, rupees: v.rupees } : null);
function asAccount(v: unknown): FundAccount | null {
  if (!isObject(v) || !Number.isInteger(v.id) || !isText(v.name) || !isObject(v.tiles) || !isObject(v.charts) || !Array.isArray(v.works)) return null;
  const t = v.tiles;
  const [recommended, sanctioned, completed] = [asCount(t.recommended), asCount(t.sanctioned), asCount(t.completed)];
  if (!isAmount(t.allocated) || !isAmount(t.expenditure) || !recommended || !sanctioned || !completed) return null;
  const charts: FundAccount['charts'] = {};
  for (const [title, figures] of Object.entries(v.charts)) {
    if (!isObject(figures) || !Object.values(figures).every(isAmount)) return null;
    charts[title] = figures as Record<string, number>;
  }
  if (!v.works.every(isObject)) return null;
  return { id: v.id as number, name: v.name, tiles: { allocated: t.allocated, expenditure: t.expenditure, recommended, sanctioned, completed },
    charts, works: v.works as Work[] };
}

/* A document as the fund document of the seat `uid`, or null when it is not
   one: another seat's, another kind's, or one with an account that is not in
   the shape the Harvester writes. No account at all is a document: the portal
   has no record for the seat in this term. */
export function asFundSeat(doc: unknown, uid: string): FundSeat | null {
  if (!isObject(doc) || doc.schema !== 'mp/v1' || doc.kind !== 'fund-seat' || doc.provenance !== 'published') return null;
  const data = doc.data;
  if (!isObject(data) || data.seat !== uid || !Array.isArray(data.accounts)) return null;
  const accounts = data.accounts.map(asAccount);
  if (accounts.some(a => a === null)) return null;
  const fetchedAt = isObject(doc.source) && typeof doc.source.fetched_at === 'string' ? doc.source.fetched_at : '';
  return { seat: uid, term: isText(data.term) ? data.term : '', accounts: accounts as FundAccount[], fetchedAt };
}

/* What the fund section says when it shows no record, and why. */
export const NO_FUND_RECORD = 'No fund record on the portal for this term.';
export const FUND_UNREAD = 'This seat’s MPLADS record could not be read right now. Reload the page to try again.';
export const FUND_PORTAL = 'the eSAKSHI MPLADS portal';

/* Whether two names are one person's, for the wording only: the same words, in
   any order, once titles and anything in brackets are dropped. Nothing looser:
   a member is never matched by likeness of spelling, and never because one name
   holds every word of the other, since a member who follows a parent into a seat
   can carry the parent's whole name inside their own. Two names that fail this
   are both printed, which is true whoever they are. */
const TITLES = new Set(['shri', 'smt', 'dr', 'prof', 'ms', 'mr', 'mrs', 'km', 'kumari', 'adv', 'advocate', 'sri', 'thiru', 'selvi', 'sardar', 'capt', 'col', 'justice']);
const nameWords = (name: string): string[] =>
  [...new Set(String(name).replace(/\([^)]*\)?/g, ' ').toLowerCase().split(/[^a-z]+/).filter(w => w && !TITLES.has(w)))];
export function sameName(a: string, b: string): boolean {
  const [x, y] = [nameWords(a), nameWords(b)];
  return x.length > 0 && x.length === y.length && x.every(w => y.includes(w));
}

/* Whose record an account is, in the page's words. The portal's name is always
   printed as the portal writes it; the roster only chooses the words around it.
   When the two names are not the same words the page says both and does not say
   that they are two people: two publishers can spell one member two ways. */
export function accountLabel(account: { name: string }, holder: SeatHolder | null): string {
  const of = `Fund record of ${account.name}`;
  if (!holder) return `${of}, as ${FUND_PORTAL} names the member.`;
  if (!holder.sitting) return `${of}, as ${FUND_PORTAL} names the member. The seat has no sitting member, per ${MEMBER_LIST}.`;
  if (sameName(account.name, holder.sitting.name)) return `${of}, the sitting member.`;
  return `${of}, as ${FUND_PORTAL} names the member. The sitting member, per ${MEMBER_LIST}, is ${holder.sitting.name}.`;
}

/* The account the page opens on: the sitting member's when one is, else the first. */
export function openingAccount(accounts: readonly { name: string }[], holder: SeatHolder | null): number {
  const sitting = holder?.sitting?.name;
  const at = sitting ? accounts.findIndex(a => sameName(a.name, sitting)) : -1;
  return at < 0 ? 0 : at;
}

export const cr = (v: number): string => '₹' + (v / 1e7).toFixed(2) + ' Cr';
const clampPct = (pct: number): number => Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));

/* A portal tile as the committed file holds it, [count?, rupees, "x.xx Crore"]:
   a count only when it has three entries; the crore string is always last. */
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

const CATEGORY_CHART = 'Work Category wise Development Work Recommendation';

/* The categories the portal's chart gives money to, under the portal's own
   names; when it gives none any, the first, at nought. */
const categoryRows = (cat: Record<string, number> | undefined): [string, number][] => {
  const all = Object.entries(cat ?? {});
  const spent = all.filter(([, value]) => value > 0);
  return spent.length ? spent : all.slice(0, 1);
};

export function fundModel(account: FundAccount): Fund {
  const { allocated, expenditure, recommended: rec, sanctioned: sanc, completed: comp } = account.tiles;
  const steps: FundStep[] = [
    { k: 'Allocated limit', v: cr(allocated) },
    { k: 'Recommended', v: String(rec.works), s: cr(rec.rupees) },
    { k: 'Sanctioned', v: String(sanc.works), s: cr(sanc.rupees) },
    { k: 'Completed', v: String(comp.works), s: cr(comp.rupees) },
    { k: 'Expenditure', v: cr(expenditure) },
  ];
  const gauges: Gauge[] = [
    { id: 'fun', pct: clampPct(allocated ? 100 * expenditure / allocated : 0), cap: 'Fund utilised', sub: `${cr(expenditure)} of ${cr(allocated)}` },
    { id: 'work', pct: clampPct(rec.works ? 100 * comp.works / rec.works : 0), cap: 'Works completed', sub: `${comp.works} of ${rec.works}` },
  ];
  return { steps, gauges, panels: fundPanels(account.charts, rec.rupees, categoryRows(account.charts[CATEGORY_CHART])) };
}

/* The committed record, in the portal's own crore strings. */
export function committedFundModel(doc: MpladsDoc): Fund {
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
  const charts = doc.charts ?? {};
  const normal: [string, number][] = [['Normal / others', Number(charts[CATEGORY_CHART]?.['Normal and Others']) || 0]];
  return { steps, gauges, panels: fundPanels(charts, rec.rupees, normal) };
}

/* Each bar is its amount's share of the total recommended (the Works
   Recommended tile, in rupees). Without that total no bar is drawn. */
function fundPanels(ch: Record<string, Record<string, number | string>>, total: number | null, categories: [string, number][]): Fund['panels'] {
  const num = (o: Record<string, number | string> | undefined, k: string): number => Number(o?.[k]) || 0;
  const loc = ch['Location wise Development Work Recommendation'];
  const st = ch['Development Work Recommendation Status'];
  const row = (label: string, value: number, cls: BarRow['cls'] = ''): BarRow =>
    ({ label, value, pct: total ? clampPct(100 * value / total) : 0, cls });
  return [
    { k: 'Location', rows: [row('🏙️ Urban', num(loc, 'Urban')), row('🌾 Rural', num(loc, 'Rural'))] },
    { k: 'Status', rows: [
      row('⏳ Unsanctioned', num(st, 'Unsanctioned')),
      row('🚧 On going', num(st, 'On Going'), 'mid'),
      row('✅ Completed', num(st, 'Completed'), 'lo'),
    ] },
    { k: 'Category', rows: categories.map(([label, value]) => row(label, value)) },
  ];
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

/* ── the Parliament record ────────────────────────────────────────────── *
 * Three sections, each from documents of its own, each shown only for the
 * member the roster says sits: a document of another member (the seat changed
 * hands and the next pass has not run) is no record of this one. A document
 * that is missing, unreadable or not in the shape the Harvester writes gives no
 * model, and its section says it is not available right now. */
export const GOOD_ATTENDANCE = 85;
export const NO_RECORD_VACANT = 'This seat has no sitting member, so there is no Parliament record to show.';
export const sectionUnavailable = (what: string): string => `This member’s ${what} not available right now.`;
export const NO_BILLS = 'No bill in the list could be matched to this member by name.';
export const GOVERNMENT_BILLS = 'Government bills are listed by ministry on sansad.in, not by member, so they are not shown here.';
export const NO_QUESTIONS = 'No question on record in this Lok Sabha.';

/* The kinds a seat's record is read from, as the manifest names them. */
export const recordKinds = (uid: string): RecordKinds => ({
  bills: 'bills', attendanceOpen: 'attendance.open', attendancePast: 'attendance.past',
  questionsOpen: `questions/${uid}.open`, questionsPast: `questions/${uid}.past`,
});

const isWhole = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v);
const wholes = (v: unknown): number[] | null => (Array.isArray(v) && v.every(isWhole) ? (v as number[]) : null);
const textOrNull = (v: unknown): string | null => (typeof v === 'string' && v ? v : null);
/* A link the page gives is to sansad.in over https, or is not given. */
const officialLink = (v: unknown): string | null => (typeof v === 'string' && v.startsWith('https://sansad.in/') ? v : null);

/* "sessions 1 to 9", "session 9", "sessions 2, 4 and 5": the sessions a figure is of. */
export function sessionsText(sessions: readonly number[]): string {
  const s = [...new Set(sessions)].sort((a, b) => a - b);
  if (!s.length) return 'no session';
  if (s.length === 1) return `session ${s[0]}`;
  if (s[s.length - 1] - s[0] === s.length - 1) return `sessions ${s[0]} to ${s[s.length - 1]}`;
  return `sessions ${s.slice(0, -1).join(', ')} and ${s[s.length - 1]}`;
}

export type QuestionsModel = { rows: AskedQuestion[]; starred: number; unstarred: number; sessions: number[] };

/* A member's questions, newest first, from the questions documents the
   manifest names for the seat (`doc` null when one could not be read). null
   when none of them is a document of this member, or when they give no question
   and one of them was not read. */
export function questionsModel(docs: readonly { doc: unknown; kind: string }[], mpsno: number, loksabha: number): QuestionsModel | null {
  const rows: AskedQuestion[] = [];
  const sessions: number[] = [];
  let read = 0;
  for (const { doc, kind } of docs) {
    const data = recordData(doc, kind, loksabha);
    const of = data ? wholes(data.sessions) : null;
    if (!data || data.mpsno !== mpsno || !of || !Array.isArray(data.questions)) continue;
    const found = data.questions.filter((q): q is Record<string, unknown> => isObject(q) && isWhole(q.session) && isWhole(q.number)
      && typeof q.date === 'string' && typeof q.type === 'string' && typeof q.subject === 'string' && typeof q.ministry === 'string');
    if (found.length !== data.questions.length) continue;       // never part of a document
    read++;
    sessions.push(...of);
    rows.push(...found.map(q => ({
      session: q.session as number, date: q.date as string, type: q.type as string, number: q.number as number,
      subject: (q.subject as string).trim(), ministry: (q.ministry as string).trim(), pdf: officialLink(q.pdf),
    })));
  }
  if (!read || (!rows.length && read < docs.length)) return null;
  rows.sort((a, b) => b.date.localeCompare(a.date) || a.type.localeCompare(b.type) || a.number - b.number);
  const starred = rows.filter(q => q.type === 'STARRED').length;
  return { rows, starred, unstarred: rows.length - starred, sessions: [...new Set(sessions)].sort((a, b) => a - b) };
}

export type AttendanceModel = {
  signed: number;        // sitting dates the member signed the register on (S, S*, S#)
  days: number;          // sitting dates the register asked the member to sign on
  notRequired: number;   // sitting dates marked "not required" (NR), which are in neither
  pct: number;
  good: boolean;
  pending: number;       // sitting dates whose register is not out yet
  sessions: number[];
  readAt: string;        // the newest reading of the register documents it is counted from
};
const SIGNED = ['S', 'S*', 'S#'];

/* A member's attendance from the register documents the manifest names (`doc`
   null when one could not be read). null when none of this Lok Sabha could be
   read, or when the member has no row and one could not be read. */
export function attendanceModel(docs: readonly { doc: unknown; kind: string; ref?: DocRef | null }[], mpsno: number,
  loksabha: number): AttendanceModel | null {
  let signed = 0, days = 0, notRequired = 0, rows = 0, unread = false;
  const readAt: string[] = [];
  const sessions: number[] = [];
  const counted = new Set<unknown>(), out = new Set<unknown>(), pending = new Set<unknown>();
  for (const { doc, kind, ref } of docs) {
    const data = dataOf(doc, kind);
    if (!data || !Array.isArray(data.marks) || !isObject(data.members) || !Array.isArray(data.sessions)) { unread = true; continue; }
    if (data.loksabha !== loksabha) continue;
    readAt.push(ref?.fetchedAt ?? '');
    const marks = data.marks as unknown[];
    const dates = data.sessions.flatMap(x => (isObject(x) && Array.isArray(x.dates) ? x.dates : []));
    for (const date of dates) out.add(date);
    for (const date of Array.isArray(data.pending) ? data.pending : []) pending.add(date);
    const row = Object.hasOwn(data.members, String(mpsno)) ? data.members[String(mpsno)] : null;
    if (typeof row !== 'string') continue;
    rows++;
    [...row].forEach((ch, i) => {
      const mark = ch === '-' ? null : marks[Number(ch)];
      if (typeof mark !== 'string' || counted.has(dates[i])) return;      // no row for the member on that date, or counted already
      counted.add(dates[i]);
      if (mark === 'NR') notRequired++;
      else { days++; if (SIGNED.includes(mark)) signed++; }
    });
    sessions.push(...data.sessions.flatMap(x => (isObject(x) && isWhole(x.number) && Array.isArray(x.dates) && x.dates.length ? [x.number] : [])));
  }
  if (!readAt.length || (!rows && unread)) return null;
  const pct = days ? 100 * signed / days : 0;
  const notOut = [...pending].filter(date => !out.has(date)).length;
  return { signed, days, notRequired, pct, good: pct >= GOOD_ATTENDANCE, pending: notOut, sessions: [...new Set(sessions)].sort((a, b) => a - b), readAt: readAt.sort().pop()! };
}

/* What the page says of a member's attendance, counted from the registers. */
export function attendanceLine(a: AttendanceModel): string {
  const days = (n: number): string => countOf(n, 'sitting day');
  if (!a.days) return a.notRequired ? `Not required to sign the register on any of ${days(a.notRequired)}` : 'No register with this member in it yet';
  return `Signed the register on ${a.signed} of ${days(a.days)}` + (a.notRequired ? ` · not required on ${a.notRequired} more` : '');
}

export type BillsModel = { rows: MemberBill[]; statusLine: string };

/* The private members' bills attributed to a member, newest first, and their
   statuses counted. null when the document is not a bills document. */
export function billsModel(doc: unknown, mpsno: number, loksabha: number): BillsModel | null {
  const data = recordData(doc, 'bills', loksabha);
  if (!data || !Array.isArray(data.bills)) return null;
  const all = data.bills.filter((b): b is Record<string, unknown> => isObject(b) && typeof b.number === 'string' && isWhole(b.year) && typeof b.title === 'string');
  if (all.length !== data.bills.length) return null;
  const rows = all.filter(b => b.mpsno === mpsno).map(b => ({
    number: b.number as string, year: b.year as number, title: b.title as string,
    introduced: textOrNull(b.introduced), status: textOrNull(b.status), text: officialLink(b.text),
  })).sort((a, b) => (b.introduced ?? '').localeCompare(a.introduced ?? '') || b.year - a.year || Number(b.number) - Number(a.number));
  const counts = new Map<string, number>();
  for (const b of rows) counts.set(b.status ?? '', (counts.get(b.status ?? '') ?? 0) + 1);
  const statusLine = [...counts].sort((a, b) => b[1] - a[1] || Number(!a[0]) - Number(!b[0]) || a[0].localeCompare(b[0]))
    .map(([status, n]) => (status ? `${n} ${status.toLowerCase()}` : `${n} with no status given`)).join(' · ');
  return { rows, statusLine };
}

export const billsHeading = (n: number): string => `Private members’ bills introduced: ${n}`;

/* ── which record a page shows ────────────────────────────────────────── *
 * The build has a record collected by hand for a few seats. With a roster that
 * file is the sitting member's only when it has the same member number; another
 * member's is not shown as this one's. A seat with such a file shows the
 * published record only once that record is whole (the member's questions and
 * attendance, of the latest session and of the earlier ones), so that no page
 * loses figures it showed before there was a Harvester: until then, and where
 * the Harvester has published nothing (the live site, until the job is
 * promoted), it shows the file. Any other seat shows the published record when
 * at least one of its three sections can be drawn. With neither: the seat has no
 * sitting member; or the manifest names documents for it and none could be
 * read ("not available right now"); or nothing has been added for it. */
export type RecordShown = 'published' | 'committed' | 'vacant' | 'unavailable' | 'missing';
export function recordShown(input: {
  used: number;                        // the published documents a section was drawn from
  whole: boolean;                      // whether the member's questions and attendance were drawn, open and past
  named: boolean;                      // whether the manifest names any record document for the seat
  committed: ParliamentDoc | null;     // the file of the build, when there is one
  holder: SeatHolder | null;           // the roster's entry for the seat; null without a roster
}): RecordShown {
  const { used, whole, named, committed, holder } = input;
  const sitting = holder ? holder.sitting : null;
  const own = !!committed && (!holder || (sitting !== null && String(committed.mpsno ?? '') === String(sitting.mpsno)));
  if (used > 0 && (whole || !own)) return 'published';
  if (own) return 'committed';
  if (holder && !sitting) return 'vacant';
  return named ? 'unavailable' : 'missing';
}

/* The record collected by hand (parliament/{S}/{c}.json), as the page showed it
   before there was a published one. */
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

/* "2026-08-12" (a published document's date) and "12.08.2026" (the file
   collected by hand) → "12 Aug 2026"; anything else unchanged. */
export function fmtDate(s: string | null | undefined): string {
  const iso = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (iso) return MONTHS[+iso[2] - 1] ? `${+iso[3]} ${MONTHS[+iso[2] - 1]} ${iso[1]}` : (s ?? '');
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
