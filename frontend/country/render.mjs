// The generic national-result page: one country's national records in, one HTML
// page out. Pure functions, no DOM, no country named: everything it prints comes
// from the record (harvest/national_record.py), which backend/d1/export_national.py wrote
// back out of D1, and from D1's country and publisher rows.
//
// It is the page for a country whose voters cast one ballot in single-member seats
// (the record's house.system is 'fptp'). A record of any other system is refused
// (`unsupported`): how a list or a second ballot is shown is not decided here.
import { ICON } from '../lib/icon.ts';

export const ROOT = '/elections/';
export const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const nf = (n) => new Intl.NumberFormat('en-GB').format(n);
const pct = (n, of) => (of > 0 ? `${(100 * n / of).toFixed(1)}%` : '');
const day = (iso) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${iso}T00:00:00Z`));

/** The systems this page draws, as it names them. */
export const SYSTEMS = { fptp: 'first past the post' };
const STATUS = { certified: 'official result', declared: 'declared result, not yet official' };
/** Published totals a record may carry, as the page labels them; any other key is printed as written. */
const TOTALS = { electorate: 'Electorate', valid_votes: 'Valid votes', invalid_votes: 'Invalid votes' };

/** Why this page cannot draw a record, or null. */
export function unsupported(record) {
  if (!(record.house.system in SYSTEMS)) return `electoral system ${record.house.system}`;
  if (record.contests.some((c) => c.elected.length !== 1)) return 'a seat that returns other than one member';
  return null;
}

/**
 * A record's result by party: [{code, name, abbreviation, seats, votes, candidates}],
 * most seats first (most votes, then the code, break a tie), and the votes counted
 * for every candidate.
 */
export function byParty(record) {
  const rows = new Map(record.parties.map((p) => [p.code, { code: p.code, name: p.name, abbreviation: p.abbreviation ?? p.code, colour: p.colour ?? null, seats: 0, votes: 0, candidates: 0 }]));
  let votes = 0;
  for (const c of record.contests) {
    for (const k of c.candidacies) {
      const row = rows.get(k.party);
      row.votes += k.votes;
      row.candidates += 1;
      votes += k.votes;
    }
    for (const e of c.elected) rows.get(e.party).seats += 1;
  }
  const parties = [...rows.values()].filter((r) => r.candidates > 0)
    .sort((a, b) => b.seats - a.seats || b.votes - a.votes || (a.code < b.code ? -1 : 1));
  return { parties, votes, seats: record.contests.reduce((n, c) => n + c.elected.length, 0) };
}

/**
 * Each seat's line: its member, their votes, share of the seat's votes and lead over the
 * next candidate, and every candidate who stood there, in the record's order.
 */
export function seatRows(record) {
  const regions = new Map(record.regions.map((r) => [r.code, r.name]));
  const parties = new Map(record.parties.map((p) => [p.code, p]));
  return record.contests.map((c) => {
    const total = c.candidacies.reduce((n, k) => n + k.votes, 0);
    const member = c.elected[0];
    const won = c.candidacies.find((k) => k.candidate === member.member && k.party === member.party);
    const next = Math.max(-1, ...c.candidacies.filter((k) => k !== won).map((k) => k.votes));
    const party = parties.get(member.party);
    return {
      seat: c.seat.name, region: regions.get(c.seat.region) ?? c.seat.region, member: member.member,
      party: party.name, abbreviation: party.abbreviation ?? party.code,
      votes: won.votes, total, lead: next < 0 ? null : won.votes - next,
      candidates: c.candidacies.map((k) => ({ name: k.candidate, party: parties.get(k.party).name, abbreviation: parties.get(k.party).abbreviation ?? k.party, votes: k.votes })),
    };
  }).sort((a, b) => a.seat.localeCompare(b.seat, 'en'));
}

const TOKENS = ['var(--text)', 'var(--text-muted)'];
const swatch = (p, i) => p.colour || TOKENS[i] || 'var(--line-strong)';

function partyTable(rows, votes, seats, unit) {
  const tr = (p) => `<tr><th scope="row">${esc(p.name)}${p.abbreviation !== p.name ? ` <span class="ab">${esc(p.abbreviation)}</span>` : ''}</th><td>${nf(p.seats)}</td><td>${nf(p.votes)}</td><td>${pct(p.votes, votes)}</td><td>${nf(p.candidates)}</td></tr>`;
  const head = `<thead><tr><th scope="col">Party</th><th scope="col">${unit}</th><th scope="col">Votes</th><th scope="col">Share of votes</th><th scope="col">Candidates</th></tr></thead>`;
  const won = rows.filter((p) => p.seats > 0), none = rows.filter((p) => p.seats === 0);
  const rest = none.length ? `<details class="more"><summary>${nf(none.length)} more that won no seat</summary>
