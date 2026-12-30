// The generic national-result page, fed the committed excerpt of the United
// Kingdom's 2024 record (seven real constituencies). Each test puts that record
// through one function; none shows the whole election, or the page in a browser.
//
//   npm run test:country
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { build, checkCountries } from './build.mjs';
import { CLIENT, byParty, esc, page, seatRows, unsupported } from './render.mjs';

const fixtures = join(fileURLToPath(new URL('.', import.meta.url)), '../../countries/GB/tests/fixtures');
const [entry] = JSON.parse(readFileSync(join(fixtures, 'manifest.json'), 'utf8')).records;
const record = JSON.parse(readFileSync(join(fixtures, 'bucket', entry.key), 'utf8'));
const country = { code: 'GB', name: 'United Kingdom', slug: 'united-kingdom', publishers: { 'gb-parliament': 'UK Parliament' } };
const draw = () => page(country, [{ record, href: `data/${record.path}` }], { fallbackCss: '' });

const scratch = mkdtempSync(join(tmpdir(), 'country-test-'));
after(() => rmSync(scratch, { recursive: true, force: true }));

test('every candidate of every seat is on the page, with their votes', () => {
  const html = draw();
  const names = record.contests.flatMap((c) => c.candidacies.map((k) => k.candidate));
  assert.equal(html.match(/<li><span data-q>/g).length, names.length);
  for (const name of names) assert.ok(html.includes(`<li><span data-q>${esc(name)}</span>`), name);
  for (const r of seatRows(record)) assert.equal(r.candidates.length, record.contests.find((c) => c.seat.name === r.seat).candidacies.length);
});

/** The page's own filter script run over its seat table; returns what a typed query leaves showing. */
function filter(html) {
  const text = (s) => s.replace(/<[^>]*>/g, '').replace(/&amp;/g, '&');
  const rows = html.match(/<tbody>[\s\S]*?<\/tbody>/g).at(-1).split('\n').filter((l) => l.startsWith('<tr>')).map((line) => {
    const cells = [...line.matchAll(/<(span|td) data-q(?:="([^"]*)")?>([\s\S]*?)<\/\1>/g)]
      .map((m) => ({ dataset: { q: text(m[2] ?? '') }, textContent: text(m[3]) }));
    return { hidden: false, querySelectorAll: () => cells };
  });
  let typed;
  const input = { value: '', dataset: { filter: 'seats' }, addEventListener: (_, fn) => { typed = fn; } };
  const out = { textContent: '' };
  const find = { hidden: true, querySelector: (s) => (s === 'input' ? input : out) };
  new Function('document', CLIENT)({ querySelectorAll: () => [find], getElementById: () => ({ tBodies: [{ rows }] }) });
  return (query) => {
    input.value = query;
    typed();
    return rows.filter((r) => !r.hidden).length;
  };
}

test('the seat filter finds a winning party by its full name and by its abbreviation', () => {
  const show = filter(draw());
  for (const r of seatRows(record)) {
    const won = seatRows(record).filter((s) => s.party === r.party).length;
    assert.ok(show(r.party) >= won, r.party);
    assert.ok(show(r.abbreviation) >= won, r.abbreviation);
  }
  assert.equal(show('no such party'), 0);
  assert.equal(show(''), record.contests.length);
});

test('the page places the shared site path, with its own crumb, and the theme picker', () => {
  const html = draw();
  assert.match(html, /<site-slot name="site-path" data-tail="\[\{&quot;label&quot;:&quot;United Kingdom&quot;\}\]"><a class="back" href="\/elections\/">/);
  assert.match(html, /<site-theme-picker hide-label=""><\/site-theme-picker>/);
});

test('seats and votes are added up from the contests', () => {
  const { parties, votes, seats } = byParty(record);
  assert.equal(seats, record.contests.length);
  assert.equal(votes, record.contests.reduce((n, c) => n + c.candidacies.reduce((m, k) => m + k.votes, 0), 0));
  assert.equal(parties.reduce((n, p) => n + p.seats, 0), seats);
});

test('the page cites the source, the licence and its statement', () => {
  const html = draw();
  assert.ok(html.includes(record.licence.attribution));
  assert.ok(html.includes(`<a href="${record.licence.url}">${record.licence.name}</a>`));
  assert.ok(html.includes(record.source.url) && html.includes(record.source.sha256));
});

test('a system or a seat the page does not draw is refused', () => {
  assert.equal(unsupported(record), null);
  assert.match(unsupported({ ...record, house: { ...record.house, system: 'mmp' } }), /mmp/);
  const two = { ...record.contests[0], elected: [...record.contests[0].elected, ...record.contests[0].elected] };
  assert.match(unsupported({ ...record, contests: [two] }), /other than one member/);
});

test('the builder writes the page once and refuses a page that is already there', () => {
  const site = mkdtempSync(join(scratch, 'site-'));
  const data = join(site, 'elections', country.slug, 'data', record.path);
  mkdirSync(dirname(data), { recursive: true });
  writeFileSync(data, JSON.stringify(record));
  const countries = [{ ...country, records: [record.path] }];
  assert.deepEqual(build({ countries, site }), [country.slug]);
  assert.throws(() => build({ countries, site }), /already has a page/);
});

test('planted: synthetic provenance, another country\'s record and a reserved address are refused', () => {
  const site = mkdtempSync(join(scratch, 'site-'));
  const data = join(site, 'elections', country.slug, 'data', record.path);
  mkdirSync(dirname(data), { recursive: true });
  writeFileSync(data, JSON.stringify({ ...record, provenance: 'synthetic' }));
  assert.throws(() => build({ countries: [{ ...country, records: [record.path] }], site }), /provenance is "synthetic"/);
  assert.throws(() => checkCountries([{ ...country, records: ['national/JP/x.json'] }]), /not a national record of GB/);
  assert.throws(() => checkCountries([{ ...country, slug: 'cards', records: [record.path] }]), /path of the/);
});
