// The Worker config (backend/wrangler.jsonc) as wrangler itself resolves it for
// each environment: node --test shell-contract/config.test.mjs   (npm run test:config)
//
// `portfolio-app check-env` reads the file as written. This reads it with
// wrangler's own config reader, the one `wrangler deploy [--env preprod]` uses,
// so what is asserted is what a deploy would be given: the pre-prod twin shares
// no route, address, database, bucket, service or switch store with the live
// Worker, and the live Worker's resolved config is what it was before the twin
// existed, plus its own switch store.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { unstable_readConfig } from 'wrangler';
import { APP } from './session.mjs';

const LIVE_HOST = 'akshayprabhakant.com';
const PREPROD_HOST = `preprod.${LIVE_HOST}`;
// The two switch stores, as created on the account for the atlas: Workers KV
// namespaces named election-atlas-flags and election-atlas-flags-preprod. An id
// is not a secret. Each Worker binds its own and never the other's.
const LIVE_FLAGS = 'd3a0c4ff3fd446e48734f2c4ca9c4e10';
const PREPROD_FLAGS = 'd18f40c4d9ea434f888633ecaeb598c5';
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
  assert.deepEqual(live.kv_namespaces, [{ binding: 'FLAGS', id: LIVE_FLAGS }], 'the live switch store, and no other key-value store');
  assert.deepEqual(live.version_metadata, { binding: 'VERSION' }, 'the running version, for the x-atlas-commit header');
  // definedEnvironments only lists the environments the file has.
  assert.deepEqual(live.definedEnvironments, ['preprod']);
  const resolved = JSON.stringify({ ...live, definedEnvironments: undefined, configPath: undefined, userConfigPath: undefined });
  assert.doesNotMatch(resolved, /preprod/, 'nothing of pre-prod reaches the live Worker');
  assert.equal(resolved.includes(PREPROD_FLAGS), false, 'nor pre-prod\'s switch store');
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
  assert.deepEqual(twin.kv_namespaces, [{ binding: 'FLAGS', id: PREPROD_FLAGS }], 'the twin\'s own switch store');
  assert.notEqual(PREPROD_FLAGS, LIVE_FLAGS);
  // not copied into an environment: without it the twin's answers would name no commit, and its deploy's smoke check would wait for one in vain
  assert.deepEqual(twin.version_metadata, live.version_metadata, 'the twin names its own version too');
  assert.equal(JSON.stringify(twin).includes(LIVE_FLAGS), false, 'the live switch store is nowhere in what the twin is given');
  for (const kind of ['services', 'r2_buckets', 'd1_databases', 'kv_namespaces']) {
    assert.deepEqual(twin[kind].map((b) => b.binding), live[kind].map((b) => b.binding), `${kind}: the same binding names`);
  }
  assert.deepEqual(twin.vars, live.vars);
});

test('the pre-prod twin: the same code over the same build', () => {
  assert.equal(twin.main, live.main);
  assert.equal(twin.compatibility_date, live.compatibility_date);
  assert.deepEqual(twin.compatibility_flags, live.compatibility_flags);
  // The OpenFeature SDK the switch reader uses imports Node's events and
  // async_hooks modules. From the compatibility date 2026-08-04 Workers turns
  // nodejs_compat on by itself, so this config states no flag; a date before
  // that would need "compatibility_flags": ["nodejs_compat"] beside it.
  assert.deepEqual(live.compatibility_flags, []);
  assert.ok(live.compatibility_date >= '2026-08-04', live.compatibility_date);
  assert.deepEqual(twin.assets, live.assets);
  assert.ok(live.assets.run_worker_first.includes('/elections/release-notes/'), 'the release notes are the Worker\'s to fill, never the bare file');
  assert.equal(live.assets.run_worker_first.filter((rule) => rule === '/elections/india/data/mp/*').length, 1,
    'the MP documents are read from the bucket by the Worker, in both environments: the asset layer never answers that path');
  assert.deepEqual(twin.observability, live.observability);
});
