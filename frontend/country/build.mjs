// Writes each country's national-result page into the assembled site, from the
// national records exported from D1 (backend/d1/export_national.py).
// backend/build_site.py runs it; by hand:
//
//   node --experimental-strip-types frontend/country/build.mjs --countries countries.json --site dist
//
// (the type stripping is for lib/icon.ts, which render.mjs reads for the tab icon)
//
// countries.json is [{code, name, slug, publishers: {id: name}, records: [path, ...]}]:
// D1's country row, the names of its publishers, and the records D1 holds for it,
// each already written at <site>/elections/<slug>/data/<path>. Writes
// <site>/elections/<slug>/index.html, and refuses to replace a page that is
// already there (a country has one page: an atlas of its own, or this one).
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { page } from './render.mjs';
import { RESERVED, fallbackCss } from '../landing/build.mjs';

const readJson = (p) => JSON.parse(readFileSync(p, 'utf8'));

/** Refuses a country the page cannot be built for; returns the list unchanged. */
export function checkCountries(countries) {
  if (!Array.isArray(countries)) throw new Error('the country list is not a list');
  for (const c of countries) {
    if (!/^[A-Z]{2}$/.test(c.code ?? '')) throw new Error(`bad country code: ${JSON.stringify(c.code)}`);
    if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(c.slug ?? '')) throw new Error(`${c.code}: bad slug ${JSON.stringify(c.slug)}`);
    if (RESERVED.has(c.slug)) throw new Error(`${c.code}: slug ${c.slug} is a path of the /elections page itself`);
    if (!Array.isArray(c.records) || c.records.length === 0) throw new Error(`${c.code}: no national record`);
    for (const rel of c.records) {
      if (!rel.startsWith(`national/${c.code}/`) || rel.includes('..')) throw new Error(`${c.code}: ${rel} is not a national record of ${c.code}`);
    }
  }
  return countries;
}

export function build({ countries, site }) {
  const css = fallbackCss();
  const written = [];
  for (const c of checkCountries(countries)) {
    const root = join(site, 'elections', c.slug);
    const out = join(root, 'index.html');
    if (existsSync(out)) throw new Error(`${c.code}: /elections/${c.slug}/ already has a page`);
    const records = c.records.map((rel) => {
      const record = readJson(join(root, 'data', rel));
      if (record.country !== c.code) throw new Error(`${rel}: a record of ${record.country}, not of ${c.code}`);
      if (record.provenance !== 'published') throw new Error(`${rel}: provenance is ${JSON.stringify(record.provenance)}`);
      return { record, href: `data/${rel}` };
    });
    mkdirSync(dirname(out), { recursive: true });
    writeFileSync(out, page(c, records, { fallbackCss: css }));
    written.push(c.slug);
  }
  return written;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { values } = parseArgs({ options: { countries: { type: 'string' }, site: { type: 'string' } } });
  if (!values.countries || !values.site) {
    console.error('usage: node --experimental-strip-types frontend/country/build.mjs --countries <countries.json> --site <dist>');
    process.exit(2);
  }
  try {
    const written = build({ countries: readJson(values.countries), site: values.site });
    console.log(`country pages: ${written.length} written${written.length ? ` (${written.map((s) => `/elections/${s}/`).join(', ')})` : ''}`);
  } catch (err) {
    console.error(`country pages: ${err.message}`);
    process.exit(1);
  }
}
