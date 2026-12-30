// Test only: the atlas Worker as it was before it had a release-notes page, for
// rollout.test.mjs. The page has no file among the assets that a "version
// before" could leave out, so this one answers it 404 itself. Never deployed.
import worker from '../../../backend/src/index.js';
import { NOTES_PATH } from '../../../backend/src/release-notes.js';
import { named } from '../../../backend/src/version.js';

export default {
  fetch(request, env) {
    if (new URL(request.url).pathname === NOTES_PATH) return named(new Response(null, { status: 404 }), env);
    return worker.fetch(request, env);
  },
};
