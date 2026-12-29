// The atlas's release-notes page, /elections/release-notes/.
//
// The page is built once (frontend/landing/release-notes.mjs) and says there are
// no notes yet. When the switch store holds notes for visitors, the Worker
// writes them in place of that line as it serves the page. What it writes is
// what the tool's provider returns from releaseNotes() and nothing else: each
// approved line of a release, and the line of each feature whose switch is on
// in this environment. A switch that is off, or not released, is not in what
// the provider returns, and the name of a switch never is.
//
// The grouping and the headings are the tool's too, from the provider file's
// releaseNoteBlocks(): one block for each version, the highest first, headed
// "v1.0.0 · 30 December 2026" (the version and the day this environment
// recorded it), then one block for everything from before versions, headed
// "Before v1.0.0". A store that has recorded no version yet gives one block
// for each day instead. This file works out no heading and no order: it writes
// each block's heading and its lines as they come.
//
// Every value is written as text: a note is stored text, and the store can be
// changed outside the tool.
import { longDate, releaseNoteBlocks } from "./flags-provider.mjs";

export const NOTES_PATH = "/elections/release-notes/";
/** What the page as built holds where the notes go. */
export const NO_NOTES = '<p class="none" data-release-notes>No release notes yet.</p>';

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** The line under the notes that says when they last changed; empty when `updated` is not a time. */
function asOf(updated) {
  const day = typeof updated === "string" ? updated.slice(0, 10) : "";
  const text = longDate(day);
  // longDate gives a day it cannot read back as it is: that is not a day to show
  return text === day ? "" : `\n<p class="asof">Last updated <time datetime="${day}">${text}</time>.</p>`;
}

/**
 * The notes as markup: the provider's blocks in the order it gives them, each
 * its heading and then its lines. Empty when there are none. `notes` is what
 * the provider's releaseNotes() returned.
 */
export function notesHtml(notes) {
  const blocks = releaseNoteBlocks(notes);
  if (blocks.length === 0) return "";
  const items = blocks.map(({ heading, notes: lines }) => `<li><h3>${esc(heading)}</h3><ul>${lines.map((line) => `<li>${esc(line)}</li>`).join("")}</ul></li>`).join("\n");
  return `<ol class="notes" data-release-notes>\n${items}\n</ol>${asOf(notes.updated)}`;
}

/** The page with `notes` written into it; as built when there are none, or when it has no place for them. */
export function withNotes(html, notes) {
  const list = notesHtml(notes);
  return list ? html.replace(NO_NOTES, () => list) : html;
}
