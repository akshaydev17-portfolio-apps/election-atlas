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
// Every value is written as text: a note is stored text, and the store can be
// changed outside the tool.

export const NOTES_PATH = "/elections/release-notes/";
/** What the page as built holds where the notes go. */
export const NO_NOTES = '<p class="none" data-release-notes>No release notes yet.</p>';

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

/** `<time>` for a day written YYYY-MM-DD ("20 January 2027"); any other text as it is. */
function day(text) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  const month = m && MONTHS[Number(m[2]) - 1];
  if (!month) return `<span>${esc(text)}</span>`;
  return `<time datetime="${m[0]}">${Number(m[3])} ${month} ${m[1]}</time>`;
}

/**
 * The notes as markup, in the order given (the tool writes them newest first):
 * one item for each run of notes of one day. Empty when there are none.
 */
export function notesHtml(notes) {
  const entries = Array.isArray(notes?.entries) ? notes.entries.filter((e) => typeof e?.note === "string" && e.note !== "" && typeof e.date === "string") : [];
  if (entries.length === 0) return "";
  const days = [];
  for (const { date, note } of entries) {
    if (days.at(-1)?.date !== date) days.push({ date, lines: [] });
    days.at(-1).lines.push(note);
  }
  const items = days.map(({ date, lines }) => `<li>${day(date)}<ul>${lines.map((line) => `<li>${esc(line)}</li>`).join("")}</ul></li>`).join("\n");
  const updated = typeof notes.updated === "string" ? day(notes.updated.slice(0, 10)) : "";
  return `<ol class="notes" data-release-notes>\n${items}\n</ol>${updated.startsWith("<time") ? `\n<p class="asof">Last updated ${updated}.</p>` : ""}`;
}

/** The page with `notes` written into it; as built when there are none, or when it has no place for them. */
export function withNotes(html, notes) {
  const list = notesHtml(notes);
  return list ? html.replace(NO_NOTES, () => list) : html;
}
