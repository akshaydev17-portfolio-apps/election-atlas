'use client';
/* One member of Parliament: their seat and who holds it, their MPLADS fund and
   works, their Parliament record, and the assembly seats under the constituency.
   Each section stands on its own: the MPLADS file exists for some constituencies
   only, and availability.json says which, so a missing one shows "not available
   yet" and never stops the rest of the page.
   The fund record comes from the documents the fund Harvester publishes, when
   this environment has one for the seat: every account the eSAKSHI portal has for
   it in this term, each under the name the portal gives it, or that the portal
   has none. Where it has none, or the one it has cannot be read, the record
   committed to the repository is shown, for the seats that have one.
   Who holds the seat comes from the roster the Parliament-record Harvester
   publishes, when this environment has one: the sitting member and party as the
   Lok Sabha's member list gives them, or that the seat has no sitting member.
   With no roster the page names the 2024 winner, and says that is who it names.
   The Parliament record is the sitting member's, from the documents the same
   Harvester publishes, when this environment has them: attendance from the registers, the private members'
   bills attributed to the member, and the questions asked, each in a section of
   its own. They are read when a visitor arrives, from the bucket through the
   Worker: a section whose document cannot be read says it is not available
   right now, and the rest of the page is unaffected. Where nothing published can
   be shown, the page shows the record collected by hand, for the few seats whose
   file the build has, as it did before there was a Harvester (lib/mp.ts,
   recordShown, says which of the two a page shows).
   An address that names no seat of the state's Lok Sabha map gets none of that:
   the page says there is no such seat and lists the state's seats. */
import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { countOf, fetchOptional, fold, getListed, listed, loadAvailability, lsDetailAvailable, membersAvailable, nf, titleCase } from '@/lib/atlas';
import { BASE, DATA, pageURL } from '@/lib/base';
import { seatLink, sharedSeatKeys } from '@/lib/mla';
import {
  GOVERNMENT_BILLS, MPLADS_MISSING, MP_MANIFEST, NO_BILLS, NO_QUESTIONS, NO_RECORD_VACANT, NO_SEAT_TITLE, NO_STATE_TITLE, QUESTIONS_PAGE,
  QUESTION_FILTERS, RECORD_MISSING, WORKS_PAGE, WORK_FILTERS, answerOf, asRoster, assemblySeats, attendanceLine, attendanceModel, billsHeading,
  billsModel, caveatText, cr, docRef, filterQuestions, filterWorks, findSeat, fmtDate, fundModel, noSeatText, noStateText, pageOf, parseQuery,
  questionsModel, readOn, recordData, recordKinds, recordModel, recordShown, resolveMember, rosterRef, seatHolder, seatKey, seatsHeading,
  sectionUnavailable, sessionsText, stageKey, stageLabel, stateSeats, winnerOf, FUND_UNREAD, NO_FUND_RECORD, accountLabel, asFundSeat,
  committedFundModel, fundEntry, fundRef, openingAccount,
  type AcTopo, type AttendanceModel, type BillsModel, type DetailDoc, type DocRef, type Gauge, type MembersDoc, type MpladsDoc, type ParliamentDoc,
  type PcGeomProps, type PcTopo, type QuestionFilter, type QuestionsModel, type RosterDoc, type SeatHolder, type SeatRef, type WorkFilter,
  type FundSeat,
} from '@/lib/mp';
import { partyAt } from '@/lib/parties';
import { MEMBER_YEAR } from '@/lib/state';
import type { PartiesDoc, RegionsDoc, SymbolsDoc } from '@/lib/types';
import { Monogram, OfficialPhotoLink } from './Member';
import { Pager } from './Pager';
import { SitePath } from './SitePath';

type Query = { S: string; C: string; text: string };
/* What the page has of the seat's fund record. `committed`: no published
   document to show, and the repository has a record for the seat. `absent`: this
   environment has none published for the seat (yet) and none is committed. `unread`: one is published and could not be
   read. `none`: the published document says the portal has no account for the
   seat in this term. `record`: one account or more. `key` is the document, by
   its path under the atlas root, and `index` the fund index that named it or
   that has no entry for the seat: there is none when nothing is published. */
type PublishedFund = { index?: string } & ({ state: 'absent' } | { state: 'unread' } | { state: 'none' | 'record'; key: string; doc: FundSeat });
type FundState = PublishedFund | { index?: string; state: 'committed'; doc: MpladsDoc };
/* The sitting member's Parliament record: what each section shows (null: its
   document is not published, could not be read, or is of another member), the
   documents it was read from, and when the newest of them was read. */
type Rec = {
  questions: QuestionsModel | null; attendance: AttendanceModel | null; bills: BillsModel | null;
  keys: string[];
  whole: boolean;                  // questions and attendance drawn, each from its open and its past document
  named: boolean;                  // whether the manifest names any record document for the seat
};
type Loaded = {
  seat: PcGeomProps;
  record: Rec | null;              // null with no roster, and for a seat nobody sits for
  par: ParliamentDoc | null;       // the record collected by hand, where the build has a file for the seat
  fund: FundState;
  parties: PartiesDoc;
  symbols: SymbolsDoc;
  results: DetailDoc | null;
  regionName: string;
  acTopo: AcTopo | null;
  members: MembersDoc | null;
  holder: SeatHolder | null;       // the roster's entry for this seat; null with no roster
  rosterKey: string | null;        // the roster the entry was read from, by its path under the atlas root
  listFetchedAt: string;           // when the member list that roster was built from was read
};
/* What the page shows in place of a seat: why there is none, and, when the
   state is one the atlas has, its seats to choose from. */
