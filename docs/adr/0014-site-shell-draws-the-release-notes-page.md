# 14. site-shell draws the release-notes page

Status: Accepted. Supersedes the parts of
[ADR 0004](0004-feature-switches-read-through-openfeature-and-a-public-release-notes-page.md) and
[ADR 0007](0007-a-release-has-a-version-its-notes-are-drawn-as-the-tools-blocks-and-its-commit-is-tagged.md)
that build the page here and write its markup.
Date: 2026-12-30

## Context

The atlas built its release-notes page itself: a frame and a stylesheet written at build time,
and the notes written into it by the Worker. Every other app with versioned releases would need
a copy of the same, and each copy would drift. The owner decided that only the content of release
notes belongs to an app, and approved one design for the page. site-shell now draws it:
`releaseNotes()`, released to live (akshaydev17-portfolio-apps/site-themes pull request 24; its
README, "Release notes", is the contract).

## Decision

1. **The Worker calls `env.SHELL.releaseNotes()`** with the tool's blocks
   (`releaseNoteBlocks()`), when the notes last changed, the app id `atlas`, the page's path and
   the atlas's icon. It passes no `live`, so no version is marked "Live"; working that out from
   the running commit is a later change.
2. **The atlas has no markup or style for the page.** `frontend/landing/release-notes.mjs` and
   its build step are gone. No file of the page is among the assets, so a change to its design is
   a change to site-shell alone.
3. **When site-shell is unbound, has no such method or throws, the page is a bare list** of the
   headings and lines, escaped, with no CSS, so the fallback has no look to keep in step. The
   alternative, answering an error, would take a public page down with site-shell.
4. **The Worker answers the page's other addresses.** With no built file, the asset layer no
   longer redirects `/elections/release-notes`, `/index.html` or `.html` to the address with the
   slash, so the Worker does (308). A method other than GET or HEAD is refused (405), as the
   assets refused it.
5. **The tests here check content only:** what the Worker hands over, that the headings and lines
   are on the page, and that nothing scrolls sideways. Layout is tested in site-themes, so a
   change of design there does not turn the atlas's tests red.
6. **The smoke check's marker** is `data-release-notes` on `<main>` or on the "No release notes
   yet." line, as site-shell writes it. The bare list fails the check, having no `x-site-shell`
   header, so a deploy onto a site-shell that cannot draw the page is seen.

What the page reads, and what it may show, is unchanged: a switch that is off appears nowhere,
and no switch is named.

## Consequences

- The page looks different from the rest of the atlas in type and colour, as approved; it still
  follows the site theme and carries the site path.
- A store that cannot be read gives the page with "No release notes yet.", as before.
- The rollout test can no longer make the "version before" by leaving a file out of its assets;
  it runs a test-only Worker that answers that one path 404.
- A merge reaches pre-prod only. Live changes at the next release.
