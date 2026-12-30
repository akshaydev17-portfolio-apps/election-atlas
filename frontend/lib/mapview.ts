/* How a map is laid out and looked at closely: the frames a map is drawn in, how
   wide a circle fits inside a drawn seat, and the arithmetic of the zoom. No
   drawing here: the state page projects the shapes and hands these functions
   plain numbers.

   Two facts shape it. A state can hold a few hundred seats, and one frame on a
   phone is 320 px wide, so in no single view is every seat large enough to put a
   finger on: the map zooms, and a click or tap on a seat drawn smaller than TAP
   zooms in on it instead of acting on it. And a territory can lie in parts
   hundreds of kilometres apart (Puducherry's four), where one frame draws every
   part as a speck: such a map is drawn as one labelled inset a part, each to its
   own scale, as a printed atlas does (data/geo/areas.json names the parts). */

/* The smallest size, in CSS px, at which a seat is acted on by a click or tap.
   It is the minimum target size of WCAG 2.2, success criterion 2.5.8 (24 by 24
   CSS px): a circle this wide must fit inside the seat as drawn. */
export const TAP = 24;
/* What the zoom aims for: a little over TAP, so a seat brought up to size clears
   it whatever the rounding of the drawing. */
export const TAP_GOAL = 30;
/* The closest any map zooms, whatever its smallest seat. */
export const ZOOM_LIMIT = 512;

export type Pt = [number, number];
export type Ring = Pt[];
/* One polygon: its outer ring, then its holes. */
export type Poly = Ring[];
export type Box = { x: number; y: number; w: number; h: number };

/* geo/areas.json: a state whose territory lies in parts far apart. A part has a
   name and one point inside it; a piece of a map belongs to the part whose point
   is nearest. */
export type Area = { name: string; at: Pt };
export type AreasDoc = { regions: Record<string, { areas: Area[] }> };

export const areasOf = (doc: AreasDoc | null, state: string): Area[] | null => {
  const areas = doc?.regions?.[state]?.areas;
  return areas && areas.length > 1 ? areas : null;
};

/* The polygons of a GeoJSON geometry (a Polygon is one, a MultiPolygon several). */
export function polygonsOf(g: { type: string; coordinates?: unknown } | null | undefined): Poly[] {
  if (!g) return [];
  if (g.type === 'Polygon') return [g.coordinates as Poly];
  if (g.type === 'MultiPolygon') return g.coordinates as Poly[];
  return [];
}

/* Which part a polygon belongs to: the one whose point is nearest the middle of
   its outer ring. Parts are far apart, so plain degrees tell them apart. */
export function areaIndex(poly: Poly, areas: Area[]): number {
  const ring = poly[0] ?? [];
  let x = 0, y = 0;
  for (const p of ring) { x += p[0]; y += p[1]; }
  x /= Math.max(1, ring.length); y /= Math.max(1, ring.length);
  let best = 0, bestD = Infinity;
  areas.forEach((a, i) => {
    const d = (a.at[0] - x) ** 2 + (a.at[1] - y) ** 2;
    if (d < bestD) { bestD = d; best = i; }
  });
  return best;
}

/* A geometry's polygons, one list a part. */
export function splitByArea(g: { type: string; coordinates?: unknown } | null | undefined, areas: Area[]): Poly[][] {
  const out: Poly[][] = areas.map(() => []);
  for (const poly of polygonsOf(g)) out[areaIndex(poly, areas)].push(poly);
  return out;
}

/* The room a part's name takes at the top of its frame, and the gap between frames. */
export const FRAME_LABEL = 16;
const FRAME_GAP = 8;

/* The frames of a map of n parts in a W by H box. One part: the whole box. More:
   the first part, which the data lists as the largest, takes the upper 58% at
   full width, and the others share one row under it. */
export function frameBoxes(n: number, W: number, H: number): Box[] {
  if (n <= 1) return [{ x: 0, y: 0, w: W, h: H }];
  const top = Math.round(H * 0.58);
  const rest = n - 1;
  const w = (W - FRAME_GAP * (rest - 1)) / rest;
  const boxes: Box[] = [{ x: 0, y: 0, w: W, h: top - FRAME_GAP / 2 }];
  for (let i = 0; i < rest; i++) {
    boxes.push({ x: i * (w + FRAME_GAP), y: top + FRAME_GAP / 2, w, h: H - top - FRAME_GAP / 2 });
  }
  return boxes;
}

/* ── the widest circle inside a drawn shape ─────────────────────────────── */

function segDist2(px: number, py: number, a: Pt, b: Pt): number {
  let x = a[0], y = a[1];
  let dx = b[0] - x, dy = b[1] - y;
  if (dx !== 0 || dy !== 0) {
    const t = ((px - x) * dx + (py - y) * dy) / (dx * dx + dy * dy);
    if (t > 1) { x = b[0]; y = b[1]; } else if (t > 0) { x += dx * t; y += dy * t; }
  }
  dx = px - x; dy = py - y;
  return dx * dx + dy * dy;
}