<div class="scroll"><table class="tbl"><caption class="vh">Parties and other candidates that won no seat</caption>${head}<tbody>
${none.map(tr).join('\n')}
</tbody></table></div></details>` : '';
  return `<div class="scroll"><table class="tbl"><caption class="vh">Seats and votes by party</caption>${head}<tbody>
${won.map(tr).join('\n')}
</tbody><tfoot><tr><th scope="row">All candidates</th><td>${nf(seats)}</td><td>${nf(votes)}</td><td></td><td>${nf(rows.reduce((n, p) => n + p.candidates, 0))}</td></tr></tfoot></table></div>
${rest}`;
}

const short = (c) => `<abbr title="${esc(c.party)}">${esc(c.abbreviation)}</abbr>`;

function candidateList(r) {
  const li = r.candidates.map((c) => `<li><span data-q>${esc(c.name)}</span> ${short(c)} ${nf(c.votes)} · ${pct(c.votes, r.total)}</li>`).join('');
  const n = r.candidates.length;
  return `<details class="cands"><summary>${nf(n)} ${n === 1 ? 'candidate' : 'candidates'}</summary><ol>${li}</ol></details>`;
}

function seatTable(rows, id) {
  const body = rows.map((r) => `<tr><th scope="row"><span data-q>${esc(r.seat)}</span>${candidateList(r)}</th><td data-q>${esc(r.region)}</td><td data-q>${esc(r.member)}</td><td data-q="${esc(r.party)}">${short(r)}</td><td>${nf(r.votes)}</td><td>${pct(r.votes, r.total)}</td><td>${r.lead == null ? '' : nf(r.lead)}</td></tr>`).join('\n');
  return `<div class="find" hidden><label for="q-${id}">Find a seat, candidate or winning party</label><input id="q-${id}" type="search" autocomplete="off" spellcheck="false" data-filter="t-${id}"><output role="status"></output></div>
<div class="scroll"><table class="tbl seats" id="t-${id}"><caption class="vh">Every seat, the member it returned and every candidate who stood</caption>
<thead><tr><th scope="col">Seat</th><th scope="col">Region</th><th scope="col">Member returned</th><th scope="col">Party</th><th scope="col">Votes</th><th scope="col">Share</th><th scope="col">Lead</th></tr></thead><tbody>
${body}
</tbody></table></div>`;
}

const CHECKS = { match: 'agrees' };

/** Where the record comes from: its source, each table it was checked against, and its licence. */
function sources(record, publishers, dataHref) {
  const name = (block) => esc(publishers[block.publisher] ?? block.publisher);
  const file = (block) => `<a href="${esc(block.url)}">${esc(new URL(block.url).pathname.split('/').pop() || block.url)}</a>`;
  const fetched = (block) => `fetched ${day(block.fetched_at.slice(0, 10))}, sha256 <code>${esc(block.sha256)}</code>`;
  const checks = record.cross_checks.map((c) => {
    const second = record.sources[c.second];
    return `<li><strong>${file(second)}</strong>, ${name(second)}: ${esc(CHECKS[c.outcome] ?? c.outcome)}. ${esc(c.detail)} <span class="fine">${fetched(second)}</span></li>`;
  }).join('\n');
  return `<section class="src" aria-labelledby="h-src-${record.election.year}">
