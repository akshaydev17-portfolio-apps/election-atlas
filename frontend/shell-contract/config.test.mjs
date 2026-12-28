// The Worker config (backend/wrangler.jsonc) as wrangler itself resolves it for
// each environment: node --test shell-contract/config.test.mjs   (npm run test:config)
//
// `portfolio-app check-env` reads the file as written. This reads it with
// wrangler's own config reader, the one `wrangler deploy [--env preprod]` uses,
// so what is asserted is what a deploy would be given: the pre-prod twin shares
// no route, address, database, bucket or service with the live Worker, and the
// live Worker's resolved config is what it was before the twin existed.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { unstable_readConfig } from 'wrangler';
import { APP } from './session.mjs';

const LIVE_HOST = 'akshayprabhakant.com';
const PREPROD_HOST = `preprod.${LIVE_HOST}`;
const live = unstable_readConfig({ config: APP });
const twin = unstable_readConfig({ config: APP, env: 'preprod' });

test('the live Worker: the top level, as before the twin existed', () => {
  assert.equal(live.name, 'election-atlas');
  assert.equal(live.routes, undefined, 'its routes are attached outside the config');
  assert.equal(live.workers_dev, true);
  assert.equal(live.triggers?.crons, undefined, 'no cron');
  assert.deepEqual(live.services, [{ binding: 'SHELL', service: 'site-shell' }]);
  assert.deepEqual(live.r2_buckets, [{ binding: 'DOCS', bucket_name: 'election-atlas-docs' }]);
  assert.deepEqual(live.d1_databases.map((d) => [d.binding, d.database_name, d.migrations_dir]), [['DB', 'election-atlas', 'migrations']]);
  // definedEnvironments only lists the environments the file has.
  assert.deepEqual(live.definedEnvironments, ['preprod']);
  assert.doesNotMatch(JSON.stringify({ ...live, definedEnvironments: undefined, configPath: undefined, userConfigPath: undefined }), /preprod/,
    'nothing of pre-prod reaches the live Worker');
});

test('the pre-prod twin: its own Worker, on the pre-prod host only, with no public address and no cron', () => {
  assert.equal(twin.name, 'election-atlas-preprod');
  assert.deepEqual(twin.routes, [
    { pattern: `${PREPROD_HOST}/elections*`, zone_name: LIVE_HOST },
    { pattern: `${PREPROD_HOST}/work/election-atlas*`, zone_name: LIVE_HOST },
  ], 'the live two paths, on the pre-prod host, and no other route');
  assert.equal(twin.workers_dev, false);
  assert.equal(twin.preview_urls, false);
  assert.deepEqual(twin.triggers, { crons: [] });
});

test('the pre-prod twin: every binding the live Worker has, each with the twin\'s own resource', () => {
  assert.deepEqual(twin.services, [{ binding: 'SHELL', service: 'site-shell-preprod' }]);
  assert.deepEqual(twin.r2_buckets, [{ binding: 'DOCS', bucket_name: 'election-atlas-docs-preprod' }]);
  assert.deepEqual(twin.d1_databases.map((d) => [d.binding, d.database_name, d.migrations_dir]), [['DB', 'election-atlas-preprod', 'migrations']]);
  assert.notEqual(twin.d1_databases[0].database_id, live.d1_databases[0].database_id, 'not the live database');
  for (const kind of ['services', 'r2_buckets', 'd1_databases']) {
    assert.deepEqual(twin[kind].map((b) => b.binding), live[kind].map((b) => b.binding), `${kind}: the same binding names`);
  }
  assert.deepEqual(twin.vars, live.vars);
});

test('the pre-prod twin: the same code over the same build', () => {
  assert.equal(twin.main, live.main);
  assert.equal(twin.compatibility_date, live.compatibility_date);
  assert.deepEqual(twin.compatibility_flags, live.compatibility_flags);
  assert.deepEqual(twin.assets, live.assets);
  assert.deepEqual(twin.observability, live.observability);
});