/* The distance from a point to the polygon's edge: positive inside, negative outside. */
function edgeDist(x: number, y: number, poly: Poly): number {
  let inside = false, min = Infinity;
  for (const ring of poly) {
    for (let i = 0, n = ring.length, j = n - 1; i < n; j = i++) {
      const a = ring[i], b = ring[j];
      if ((a[1] > y) !== (b[1] > y) && x < ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]) + a[0]) inside = !inside;
      min = Math.min(min, segDist2(x, y, a, b));
    }
  }
  return (inside ? 1 : -1) * Math.sqrt(min);
}

type Cell = { x: number; y: number; h: number; d: number; max: number };
const cell = (x: number, y: number, h: number, poly: Poly): Cell => {
  const d = edgeDist(x, y, poly);
  return { x, y, h, d, max: d + h * Math.SQRT2 };
};

export type Widest = { d: number; x: number; y: number };

/* The widest circle that fits inside one polygon, in the polygon's own units: its
   diameter and its centre. The search is the usual one for a polygon's most
   inland point: cover the box with squares, keep the best centre found, and split
   only the squares that could still hold a better one. It stops when no square
   can beat the best by more than a fiftieth of the box's short side. */
export function widestCircle(poly: Poly): Widest {
  const ring = poly[0] ?? [];
  if (ring.length < 3) return { d: 0, x: ring[0]?.[0] ?? 0, y: ring[0]?.[1] ?? 0 };
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const [x, y] of ring) {
    if (x < minX) minX = x; if (x > maxX) maxX = x;
    if (y < minY) minY = y; if (y > maxY) maxY = y;
  }
  const w = maxX - minX, h = maxY - minY, size = Math.min(w, h);
  if (!(size > 0)) return { d: 0, x: minX, y: minY };
  const precision = size / 50;
  const half = size / 2;
  const queue: Cell[] = [];
  for (let x = minX; x < maxX; x += size) for (let y = minY; y < maxY; y += size) queue.push(cell(x + half, y + half, half, poly));
  let best = cell(minX + w / 2, minY + h / 2, 0, poly);
  while (queue.length) {
    let top = 0;
    for (let i = 1; i < queue.length; i++) if (queue[i].max > queue[top].max) top = i;
    const c = queue[top];
    queue[top] = queue[queue.length - 1]; queue.pop();
    if (c.d > best.d) best = c;
    if (c.max - best.d <= precision) continue;
    const q = c.h / 2;
    queue.push(cell(c.x - q, c.y - q, q, poly), cell(c.x + q, c.y - q, q, poly),
      cell(c.x - q, c.y + q, q, poly), cell(c.x + q, c.y + q, q, poly));
  }
  return { d: Math.max(0, best.d * 2), x: best.x, y: best.y };
}

/* A shape of several pieces: its widest circle is the widest of its pieces'. */
export function widestOf(polys: Poly[]): Widest {
  let best: Widest = { d: 0, x: 0, y: 0 };
  let first = true;
  for (const p of polys) {
    const w = widestCircle(p);
    if (first || w.d > best.d) best = w;
    first = false;
  }
  return best;
}

/* ── the zoom ────────────────────────────────────────────────────────────── */

/* A view of the map: drawn k times its first size, moved so that the map's point
   (0, 0) lands at (x, y) of the frame. The whole map is k = 1 at (0, 0). */
export type View = { k: number; x: number; y: number };
export const WHOLE: View = { k: 1, x: 0, y: 0 };

/* The zoom at which a seat whose widest circle is d px across at k = 1 clears TAP. */
export const tapZoom = (d: number): number =>
  d > 0 ? Math.min(ZOOM_LIMIT, Math.max(1, TAP_GOAL / d)) : ZOOM_LIMIT;

/* The closest a map zooms: enough for its smallest seat. */
export const closestZoom = (diameters: Iterable<number>): number => {
  let k = 1;
  for (const d of diameters) k = Math.max(k, tapZoom(d));
  return Math.ceil(k);
};

/* A view kept inside the frame: never closer than K nor wider than the whole
   map, and never moved so far that the frame shows past the map's own edge. */
export function clampView(v: View, W: number, H: number, K: number): View {
  const k = Math.min(Math.max(v.k, 1), Math.max(1, K));
  return { k, x: Math.min(0, Math.max(W - W * k, v.x)), y: Math.min(0, Math.max(H - H * k, v.y)) };
}

/* The view at zoom k with the map's point (px, py) in the middle of the frame. */
export const zoomTo = (px: number, py: number, k: number, W: number, H: number, K: number): View =>
  clampView({ k, x: W / 2 - px * k, y: H / 2 - py * k }, W, H, K);

/* The view at zoom k that keeps what is in the middle of the frame in the middle. */
export function zoomBy(v: View, k: number, W: number, H: number, K: number): View {
  const px = (W / 2 - v.x) / v.k, py = (H / 2 - v.y) / v.k;
  return zoomTo(px, py, k, W, H, K);
}