<h3 id="h-src-${record.election.year}">Source and licence</h3>
<p>Source: <strong>${file(record.source)}</strong>, ${name(record.source)}. <span class="fine">${fetched(record.source)}</span></p>
<p>${esc(record.note)}</p>
<p>Before it was published here, the source was compared with ${record.cross_checks.length === 1 ? 'a second official table' : `${record.cross_checks.length} other official tables`}:</p>
<ul>
${checks}
</ul>
<p class="lic">${esc(record.licence.attribution)} <a href="${esc(record.licence.url)}">${esc(record.licence.name)}</a>.</p>
<p><a href="${esc(dataHref)}">The whole record, every candidate in every seat (JSON)</a></p>
</section>`;
}

/** One election's section. */
export function section(record, publishers, dataHref) {
  const { parties, votes, seats } = byParty(record);
  const e = record.election;
  const title = `${e.label ? e.label : record.house.name} general election, ${e.year}`;
  const when = e.held_from === e.held_to ? `Polling day ${day(e.held_from)}` : `Polled ${day(e.held_from)} to ${day(e.held_to)}`;
  const won = parties.filter((p) => p.seats > 0);
  const bar = won.map((p, i) => `<i style="--sw:${swatch(p, i)};width:${(p.seats / seats * 100).toFixed(2)}%"></i>`).join('');
  const lead = won.slice(0, 2).map((p, i) => `<div><dt><i style="--sw:${swatch(p, i)}"></i>${i ? 'Next' : 'Most seats'}</dt><dd>${esc(p.name)}, ${nf(p.seats)} of ${nf(seats)} · ${pct(p.votes, votes)} of votes</dd></div>`).join('');
  const totals = Object.entries(record.totals ?? {}).filter(([k]) => k in TOTALS)
    .map(([k, v]) => `<div><dt>${TOTALS[k]}</dt><dd>${nf(v)}</dd></div>`).join('');
  return `<section class="el" aria-labelledby="h-${e.year}">
