// The atlas's feature switches, read through OpenFeature.
//
// A switch is declared in flags.json at the root of the repository and turned on
// or off in the environment's switch store, a Workers KV namespace bound as
// FLAGS (wrangler.jsonc: election-atlas-flags for the live Worker,
// election-atlas-flags-preprod for the pre-prod twin). Nothing here reads the
// store itself. The reading is the portfolio-app tool's provider,
// flags-provider.mjs, copied as the tool ships it and never edited here
// (flags.test.mjs holds its bytes to the tool's). The Worker asks OpenFeature:
// `switches(env).client` is the OpenFeature client, and a switch is read with
// its boolean read, getBooleanValue, given the switch's name and false.
//
// Write that call where the switch is read, with the name as a literal: the
// tool's merge check (`flags check`, in ci.yml) finds a read by its text, a
// comment's included, and refuses a switch that is read but not declared, or
// declared and never read. That is why no example of the call is written here.
//
// What a read answers is the provider's to say (its header lists every case):
// on only when this build's flags.json declares the switch, the store holds it
// as on and everything it depends on is on; off otherwise, whatever default
// the caller passes. A store that cannot be reached gives the last state this
// running copy read, and all off when it has read none.
import { OpenFeature } from "@openfeature/server-sdk";
import declared from "../../flags.json" with { type: "json" };
import { createFlagsProvider } from "./flags-provider.mjs";

let bound = null; // { store, file, provider, client }

/**
 * The OpenFeature client for this environment's switches, and the provider
 * behind it, whose releaseNotes() the release-notes page serves (drawn as the
 * blocks the same file's releaseNoteBlocks() makes of them: release-notes.js).
 * One provider for the life of the running copy, so it keeps the last state it
 * read. `file` is the declaration, this build's flags.json; a test passes its
 * own.
 */
export function switches(env, file = declared) {
  if (!bound || bound.store !== env.FLAGS || bound.file !== file) {
    const provider = createFlagsProvider({ declared: file, store: env.FLAGS });
    OpenFeature.setProvider(provider);
    bound = { store: env.FLAGS, file, provider, client: OpenFeature.getClient() };
  }
  return bound;
}