type Missing = { title: string; sub: string; text: string; seats: { heading: string; state: string; list: SeatRef[] } | null };
type Page = { seat: Loaded } | { missing: Missing };

const SUB = 'Parliamentary constituency';
const FUND_SOURCE = 'https://mplads.mospi.gov.in/digigov/dashboard.html';
const subOf = (regionName: string): string => `${SUB} · ${regionName} · 18th Lok Sabha`;
const unread = (text: string): Page => ({ missing: { title: 'Not loaded', sub: SUB, text, seats: null } });

/* What this environment's manifest names for a seat: the roster's entry for it,
   and the sitting member's Parliament record. Null is the ordinary answer where
   no Harvester has published (the manifest's address then answers 204, with no
   body), and the answer too for a manifest or a roster that could not be read,
   is not in the shape the Harvester writes, or has no entry for the seat: the
   page then shows what it showed before there was a roster, and never part of
   one. A record document that cannot be read leaves its section saying so. */
type Published = { rosterKey: string; fetchedAt: string; holder: SeatHolder; record: Rec | null };
const readDoc = async (ref: DocRef | null): Promise<unknown> => {
  if (!ref) return null;
  try {
    const res = await fetch(`${BASE}/${ref.key}`);
    return res.status === 200 ? await res.json() : null;
  } catch {
    return null;
  }
};
async function loadPublished(uid: string, named: Promise<unknown>): Promise<Published | null> {
  try {
    const manifest = await named;
    const ref = rosterRef(manifest);
    const roster: RosterDoc | null = ref ? asRoster(await readDoc(ref)) : null;
    const holder = roster ? seatHolder(roster, uid) : null;
    if (!ref || !roster || !holder) return null;
    const { loksabha } = roster.data;
    const mpsno = holder.sitting?.mpsno;
    if (mpsno === undefined) return { rosterKey: ref.key, fetchedAt: ref.fetchedAt, holder, record: null };
    const kinds = recordKinds(uid);
    const refs = Object.values(kinds).map(kind => ({ kind, ref: docRef(manifest, kind) }));
    const docs = await Promise.all(refs.map(async ({ kind, ref: r }) => ({ kind, ref: r, doc: await readDoc(r) })));
    const of = (...names: string[]) => docs.filter(d => names.includes(d.kind));
    const questions = questionsModel(of(kinds.questionsOpen, kinds.questionsPast).filter(d => d.ref), mpsno, loksabha);
    const attendance = attendanceModel(of(kinds.attendanceOpen, kinds.attendancePast).filter(d => d.ref), mpsno, loksabha);
    const bills = billsModel(of(kinds.bills)[0]?.doc ?? null, mpsno, loksabha);
    // the documents a section was drawn from
    const used = docs.filter(d => d.ref && recordData(d.doc, d.kind, loksabha) && (
      (questions && (d.kind === kinds.questionsOpen || d.kind === kinds.questionsPast))
      || (attendance && (d.kind === kinds.attendanceOpen || d.kind === kinds.attendancePast))
      || (bills && d.kind === kinds.bills)));
    return {
      rosterKey: ref.key, fetchedAt: ref.fetchedAt, holder,
      record: {
        questions, attendance, bills, keys: used.map(d => d.ref!.key),
        named: refs.some(r => r.ref),
        whole: !!questions && !!attendance && attendance.days + attendance.notRequired > 0 && [kinds.questionsOpen, kinds.questionsPast, kinds.attendanceOpen, kinds.attendancePast]
          .every(kind => used.some(d => d.kind === kind)),
      },
    };
  } catch {
    return null;
  }
}

/* This environment's manifest of MP documents, or null: no Harvester has
   published here (the address then answers 204, with no body), or it could not
   be read. */
async function loadManifest(): Promise<unknown> {
  try {
    const manifest = await fetch(`${DATA}${MP_MANIFEST}`);
    return manifest.status === 200 ? await manifest.json() : null;
  } catch {
    return null;
  }
}

/* The seat's fund record: the manifest names the fund index, and the index
   names the seat's document. A manifest that names no index, or an index with
   no entry for the seat, is no record published yet. Anything named that cannot
   be read as what the Harvester writes is said to be unread: the page shows no
   part of a record. */
async function loadPublishedFund(manifest: Promise<unknown>, uid: string): Promise<PublishedFund> {
  const ref = fundRef(await manifest);
  if (!ref) return { state: 'absent' };
  const unread: PublishedFund = { state: 'unread', index: ref.key };
  try {
    const index = await fetch(`${BASE}/${ref.key}`);
    if (index.status !== 200) return unread;
    const entry = fundEntry(await index.json(), uid);
    if (entry === 'absent') return { state: 'absent', index: ref.key };
    if (entry === 'unreadable') return unread;
    const part = await fetch(`${BASE}/${entry.key}`);
    if (part.status !== 200) return unread;
    const doc = asFundSeat(await part.json(), uid);
    if (!doc) return unread;
    return { state: doc.accounts.length ? 'record' : 'none', key: entry.key, doc, index: ref.key };
  } catch {
    return unread;
  }
}