<h2 id="h-${e.year}">${esc(title)}</h2>
<p class="meta">${esc(when)} · ${nf(seats)} seats · ${SYSTEMS[record.house.system]} · ${STATUS[e.status]}</p>
<div class="seatbar" role="img" aria-label="${esc(won.map((p) => `${p.name} ${p.seats}`).join(', '))} of ${seats} seats">${bar}</div>
<dl class="res">${lead}</dl>
${totals ? `<dl class="tot">${totals}</dl>` : ''}
<h3>Seats and votes by party</h3>
${partyTable(parties, votes, seats, 'Seats')}
<h3>Every seat</h3>
${seatTable(seatRows(record), e.year)}
${sources(record, publishers, dataHref)}
</section>`;
}

// Client: the seat filter. Without script the whole table shows and the field stays hidden.
export const CLIENT = String.raw`
for (const find of document.querySelectorAll('.find')) {
  const input = find.querySelector('input'), out = find.querySelector('output');
  const rows = [...document.getElementById(input.dataset.filter).tBodies[0].rows].map((tr) => [tr, [...tr.querySelectorAll('[data-q]')].map((el) => (el.textContent + ' ' + el.dataset.q).toLowerCase()).join(' | ')]);
  find.hidden = false;
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    let n = 0;
    for (const [tr, text] of rows) { tr.hidden = !!q && !text.includes(q); if (!tr.hidden) n++; }
    out.textContent = q ? n + ' of ' + rows.length + ' seats' : '';
  });
}
`;

export const CSS = `
@font-face{font-family:"Newsreader";src:url(${ROOT}fonts/newsreader.woff2) format("woff2");font-weight:400 500;font-style:normal;font-display:swap}
:root{--pad:clamp(16px,3.4vw,56px)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--surface);color:var(--text);font-family:var(--font-serif);font-optical-sizing:auto;font-size:18px;line-height:1.55;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
h1,h2,h3,p,ul,dl,dd{margin:0}a{color:inherit}abbr[title]{text-decoration:none}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.bar{display:flex;align-items:center;justify-content:space-between;gap:8px 16px;padding:20px var(--pad);font-size:16px}
.bar>site-slot{flex:0 1 auto;min-width:0}
:where(.bar) :where(ol,ul){margin:0;padding:0;list-style:none}
.bar .back{text-decoration:none}.bar .back:hover{text-decoration:underline}
site-theme-picker{font-size:15px;min-height:24px}
main{padding:24px var(--pad) 0;max-width:1180px}
h1{font-size:clamp(44px,5.6vw,88px);line-height:.98;letter-spacing:-.035em;font-weight:500}
.el{margin-top:40px}
h2{font-size:clamp(26px,3vw,36px);line-height:1.1;letter-spacing:-.02em;font-weight:500}
h3{font-size:20px;font-weight:500;margin-top:40px}
.meta{font-size:16px;color:var(--text-muted);margin-top:8px}
.seatbar{display:flex;height:14px;margin-top:20px;background:var(--line-strong);max-width:720px}.seatbar i{display:block;background:var(--sw);box-shadow:inset -1px 0 var(--surface)}
.res,.tot{margin-top:12px;display:grid;gap:4px;font-size:17px;max-width:720px}
.res div,.tot div{display:grid;grid-template-columns:8em minmax(0,1fr);gap:8px;align-items:baseline}
.res dt,.tot dt{color:var(--text-muted)}.res dt i{display:inline-block;width:10px;height:10px;margin-right:6px;background:var(--sw)}
.tot{margin-top:20px}
.scroll{overflow-x:auto;margin-top:12px;background:var(--card)}
.tbl{border-collapse:collapse;width:100%;font-size:16px}
.tbl th,.tbl td{padding:8px 14px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}
.tbl th:first-child,.tbl td:first-child{text-align:left;white-space:normal}
.tbl.seats td:nth-child(2),.tbl.seats td:nth-child(3),.tbl.seats td:nth-child(4),.tbl.seats th:nth-child(2),.tbl.seats th:nth-child(3),.tbl.seats th:nth-child(4){text-align:left}
.tbl thead th{font-weight:400;color:var(--text-muted);font-size:14px;border-bottom:1px solid var(--line-strong)}
.tbl tbody th,.tbl tfoot th{font-weight:400}.tbl tfoot th,.tbl tfoot td{border-bottom:0;border-top:1px solid var(--line-strong);color:var(--text-muted)}
.ab{color:var(--text-muted);font-size:14px;margin-left:6px}
.cands{font-size:14px}.cands summary{cursor:pointer;color:var(--text-muted)}.cands ol{margin:6px 0 0;padding-left:1.4em;min-width:16em}
.more{margin-top:12px;font-size:16px}.more summary{cursor:pointer;color:var(--text-muted)}
.find{margin-top:12px;display:grid;gap:6px;max-width:420px}.find label{font-size:16px}
.find input{font:inherit;font-size:18px;padding:10px 12px;background:var(--card);color:var(--text);border:2px solid var(--line-strong);border-radius:0;width:100%}
.find input:focus{border-color:var(--text);outline:none}.find output{font-size:15px;color:var(--text-muted);min-height:1.4em}
.src{font-size:16px;color:var(--text-body);max-width:78ch}.src p,.src ul{margin-top:10px}.src ul{padding-left:1.2em}.src li+li{margin-top:8px}
.src strong{font-weight:500}.fine{display:block;font-size:14px;color:var(--text-muted)}
code{font-family:var(--font-mono);font-size:12px;overflow-wrap:anywhere}
.foot{padding:80px var(--pad) 40px;font-size:15px;color:var(--text-muted);display:flex;gap:8px 24px;flex-wrap:wrap}
@media (max-width:760px){.bar{flex-wrap:wrap}.bar>site-slot{flex-basis:100%}}
`;

/**
 * The country's page. `country` is D1's row ({code, name, slug}) with `publishers`
 * ({publisher id: name}); `records` is [{record, href}] where href is the record's
 * file under the page; the newest election comes first.
 */
export function page(country, records, { fallbackCss }) {
  const ordered = [...records].sort((a, b) => b.record.election.year - a.record.election.year
    || (a.record.house.id < b.record.house.id ? -1 : 1));
  for (const { record } of ordered) {
    const why = unsupported(record);
    if (why) throw new Error(`${record.path}: the national-result page does not draw ${why}`);
  }
  const first = ordered[0].record;
  const credits = [...new Set(ordered.map(({ record }) => record.licence.attribution))].map((a) => `<span>${esc(a)}</span>`).join('');
  return `<!DOCTYPE html><html lang="en"><head><meta charSet="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(country.name)}: Election Atlas</title>
<meta name="description" content="${esc(country.name)}: the ${first.election.year} ${esc(first.house.name)} general election result, seat by seat, from ${esc(country.publishers[first.source.publisher] ?? first.source.publisher)}.">
<link rel="canonical" href="${ROOT}${country.slug}/">
<link rel="icon" href="${ICON}">
<link rel="preload" href="${ROOT}fonts/newsreader.woff2" as="font" type="font/woff2" crossorigin>
<style>${fallbackCss.trim()}
${CSS.trim()}</style>
</head>
<body>
<header class="bar"><site-slot name="site-path" data-tail="${esc(JSON.stringify([{ label: country.name }]))}"><a class="back" href="${ROOT}">← Election Atlas</a></site-slot><site-theme-picker hide-label=""></site-theme-picker></header>
<main>
<h1>${esc(country.name)}</h1>
${ordered.map(({ record, href }) => section(record, country.publishers, href)).join('\n')}
</main>
<footer class="foot"><a href="${ROOT}">← Election results, by country</a>${credits}<span>Type: Newsreader (SIL Open Font License).</span></footer>
<script type="module">${CLIENT.trim()}</script>
</body>
</html>
`;
}
