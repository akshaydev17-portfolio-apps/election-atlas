// The atlas's release-notes page, /elections/release-notes/, as built: the frame
// of the page, holding the line that says there are no notes yet. build.mjs
// writes it beside the country list. The notes themselves are not known at
// build time and are no part of this file: they live in the environment's
// switch store and change without a deploy, so the Worker writes them in place
// of that line as it serves the page (backend/src/release-notes.js, which owns
// the line and the markup of the notes; this file owns how they look). The
// notes come as blocks, each a heading and its lines: a version and its day
// ("v1.0.0 · 30 December 2026"), and last "Before v1.0.0". On a wide screen
// the heading's column holds "v10.20.30 · 30 September 2027" on one line
// (217 px of its 240, measured in Chrome); a longer one wraps.
//
// The frame is the country list's: the same bar, type and footer, with the
// shared tokens site-shell's compose() supplies and the Classic Light fallback
// for when it does not. The rules those share are written again here, not
// imported: the list's stylesheet is one string for one page.
import { NOTES_PATH, NO_NOTES } from '../../backend/src/release-notes.js';
import { ICON } from '../lib/icon.ts';
import { ROOT, esc } from './render.mjs';

export const NOTES_TITLE = 'Release notes';
/** The page's crumb after the app's name in the site path, as compose() reads it from data-tail. */
export const NOTES_TAIL = [{ label: NOTES_TITLE }];

export const NOTES_CSS = `
@font-face{font-family:"Newsreader";src:url(${ROOT}fonts/newsreader.woff2) format("woff2");font-weight:400 500;font-style:normal;font-display:swap}
:root{--pad:clamp(16px,3.4vw,56px)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--surface);color:var(--text);font-family:var(--font-serif);font-optical-sizing:auto;font-size:18px;line-height:1.55;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased}
h1,h2,h3,p,ol,ul{margin:0}ol,ul{padding:0;list-style:none}a{color:inherit}
:focus-visible{outline:2px solid var(--focus);outline-offset:3px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.bar{display:flex;align-items:center;justify-content:space-between;gap:8px 16px;padding:20px var(--pad);font-size:16px}
.bar>site-slot{flex:0 1 auto;min-width:0}
.bar .back{text-decoration:none}.bar .back:hover{text-decoration:underline}
site-theme-picker{font-size:15px;min-height:24px}
.top{padding:40px var(--pad) 0}
.top h1{font-size:clamp(44px,5.6vw,88px);line-height:.98;letter-spacing:-.035em;font-weight:500}
.top p{margin-top:20px;font-size:18px;color:var(--text-body);max-width:44ch}
.log{padding:36px var(--pad) 0;max-width:calc(60rem + 2 * var(--pad))}
.notes>li{display:grid;grid-template-columns:15rem minmax(0,1fr);gap:6px 32px;padding:20px 0;border-top:1px solid var(--line-strong)}
.notes h3{font-size:16px;font-weight:400;line-height:inherit;color:var(--text-muted);overflow-wrap:anywhere}
.notes ul{display:grid;gap:10px}
.notes ul li{color:var(--text-body);overflow-wrap:anywhere}
.none{padding:20px 0;border-top:1px solid var(--line-strong);color:var(--text-body)}
.asof{padding-top:20px;border-top:1px solid var(--line-strong);font-size:15px;color:var(--text-muted)}
.foot{padding:100px var(--pad) 40px;font-size:15px;color:var(--text-muted);display:flex;gap:8px 24px;flex-wrap:wrap}
@media (max-width:760px){.bar{flex-wrap:wrap}.bar>site-slot{flex-basis:100%}.top{padding-top:16px}.top h1{font-size:clamp(40px,11vw,64px)}.notes>li{grid-template-columns:1fr}}
`;

/**
 * The page, whole, with no notes in it. `fallbackCss` is site-shell's Classic
 * Light fallback block, as on the country list. The charset meta is written as
 * the Next pages write it: compose() puts the theme right after it.
 */
export function releaseNotesPage({ fallbackCss }) {
  return `<!DOCTYPE html><html lang="en"><head><meta charSet="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${NOTES_TITLE}: Election Atlas</title>
<meta name="description" content="What has changed in the Election Atlas, newest first.">
<link rel="canonical" href="${NOTES_PATH}">
<link rel="icon" href="${ICON}">
<link rel="preload" href="${ROOT}fonts/newsreader.woff2" as="font" type="font/woff2" crossorigin>
<style>${fallbackCss.trim()}
${NOTES_CSS.trim()}</style>
</head>
<body>
<header class="bar"><site-slot name="site-path" data-tail="${esc(JSON.stringify(NOTES_TAIL))}"><a class="back" href="${ROOT}">← Election Atlas</a></site-slot><site-theme-picker hide-label=""></site-theme-picker></header>
<main>
<section class="top" aria-labelledby="h1">
  <h1 id="h1">${NOTES_TITLE}</h1>
  <p>What has changed in the Election Atlas, newest first.</p>
</section>
<section class="log" aria-labelledby="h-log"><h2 class="vh" id="h-log">Changes</h2>
${NO_NOTES}
</section>
</main>
<footer class="foot"><a href="${ROOT}">← Election Atlas</a><span>Type: Newsreader (SIL Open Font License).</span></footer>
</body>
</html>
`;
}
