// The atlas's release-notes page, /elections/release-notes/.
//
// site-shell draws the whole page, the same for every app: its releaseNotes()
// (akshaydev17-portfolio-apps/site-themes, README "Release notes") over the SHELL
// binding. The atlas supplies its notes and no markup or CSS.
//
// The notes are what the tool's provider returns from releaseNotes() and
// nothing else: each approved line of a release, and the line of each feature
// whose switch is on in this environment. A switch that is off, or not
// released, is not in what the provider returns, and the name of a switch never
// is. The grouping and the headings are the tool's too, from the provider
// file's releaseNoteBlocks(). This file works out no heading and no order.
//
// When site-shell is unbound, has no releaseNotes() or throws, the page is a
// bare list with no CSS, so there is no second look to keep in step. It carries
// the data-release-notes marker like site-shell's page, and every value in it is
// written as text: a note is stored text, and the store can be changed outside
// the tool.
import { ICON } from "../../frontend/lib/icon.ts";
import { releaseNoteBlocks } from "./flags-provider.mjs";

export const NOTES_PATH = "/elections/release-notes/";
/** Other addresses a reader may use for the page; each is redirected to NOTES_PATH. */
export const NOTES_ALIASES = new Set([NOTES_PATH.slice(0, -1), `${NOTES_PATH}index`, `${NOTES_PATH}index.html`, `${NOTES_PATH.slice(0, -1)}.html`]);

/** What site-shell draws, from what the provider's releaseNotes() returned. */
export function notesData(notes) {
  return { blocks: releaseNoteBlocks(notes), updated: typeof notes?.updated === "string" ? notes.updated : null };
}

/** The page for `data` (notesData(), or null when the notes could not be read). */
export async function releaseNotesPage(env, data) {
  if (!env.SHELL) return bareNotes(data);
  try {
    return await env.SHELL.releaseNotes(data, { app: "atlas", path: NOTES_PATH, icon: ICON });
  } catch (err) {
    console.error("site-shell: release notes failed, serving the bare list:", String(err));
    return bareNotes(data);
  }
}

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** The headings and lines alone. */
export function bareNotes(data) {
  const blocks = data?.blocks ?? [];
  const list = blocks.map(({ heading, notes }) => `<li><h2>${esc(heading)}</h2><ul>${notes.map((line) => `<li>${esc(line)}</li>`).join("")}</ul></li>`).join("\n");
  return new Response(
    '<!DOCTYPE html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
      "<title>Release notes: Election Atlas</title><h1>Release notes</h1>\n" +
      (list ? `<ol data-release-notes>\n${list}\n</ol>\n` : '<p class="none" data-release-notes>No release notes yet.</p>\n'),
    { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=0, must-revalidate" } },
  );
}