/* The published record when there is one to show; else the committed one, which
   is asked for only then; else what was found of the published one. */
async function loadFund(manifest: Promise<unknown>, uid: string, committed: () => Promise<MpladsDoc | null>): Promise<FundState> {
  const published = await loadPublishedFund(manifest, uid);
  if (published.state === 'record' || published.state === 'none') return published;
  const doc = await committed();
  return doc ? { state: 'committed', doc, index: published.index } : published;
}

/* The state, then its Lok Sabha map, then the seat the address names in that
   map: only a seat found there has files to read. A file that could not be read
   is said to be so, never taken for a state or a seat that does not exist. */
async function loadMp({ S, C, text }: Query): Promise<Page> {
  const [avail, regionsRes] = await Promise.all([
    loadAvailability(DATA), fetchOptional<RegionsDoc>(`${DATA}regions.json`),
  ]);
  if (!regionsRes.ok) return unread('The atlas data could not be loaded.');
  const regionName = regionsRes.doc.regions.find(r => r.code === S)?.name;
  if (!regionName) return { missing: { title: NO_STATE_TITLE, sub: SUB, text: noStateText(S), seats: null } };

  const s = encodeURIComponent(S);
  const [pcRes, parties, symbols, coverage, results, members] = await Promise.all([
    fetchOptional<PcTopo>(`${DATA}geo/ls/${s}.json`),
    getListed<PartiesDoc>(true, `${DATA}parties.json`),
    getListed<SymbolsDoc>(true, `${DATA}parties-symbols.json`),
    getListed<{ checked?: Record<string, unknown> }>(true, `${DATA}geo/ac/coverage.json`),
    getListed<DetailDoc>(lsDetailAvailable(avail, 2024), `${DATA}results/ls/detail/2024.json`),
    getListed<MembersDoc>(membersAvailable(avail, '2024'), `${DATA}members/ls/2024.json`),
  ]);
  if (!pcRes.ok) return unread(`The Lok Sabha map of ${regionName} could not be loaded.`);
  const seat = findSeat(pcRes.doc, S, C);
  if (!seat) {
    const list = stateSeats(pcRes.doc, S);
    return { missing: {
      title: NO_SEAT_TITLE, sub: subOf(regionName), text: noSeatText(text, regionName),
      seats: { heading: seatsHeading(regionName, list.length), state: S, list },
    } };
  }

  const key = seatKey(seat, S), c = encodeURIComponent(key);
  const manifest = loadManifest();
  const [par, fund, acTopo, published] = await Promise.all([
    getListed<ParliamentDoc>(listed(avail, 'parliament', S, key), `${DATA}parliament/${s}/${c}.json`),
    loadFund(manifest, seat.unique_id, () => getListed<MpladsDoc>(listed(avail, 'mplads', S, key), `${DATA}mplads/${s}/${c}.json`)),
    getListed<AcTopo>(!!coverage?.checked?.[S], `${DATA}geo/ac/${s}.json`),
    loadPublished(seat.unique_id, manifest),
  ]);
  return { seat: {
    seat, par, fund, results, acTopo, members, regionName, record: published?.record ?? null,
    holder: published?.holder ?? null, rosterKey: published?.rosterKey ?? null, listFetchedAt: published?.fetchedAt ?? '',
    parties: parties ?? { parties: [], fallback: { name: '', colour: '#888' } },
    symbols: symbols ?? { symbols: {} },
  } };
}

