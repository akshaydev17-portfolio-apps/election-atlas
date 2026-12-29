// Test only (flags.test.mjs). Never deployed, and no part of the deployed Worker.
//
// flags.json declares no switch yet, so the deployed Worker has none to read.
// This is the atlas's own Worker (backend/src/index.js) handed a declaration
// that exists only for the test, flags-proof.json beside this file, plus one
// address that answers what each of those switches reads as through
// OpenFeature. It runs in local workerd with the deployed config's bindings
// (session.mjs, proofConfig), so the reader, the FLAGS binding and the
// release-notes page are run together, as a deploy would run them.
import { switches } from '../../../backend/src/flags.js';
import { atlasWorker } from '../../../backend/src/index.js';
import file from './flags-proof.json' with { type: 'json' };

const atlas = atlasWorker(file);
// Not exported: workerd takes every export of a Worker's main module for a handler.
const PROOF_PATH = '/elections/release-notes/proof-switches';

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== PROOF_PATH) return atlas.fetch(request, env);
    const { client } = switches(env, file);
    const read = {};
    // Asked with a default of on: the answer must be the store's, never the default.
    for (const name of Object.keys(file.flags)) read[name] = await client.getBooleanDetails(name, true);
    const wrongType = await client.getStringDetails('proof-figures', 'the default');
    return Response.json({ read, wrongType }, { headers: { 'cache-control': 'no-store' } });
  },
};