export default function MpView() {
  const [query, setQuery] = useState<Query | null>(null);
  const [page, setPage] = useState<Page | null>(null);
  const data = page && 'seat' in page ? page.seat : null;
  const missing = page && 'missing' in page ? page.missing : null;
  const [accountAt, setAccountAt] = useState<number | null>(null);      // null: the account the page opens on
  const [worksFilter, setWorksFilter] = useState<WorkFilter>('All');
  const [worksPage, setWorksPage] = useState(0);
  const [qFilter, setQFilter] = useState<QuestionFilter>('All');
  const [qPage, setQPage] = useState(0);

  useEffect(() => {
    let live = true;
    const q = parseQuery(location.search);
    setQuery(q);
    // An address that was renamed (lib/mp.ts RENAMED_SEATS) opens the seat it
    // was renamed to, and the address bar then shows that seat's own address.
    if (q.text && fold(q.text) !== q.C) history.replaceState(null, '', pageURL('mp', { s: q.S, c: q.C }));
    loadMp(q).then(p => { if (live) { setAccountAt(null); setPage(p); } });
    return () => { live = false; };
  }, []);

  const member = useMemo(() => {
    if (!data) return null;
    const uid = data.seat.unique_id;
    return resolveMember({
      par: data.par, seat: data.seat,
      winner: winnerOf(data.results, uid),
      lsMember: data.members?.members?.[uid] ?? null,
      regionName: data.regionName, now: new Date(),
      holder: data.holder, listFetchedAt: data.listFetchedAt, parties: data.parties.parties,
    });
  }, [data]);

  const title = member?.constituency ?? missing?.title;
  useEffect(() => {
    if (title) document.title = `${title} — Election Atlas of India`;
  }, [title]);

  // Without site-shell the site path keeps its fallback, the way back to this
  // seat's state; its link is set here, once the query is read. A composed path
  // has no such link, so this leaves it alone.
  const path = useRef<HTMLElement>(null);
  useEffect(() => {
    if (query) path.current?.querySelector('a.back')?.setAttribute('href', pageURL('state', { s: query.S }));
  }, [query]);

  const colour = (code: string): string =>
    partyAt(data?.parties.parties ?? [], code, MEMBER_YEAR)?.colour || data?.parties.fallback?.colour || '#888';
  const symbolSrc = (code: string): string | null => {
    const f = data?.symbols.symbols?.[code]?.file;
    return f ? DATA + f : null;
  };

  /* The account shown: the sitting member's when the portal has one in that name, else the first; the reader may choose another. */
  const fundDoc = data && (data.fund.state === 'record' || data.fund.state === 'none') ? data.fund.doc : null;
  const accounts = useMemo(() => fundDoc?.accounts ?? [], [fundDoc]);
  const account = accounts.length ? accounts[Math.min(accountAt ?? openingAccount(accounts, data?.holder ?? null), accounts.length - 1)] : null;
  const committed = data?.fund.state === 'committed' ? data.fund.doc : null;
  const fund = useMemo(() => (committed ? committedFundModel(committed) : account ? fundModel(account) : null), [committed, account]);
  const works = useMemo(() => committed?.works ?? account?.works ?? [], [committed, account]);
  const fundRead = fundDoc ? readOn(fundDoc.fetchedAt) : '';
  const worksView = pageOf(filterWorks(works, worksFilter), worksPage, WORKS_PAGE);
  const record = data?.record ?? null;
  const shown = data ? recordShown({
    used: record?.keys.length ?? 0, whole: !!record?.whole, named: !!record?.named, committed: data.par, holder: data.holder,
  }) : null;
  const byHand = useMemo(() => (data?.par ? recordModel(data.par) : null), [data]);
  const hand = shown === 'committed' ? byHand : null;
  const handView = hand ? pageOf(filterQuestions(hand.questions, qFilter), qPage, QUESTIONS_PAGE) : null;
  const qView = record?.questions ? pageOf(filterQuestions(record.questions.rows, qFilter), qPage, QUESTIONS_PAGE) : null;
  const attendanceRead = record?.attendance ? readOn(record.attendance.readAt) : '';
  const acs = useMemo(() => (data ? assemblySeats(data.acTopo, data.seat) : null), [data]);
  const sharedKeys = useMemo(() => sharedSeatKeys(data?.acTopo ?? null), [data]);

  const loaded = !!data && !!member;
  const party = member?.party ?? '';
  const sym = party ? symbolSrc(party) : null;

  /* Once the address is resolved the page says which it drew, a seat's page (and
     which seat, by the map's id) or the "no such seat" one: the sweep
     (frontend/sweep/mp-pages.mjs) reads these to tell that a link opened its seat.
     It says too which roster its member and party are from, when they are from
     one, and which documents its Parliament record is from: the sweep reads them
     and holds the page to them. */
  return (
    <>
      <div className="page" data-loaded={page ? (data ? 'seat' : 'none') : undefined} data-seat={data?.seat.unique_id}
        data-roster={data?.rosterKey ?? undefined} data-record={shown === 'published' ? record!.keys.join(' ') : undefined}
        data-fund-state={data?.fund.state} data-fund-index={data?.fund.index} data-fund={fundDoc && data && 'key' in data.fund ? data.fund.key : undefined}
        data-fund-works={fundDoc ? accounts.reduce((n, a) => n + a.works.length, 0) : undefined}>
        <header className="mh">
          <SitePath
            ref={path}
            tail={[{ label: 'India', href: pageURL('') }, { label: 'State' }, { label: 'Constituency' }]}
            fallback={`<a class="back" id="back" href="${pageURL('state')}">← State</a>`}
          />
          <div className="mh-tools">
            <p className="lbl">Election Atlas of India</p>
            <site-theme-picker hide-label="" />
          </div>
        </header>
        <hr className="hair" />

        <div>
          <h1 className="title" id="p-const">{title ?? '—'}</h1>
          <p className="sub" id="p-sub">{member ? subOf(member.stateName) : missing?.sub ?? SUB}</p>
        </div>

        {missing ? (
          <>
            <div className="void" id="no-seat"><p>{missing.text}</p></div>
            {missing.seats && (
              <section className="block">
                <h3 id="seats-heading">{missing.seats.heading}</h3>
                <div className="cross ac-list" id="seat-links">
                  {missing.seats.list.map((seat, i) => (
                    <Fragment key={seat.uid}>
                      {i > 0 && <span style={{ color: 'var(--muted)' }}> · </span>}
                      <a href={pageURL('mp', { s: missing.seats!.state, c: seat.key })}>{seat.name}</a>
                    </Fragment>
                  ))}
                </div>
              </section>
            )}
          </>
        ) : (
          <>
        <div className="hero">
          <div className="portrait">
            <div className="face" id="p-face">{member?.name && <Monogram name={member.name} colour={colour(party)} />}</div>
            <span id="p-credit">{member?.name && <OfficialPhotoLink house="ls" mpsno={member.mpsno} />}</span>
          </div>
          <div className="ident">
            <div className="who" id="p-who" hidden={loaded && !member?.partyLabel}>
              <span id="p-sym">
                {party && (sym
                  ? <img className="psym" src={sym} alt={`${party} symbol`} />
                  : <span className="psym" style={{ width: 11, height: 11, borderRadius: 2, background: colour(party), display: 'inline-block' }} />)}
              </span>
              <span className="lbl" id="p-party">{member?.partyLabel ?? ''}</span>
            </div>
            <p className="name" id="p-name">{member?.nameLine ?? '—'}</p>
            <p className={member?.evidence === 'vacant' ? 'role sentence' : 'role'} id="p-role">{member?.roleLine ?? '—'}</p>
            <p className="srcrow" id="p-src">
              {member && (
                <>
                  {member.listLine && <>{member.listLine} · </>}
                  {member.evidence === 'vacant' ? 'Members' : 'Profile'}: <a className="src" href={member.profileURL} target="_blank" rel="noopener">sansad.in ↗</a>
                </>
              )}
            </p>
            {member?.result2024 && <p className="srcrow" id="p-2024">{member.result2024}</p>}
          </div>
        </div>

        <p className="caveat" id="caveat">{data && member ? caveatText(shown === 'published' ? 'published' : shown === 'committed', data.fund.state === 'record' || data.fund.state === 'committed', !!data.holder) : ''}</p>

        <section className="block">
          <h3>Development fund · MPLADS · {fundDoc?.term || '18th Lok Sabha'}</h3>
          <div id="mplads-body">
            {loaded && !fund ? (
              <div className="void">
                <p id="fund-none">{data.fund.state === 'none' ? NO_FUND_RECORD : data.fund.state === 'unread' ? FUND_UNREAD : MPLADS_MISSING}</p>
                {data.fund.state === 'none' && (
                  <p className="srcrow" id="mplads-src">
                    Source: <a className="src" href={FUND_SOURCE} target="_blank" rel="noopener">eSAKSHI MPLADS portal ↗</a>{fundRead && `, read ${fundRead}`}
                  </p>
                )}
              </div>
            ) : (
              <>
                {account && data && <p className="srcrow" id="fund-label">{accountLabel(account, data.holder)}</p>}
                {accounts.length > 1 && account && (
                  <div className="wfilters" id="fund-accounts" role="group" aria-label="Fund records the portal has for this seat">
                    {accounts.map((a, i) => (
                      <button key={a.id} type="button" className={a === account ? 'wf on' : 'wf'} aria-pressed={a === account}
                        onClick={() => { setAccountAt(i); setWorksFilter('All'); setWorksPage(0); }}>{a.name}</button>
                    ))}
                  </div>
                )}
                <p className="srcrow" id="mplads-src">
                  {fund && <>Source: <a className="src" href={FUND_SOURCE} target="_blank" rel="noopener">eSAKSHI MPLADS portal ↗</a>{fundRead && `, read ${fundRead}`}</>}
                </p>
                <div className="fund" id="fund">
                  {fund?.steps.map(f => (
                    <div className="fstep" key={f.k}>
                      <span className="k">{f.k}</span>
                      <span className="v">{f.v}{f.s && <span className="s">{f.s}</span>}</span>
                    </div>
                  ))}
                </div>
                <div className="gauges" id="gauges">
                  {fund?.gauges.map(g => <GaugeDial key={g.id} gauge={g} />)}
                </div>
                <p className="srcrow" id="where-label" style={{ marginTop: 'var(--s4)' }}>{fund ? 'Where it goes' : ''}</p>
                <div className="bd" id="bd">
                  {fund?.panels.map(p => (
                    <div className="panel" key={p.k}>
                      <span className="pk">{p.k}</span>
                      {p.rows.map(r => (
                        <div key={r.label}>
                          <div className="brow"><span className="bl">{r.label}</span><span className="bv">{cr(r.value)}</span></div>
                          <div className="bar"><i className={r.cls} style={{ width: `${r.pct}%` }} /></div>
                        </div>
                      ))}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </section>

        <section className="block" id="works-block" hidden={loaded && !fund}>
          <h3 id="works-heading">{fund ? `Works · ${works.length} recommended` : 'Works'}</h3>
          <div className="whead">
            <div className="wfilters" id="works-filters">
              {fund && WORK_FILTERS.map(f => (
                <button key={f} type="button" className={f === worksFilter ? 'wf on' : 'wf'} data-wf={f}
                  onClick={() => { setWorksFilter(f); setWorksPage(0); }}>{f}</button>
              ))}
            </div>
          </div>
          <table id="works-table">
            {fund && (
              <>
                <thead><tr><th>Work</th><th>Recommended</th><th>Stage</th><th>Date</th></tr></thead>
                <tbody>
                  {worksView.rows.map((w, i) => (
                    <tr key={`${worksFilter}-${worksView.page}-${i}`}>
                      <td>
                        <div className="wdesc">{titleCase(w.description)}</div>
                        <div className="wmeta">{titleCase(w.category)} · {titleCase(w.agency)}</div>
                      </td>
                      <td className="amt">₹{nf(w.recommended_amount || 0)}</td>
                      <td><span className={`stage ${stageKey(w.stage)}`}>{stageLabel(w.stage)}</span></td>
                      <td className="wdate">{w.recommended_date || ''}</td>
                    </tr>
                  ))}
                </tbody>
              </>
            )}
          </table>
          <Pager id="works-pager" label="Works pages" page={worksView.page} count={fund ? worksView.count : 1} onPage={setWorksPage} />
        </section>

        {loaded && shown !== 'published' && shown !== 'unavailable' ? (
          <section className="block">
            <h3>In the Lok Sabha · 18th Lok Sabha</h3>
            <div id="ls-body">
              {!hand ? (
                <div className="void"><p>{shown === 'vacant' ? NO_RECORD_VACANT : RECORD_MISSING}</p></div>
              ) : (
                <>
                  <div className="ls-stats" id="ls-stats">
                    {hand && (
                      <>
                        <div className="ls-stat">
                          <span className="ls-num" style={{ color: hand.attGood ? 'var(--good)' : 'var(--bad)' }}>{hand.attPct.toFixed(1)}%</span>
                          <span className="ls-cap">Attendance · {hand.signedDays} of {hand.totalDays} {hand.totalDays === 1 ? 'day' : 'days'}</span>
                          <div className="att-bar">
                            <span className={hand.attGood ? 'att-fill good' : 'att-fill'} style={{ width: `${hand.attPct}%` }} />
                            <span className="att-tick" style={{ left: '85%' }}><span>good ≥85%</span></span>
                          </div>
                        </div>
                        <div className="ls-stat">
                          <span className="ls-num">{hand.questions.length}</span>
                          <span className="ls-cap">Questions · {hand.unstarred} unstarred · {hand.starred} starred</span>
                        </div>
                        <div className="ls-stat">
                          <span className="ls-num">{hand.bills.length}</span>
                          <span className="ls-cap">Private member bills · all pending</span>
                        </div>
                      </>
                    )}
                  </div>
                  <div className="qhead">
                    <span className="qhead-label" id="bills-label">{hand ? `Bills · ${hand.bills.length}` : 'Bills'}</span>
                    <a className="src" href="https://sansad.in/ls/legislation/bills" target="_blank" rel="noopener">bills on sansad.in ↗</a>
                  </div>
                  <div className="bills" id="bills">
                    {hand && (hand.bills.length ? hand.bills.map((b, i) => (
                      <div className="bill" key={i}>
                        <span className="bill-no">No. {b.billNumber ?? ''}</span>
                        <div className="bill-body">
                          <span className="bill-title">{b.billName || ''}</span>
                          <span className="bill-meta">
                            {b.introducedOn || ''} · {b.status || 'Pending'} ·{' '}
                            <a className="src" href={b.sourceUrl || 'https://sansad.in/ls/legislation/bills'} target="_blank" rel="noopener">official text ↗</a>
                          </span>
                        </div>
                      </div>
                    )) : <p className="srcrow">No private member bills on hand.</p>)}
                  </div>
                  <div className="qhead">
                    <span className="qhead-label" id="q-label">{hand ? `Questions · ${hand.questions.length}` : 'Questions'}</span>
                    <a className="src" href="https://sansad.in/ls/questions/questions-and-answers" target="_blank" rel="noopener">questions on sansad.in ↗</a>
                  </div>
                  <div className="wfilters" id="q-filters">
                    {hand && QUESTION_FILTERS.map(f => (
                      <button key={f} type="button" className={f === qFilter ? 'wf on' : 'wf'} data-qf={f}
                        onClick={() => { setQFilter(f); setQPage(0); }}>{f}</button>
                    ))}
                  </div>
                  <div className="qs" id="questions">
                    {handView?.rows.map((q, i) => {
                      const ans = answerOf(q.replyText);
                      return (
                        <div className="q" key={`${qFilter}-${handView.page}-${i}`}>
                          <span className="q-type">{titleCase(q.type)}</span>
                          <div className="q-body">
                            <span className="q-title">{q.subject}</span>
                            <span className="q-meta">
                              {titleCase(q.ministry)} · {fmtDate(q.date)} ·{' '}
                              <a className="src" href={q.pdfUrl || q.sourceUrl || ''} target="_blank" rel="noopener">official Q&amp;A ↗</a>
                            </span>
                            {ans && <Answer label={ans.label} body={ans.body} />}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                  <Pager id="q-pager" label="Questions pages" page={handView?.page ?? 0} count={handView?.count ?? 1} onPage={setQPage} />
                </>
              )}
            </div>
          </section>
        ) : (
          <>
            <section className="block">
              <h3>Attendance · 18th Lok Sabha</h3>
              <div id="att-body" data-signed={record?.attendance?.signed} data-days={record?.attendance?.days}>
                {record && (record.attendance ? (
                  <>
                    <p className="srcrow">
                      Counted from the Lok Sabha’s attendance registers{record.attendance.sessions.length > 0 && `, ${sessionsText(record.attendance.sessions)}`}{attendanceRead && `, read ${attendanceRead}`} ·{' '}
                      <a className="src" href="https://sansad.in/ls/members/attendance" target="_blank" rel="noopener">attendance on sansad.in ↗</a>
                    </p>
                    <div className="ls-stats" id="ls-stats">
                      <div className="ls-stat">
                        {record.attendance.days > 0 && (
                          <span className="ls-num" style={{ color: record.attendance.good ? 'var(--good)' : 'var(--bad)' }}>{record.attendance.pct.toFixed(1)}%</span>
                        )}
                        <span className="ls-cap" id="att-line">{attendanceLine(record.attendance)}</span>
                        {record.attendance.days > 0 && (
                          <div className="att-bar">
                            <span className={record.attendance.good ? 'att-fill good' : 'att-fill'} style={{ width: `${record.attendance.pct}%` }} />
                            <span className="att-tick" style={{ left: '85%' }}><span>good ≥85%</span></span>
                          </div>
                        )}
                      </div>
                    </div>
                    {record.attendance.pending > 0 && (
                      <p className="srcrow">The register of {countOf(record.attendance.pending, 'sitting day')} is not out yet.</p>
                    )}
                  </>
                ) : <div className="void"><p>{sectionUnavailable('attendance is')}</p></div>)}
              </div>
            </section>

            <section className="block">
              <h3>Private members’ bills · 18th Lok Sabha</h3>
              <div id="bills-body" data-count={record?.bills?.rows.length}>
                {record && (record.bills ? (
                  <>
                    <div className="qhead">
                      <span className="qhead-label" id="bills-label">
                        {record.bills.rows.length ? `${billsHeading(record.bills.rows.length)} · ${record.bills.statusLine}` : 'Bills'}
                      </span>
                      <a className="src" href="https://sansad.in/ls/legislation/bills" target="_blank" rel="noopener">bills on sansad.in ↗</a>
                    </div>
                    <div className="bills" id="bills">
                      {record.bills.rows.length ? record.bills.rows.map(b => (
                        <div className="bill" key={`${b.year}-${b.number}`}>
                          <span className="bill-no">No. {b.number} of {b.year}</span>
                          <div className="bill-body">
                            <span className="bill-title">{b.title}</span>
                            <span className="bill-meta">
                              {b.introduced ? `Introduced ${fmtDate(b.introduced)}` : 'No date of introduction given'} · {b.status ?? 'No status given'} ·{' '}
                              <a className="src" href={b.text ?? 'https://sansad.in/ls/legislation/bills'} target="_blank" rel="noopener">
                                {b.text ? 'official text ↗' : 'bills on sansad.in ↗'}
                              </a>
                            </span>
                          </div>
                        </div>
                      )) : <p className="srcrow">{NO_BILLS}</p>}
                    </div>
                    <p className="srcrow" id="bills-note">{GOVERNMENT_BILLS}</p>
                  </>
                ) : <div className="void"><p>{sectionUnavailable('private members’ bills are')}</p></div>)}
              </div>
            </section>

            <section className="block">
              <h3>Questions · 18th Lok Sabha</h3>
              <div id="q-body" data-count={record?.questions?.rows.length}>
                {record && (record.questions ? (
                  <>
                    <div className="qhead">
                      <span className="qhead-label" id="q-label">
                        Questions asked: {record.questions.rows.length} · {record.questions.unstarred} unstarred · {record.questions.starred} starred
                        {' · '}{sessionsText(record.questions.sessions)}
                      </span>
                      <a className="src" href="https://sansad.in/ls/questions/questions-and-answers" target="_blank" rel="noopener">questions on sansad.in ↗</a>
                    </div>
                    {record.questions.rows.length ? (
                      <div className="wfilters" id="q-filters">
                        {QUESTION_FILTERS.map(f => (
                          <button key={f} type="button" className={f === qFilter ? 'wf on' : 'wf'} data-qf={f}
                            onClick={() => { setQFilter(f); setQPage(0); }}>{f}</button>
                        ))}
                      </div>
                    ) : <p className="srcrow">{NO_QUESTIONS}</p>}
                    <div className="qs" id="questions">
                      {qView?.rows.map(q => (
                        <div className="q" key={`${q.session}-${q.type}-${q.number}`}>
                          <span className="q-type">{titleCase(q.type)}</span>
                          <div className="q-body">
                            <span className="q-title">{q.subject}</span>
                            <span className="q-meta">
                              {titleCase(q.ministry)} · {fmtDate(q.date)} · session {q.session} ·{' '}
                              <a className="src" href={q.pdf ?? 'https://sansad.in/ls/questions/questions-and-answers'} target="_blank" rel="noopener">
                                {q.pdf ? 'official Q&A ↗' : 'questions on sansad.in ↗'}
                              </a>
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                    <Pager id="q-pager" label="Questions pages" page={qView?.page ?? 0} count={qView?.count ?? 1} onPage={setQPage} />
                  </>
                ) : <div className="void"><p>{sectionUnavailable('questions are')}</p></div>)}
              </div>
            </section>
          </>
        )}

        <section className="block">
          <h3 id="ac-heading">{acs && acs.length ? `Made of ${countOf(acs.length, 'assembly seat')}` : 'Assembly seats'}</h3>
          <div className="cross ac-list" id="ac-cross">
            {loaded && (acs === null ? 'Assembly seats unavailable for this state.'
              : !acs.length ? 'No assembly seats matched this constituency.'
              : acs.map((s, i) => (
                <Fragment key={`${s.no}-${s.ac}`}>
                  {i > 0 && <span style={{ color: 'var(--muted)' }}> · </span>}
                  <a href={pageURL('mla', { s: query?.S, ...seatLink(s, sharedKeys) })}>{s.ac}</a>
                </Fragment>
              )))}
          </div>
        </section>

        <section className="block">
          <h3>In the news</h3>
          <div className="void"><p>No news yet — the news fetcher isn't built. This section will hold a bounded, sourced list per MP once it is.</p></div>
        </section>
          </>
        )}
      </div>
      <footer className="credits"><p>Member photos: linked to sansad.in, not stored here. Party symbols: Wikimedia Commons contributors (<a href={`${DATA}parties-symbols.json`}>licences listed</a>).</p></footer>
    </>
  );
}

/* ── gauge ────────────────────────────────────────────────────────────── *
 * The needle sweeps from zero to the figure once the gauge is mostly on screen
 * (or after 600 ms regardless); with reduced motion it is set at once. */
const G_CX = 110, G_CY = 112, G_R = 74;
const ease = (t: number) => 1 - Math.pow(1 - t, 3);
const GRADIENTS = {
  fun: ['var(--good)', 'var(--caution)', 'var(--bad)'],
  work: ['var(--bad)', 'var(--caution)', 'var(--good)'],
} as const;

function GaugeDial({ gauge }: { gauge: Gauge }) {
  const el = useRef<HTMLDivElement>(null);
  const [v, setV] = useState(0);

  useEffect(() => {
    const node = el.current;
    if (!node) return;
    const target = gauge.pct / 100;
    let started = false, raf = 0;
    const start = () => {
      if (started) return;
      started = true;
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) { setV(target); return; }
      const t0 = performance.now();
      const tick = (now: number) => {
        const t = Math.min(1, (now - t0) / 1200);
        setV(target * ease(t));
        if (t < 1) raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    };
    const io = new IntersectionObserver(es => {
      if (es.some(e => e.isIntersecting)) { start(); io.disconnect(); }
    }, { threshold: 0.4 });
    io.observe(node);
    const timer = setTimeout(start, 600);
    return () => { io.disconnect(); clearTimeout(timer); cancelAnimationFrame(raf); };
  }, [gauge.pct]);

  const angle = Math.PI * (1 - v);
  const [g0, g1, g2] = GRADIENTS[gauge.id];
  return (
    <div className="gauge" ref={el} data-target={gauge.pct}>
      <svg className="g-svg" viewBox="0 0 220 124" aria-hidden="true">
        <defs>
          <linearGradient id={`gg-${gauge.id}`} x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor={g0} /><stop offset=".5" stopColor={g1} /><stop offset="1" stopColor={g2} />
          </linearGradient>
        </defs>
        <path className="g-arc" d="M 30 112 A 80 80 0 0 1 190 112" stroke={`url(#gg-${gauge.id})`} />
        <line className="g-needle" x1={G_CX} y1={G_CY} x2={G_CX + G_R * Math.cos(angle)} y2={G_CY - G_R * Math.sin(angle)} />
        <circle className="g-hub" cx={G_CX} cy={G_CY} r="4.5" />
      </svg>
      <div className="g-num"><span className="g-val">{(v * 100).toFixed(1)}</span><span className="g-unit">%</span></div>
      <div className="g-cap">{gauge.cap} · {gauge.sub}</div>
    </div>
  );
}

/* ── an answer, clamped to four lines ─────────────────────────────────── *
 * "See full answer" appears only when the clamp actually hides text (measured
 * after layout and again once the web fonts are in). Open, the answer scrolls
 * inside a fixed height with a fade at the bottom until its end is reached. */
function Answer({ label, body }: { label: string; body: string }) {
  const text = useRef<HTMLDivElement>(null);
  const [overflows, setOverflows] = useState(true);
  const [open, setOpen] = useState(false);
  const [atEnd, setAtEnd] = useState(false);

  useLayoutEffect(() => {
    let live = true;
    const measure = () => {
      const t = text.current;
      if (live && t && !t.closest('.q-ans.open')) setOverflows(t.scrollHeight > t.clientHeight + 1);
    };
    measure();
    document.fonts?.ready.then(measure);
    return () => { live = false; };
  }, [body]);

  const updateFade = () => {
    const t = text.current;
    if (t) setAtEnd(t.scrollHeight - t.scrollTop - t.clientHeight < 4);
  };
  useLayoutEffect(() => { if (open) updateFade(); }, [open]);

  return (
    <div className={'q-ans' + (open ? ' open' : '') + (atEnd ? ' at-end' : '')}>
      <span className="q-answered">{label}</span>
      <div className="q-ans-scroll">
        <div className="q-ans-text" ref={text} onScroll={updateFade}>{body}</div>
        <div className="q-ans-fade" aria-hidden="true" />
      </div>
      <button className="q-toggle" type="button" aria-expanded={open} hidden={!overflows && !open} onClick={() => setOpen(o => !o)}>
        <span className="tg" aria-hidden="true">{open ? '−' : '+'}</span>
        <span className="tl">{open ? 'Show less' : 'See full answer'}</span>
      </button>
    </div>
  );
}
