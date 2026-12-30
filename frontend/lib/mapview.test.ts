// How a map is laid out and zoomed: the widest circle inside a drawn shape, the
// frames of a map whose territory lies in parts far apart, the arithmetic of the
// zoom, and the committed list of such territories read against the committed maps.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { feature } from 'topojson-client';
import type { Topology } from 'topojson-specification';
import {
  TAP, TAP_GOAL, WHOLE, ZOOM_LIMIT, areaIndex, areasOf, clampView, closestZoom, frameBoxes, polygonsOf, splitByArea,
  tapZoom, widestCircle, widestOf, zoomBy, zoomTo, type Area, type AreasDoc, type Poly,
} from './mapview.ts';
import { dataFiles, readData } from './testData.ts';

const square = (x: number, y: number, side: number): Poly =>
  [[[x, y], [x + side, y], [x + side, y + side], [x, y + side], [x, y]]];
const near = (a: number, b: number, by: number) => assert.ok(Math.abs(a - b) <= by, `${a} is not within ${by} of ${b}`);

test('the widest circle inside a square is as wide as the square, at its middle', () => {
  const w = widestCircle(square(10, 20, 8));
  near(w.d, 8, 0.2); near(w.x, 14, 0.2); near(w.y, 24, 0.2);
});

test('the widest circle inside a long thin shape is as wide as the shape is thin', () => {
  const strip: Poly = [[[0, 0], [100, 0], [100, 3], [0, 3], [0, 0]]];
  near(widestCircle(strip).d, 3, 0.1);
});

test('the widest circle keeps out of a hole, and out of the notch of an L', () => {
  // a 10 by 10 square with a 4 by 4 hole in the middle: 3 px of ring all round
  const holed: Poly = [...square(0, 0, 10), square(3, 3, 4)[0]];
  // the widest circle sits in a corner of the ring, against two walls and the hole's corner
  near(widestCircle(holed).d, (6 * Math.SQRT2) / (1 + Math.SQRT2), 0.25);
  // an L of two 4 px arms: the corner holds a circle a little wider than an arm
  const ell: Poly = [[[0, 0], [10, 0], [10, 4], [4, 4], [4, 10], [0, 10], [0, 0]]];
  const w = widestCircle(ell);
  assert.ok(w.d >= 4 && w.d < 5, `the L holds a ${w.d} px circle`);
  assert.ok(w.x < 4.5 && w.y < 4.5, 'in its corner');
});

test('a shape with no room holds no circle, and a shape of several pieces takes its widest piece', () => {
  assert.equal(widestCircle([[[1, 1], [5, 1], [9, 1], [1, 1]]]).d, 0);
  assert.equal(widestCircle([[]]).d, 0);
  assert.equal(widestOf([]).d, 0);
  const w = widestOf([square(0, 0, 2), square(50, 50, 6), square(20, 0, 3)]);
  near(w.d, 6, 0.2); near(w.x, 53, 0.2);
});

test('a map of one part takes the whole box; of several, the first takes the upper part and the others share a row', () => {
  assert.deepEqual(frameBoxes(1, 600, 400), [{ x: 0, y: 0, w: 600, h: 400 }]);
  const boxes = frameBoxes(4, 600, 600);
  assert.equal(boxes.length, 4);
  assert.deepEqual([boxes[0].x, boxes[0].y, boxes[0].w], [0, 0, 600]);
  assert.ok(boxes[0].h > boxes[1].h, 'the first part has the large frame');
  for (const b of boxes.slice(1)) {
    assert.ok(b.y >= boxes[0].y + boxes[0].h, 'under the first');
    assert.equal(b.y + b.h, 600);
    near(b.w, (600 - 16) / 3, 0.01);
  }
  // no two frames overlap, and none leaves the box
  for (const [i, a] of boxes.entries()) {
    assert.ok(a.x >= 0 && a.y >= 0 && a.x + a.w <= 600.001 && a.y + a.h <= 600.001);
    for (const b of boxes.slice(i + 1)) {
      assert.ok(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y, 'apart');
    }
  }
});

test('the zoom aims past the tap size, and a map zooms as close as its smallest seat needs', () => {
  assert.ok(TAP_GOAL > TAP);
  assert.equal(tapZoom(60), 1, 'a seat already large enough is not zoomed');
  assert.equal(tapZoom(3), TAP_GOAL / 3);
  assert.equal(tapZoom(0), ZOOM_LIMIT);
  assert.equal(closestZoom([40, 12, 0.7]), Math.ceil(TAP_GOAL / 0.7));
  assert.equal(closestZoom([40, 60]), 1);
  assert.equal(closestZoom([]), 1);
  // at its closest zoom every seat of the map clears the tap size
  for (const d of [40, 12, 0.7]) assert.ok(d * closestZoom([40, 12, 0.7]) >= TAP || d === 0);
});

test('a view never leaves the map: no closer than the closest zoom, no wider than the whole, no edge inside the frame', () => {
  assert.deepEqual(clampView({ k: 0.3, x: 40, y: -9 }, 400, 300, 8), WHOLE);
  assert.deepEqual(clampView({ k: 20, x: 0, y: 0 }, 400, 300, 8), { k: 8, x: 0, y: 0 });
  assert.deepEqual(clampView({ k: 2, x: 50, y: -900 }, 400, 300, 8), { k: 2, x: 0, y: -300 });
});

test('zooming to a point puts it in the middle of the frame, unless that would show past the map', () => {
  const v = zoomTo(100, 150, 4, 400, 300, 8);
  assert.deepEqual([v.x + 100 * v.k, v.y + 150 * v.k], [200, 150]);
  // a point in the corner: the corner stays the corner
  assert.deepEqual(zoomTo(0, 0, 4, 400, 300, 8), { k: 4, x: 0, y: 0 });
  // zooming in and out about the middle keeps the middle, and out to 1 is the whole map
  const closer = zoomBy(v, 8, 400, 300, 8);
  assert.deepEqual([(200 - closer.x) / closer.k, (150 - closer.y) / closer.k], [100, 150]);
  assert.deepEqual(zoomBy(closer, 1, 400, 300, 8), WHOLE);
  assert.equal(zoomBy(v, 64, 400, 300, 8).k, 8, 'never past the closest zoom');
});

/* ── the committed list of territories in parts, against the committed maps ── */

type GeoFC = { features: { properties: Record<string, string | number>; geometry: { type: string; coordinates: unknown } | null }[] };
const areasDoc = readData<AreasDoc & { regions: Record<string, { source: { publisher: string; url: string; read: string; says: string } }> }>('geo/areas.json');
const states = readData<Topology>('geo/india-states.json');
const regions = readData<{ regions: { code: string; sourceNames: string[] }[] }>('regions.json').regions;

test('polygons are told apart by the nearest part', () => {
  const areas: Area[] = [{ name: 'west', at: [0, 0] }, { name: 'east', at: [10, 0] }];
  assert.equal(areaIndex(square(1, -1, 2), areas), 0);
  assert.equal(areaIndex(square(8, -1, 2), areas), 1);
  const split = splitByArea({ type: 'MultiPolygon', coordinates: [square(1, -1, 2), square(8, -1, 2), square(9, 3, 1)] }, areas);
  assert.deepEqual(split.map(p => p.length), [1, 2]);
  assert.deepEqual(polygonsOf({ type: 'Polygon', coordinates: square(0, 0, 1) }).length, 1);
  assert.deepEqual(polygonsOf(null), []);
  assert.equal(areasOf(areasDoc, 'IN-UP'), null, 'a state not listed is drawn in one frame');
  assert.equal(areasOf(null, 'IN-PY'), null, 'and so is every state when the list cannot be read');
});

test('Puducherry is listed in its four parts, named as its government names them', () => {
  assert.deepEqual(Object.keys(areasDoc.regions), ['IN-PY']);
  const py = areasDoc.regions['IN-PY'];
  assert.deepEqual(py.areas.map(a => a.name), ['Puducherry', 'Karaikal', 'Mahe', 'Yanam']);
  for (const a of py.areas) assert.ok(py.source.says.includes(a.name), `${a.name} is in the sentence quoted from the source`);
  assert.match(py.source.url, /^https:\/\/www\.py\.gov\.in\//);
  assert.match(py.source.read, /^\d{4}-\d{2}-\d{2}$/);
});

/* The parts a map holds no shape for. Mahe, 9 square kilometres on the west coast,
   is in neither the map of states nor the Lok Sabha map this repository holds: the
   page draws its frame empty and says "Not on this map". Listed here so that a map
   that gains or loses a part is noticed. */
const NOT_ON = { 'IN-PY': { states: ['Mahe'], ls: ['Mahe'] } } as Record<string, { states: string[]; ls: string[] }>;

test('every listed territory: every assembly map has seats in every part, each seat in one; the parts the other maps lack are the listed ones', () => {
  for (const [state, { areas }] of Object.entries(areasDoc.regions)) {
    const region = regions.find(r => r.code === state);
    assert.ok(region, `${state} is a region of the atlas`);
    // the state's outline, which the Lok Sabha map is framed by
    const outline = (feature(states, states.objects.states) as unknown as GeoFC).features
      .find(f => region.sourceNames.includes(String(f.properties.state_ut_name)));
    assert.ok(outline, `${state} is on the map of states`);
    const lacks = (pieces: number[]) => areas.filter((_, i) => !pieces[i]).map(a => a.name);
    assert.deepEqual(lacks(splitByArea(outline.geometry, areas).map(p => p.length)), NOT_ON[state]?.states ?? [], `${state}: the map of states`);
    // its Lok Sabha seats
    const ls = readData<Topology>(`geo/ls/${state}.json`);
    const pcs = (feature(ls, ls.objects.pcs) as unknown as GeoFC).features;
    const pcPieces = areas.map((_, i) => pcs.reduce((n, f) => n + splitByArea(f.geometry, areas)[i].length, 0));
    assert.deepEqual(lacks(pcPieces), NOT_ON[state]?.ls ?? [], `${state}: the Lok Sabha map`);
    // every assembly map of it: current and earlier
    const maps = dataFiles('geo/ac').filter(f => new RegExp(`^geo/ac/${state}(-\\d+)?\\.json$`).test(f));
    assert.ok(maps.length > 0, `${state} has an assembly map`);
    for (const file of maps) {
      const topo = readData<Topology>(file);
      const seats = (feature(topo, topo.objects.acs) as unknown as GeoFC).features.filter(f => f.geometry);
      const count = areas.map(() => 0);
      for (const f of seats) {
        const parts = splitByArea(f.geometry, areas).map(p => p.length > 0);
        assert.equal(parts.filter(Boolean).length, 1, `${file}: seat ${f.properties.no} (${f.properties.ac}) lies in one part`);
        count[parts.indexOf(true)]++;
      }
      assert.ok(count.every(n => n > 0), `${file}: every part holds a seat (${count.join(', ')})`);
    }
  }
});

test('Puducherry: 23 seats in Puducherry, 5 in Karaikal, and Mahe and Yanam one each, by the seats\' own names', () => {
  const { areas } = areasDoc.regions['IN-PY'];
  const topo = readData<Topology>('geo/ac/IN-PY.json');
  const seats = (feature(topo, topo.objects.acs) as unknown as GeoFC).features.filter(f => f.geometry);
  const where = new Map(seats.map(f => [String(f.properties.ac), areas[splitByArea(f.geometry, areas).findIndex(p => p.length > 0)].name]));
  const tally = (name: string) => [...where.values()].filter(v => v === name).length;
  assert.deepEqual(['Puducherry', 'Karaikal', 'Mahe', 'Yanam'].map(tally), [23, 5, 1, 1]);
  assert.equal(where.get('Mahe'), 'Mahe');
  assert.equal(where.get('Yanam'), 'Yanam');
  assert.equal(where.get('Karaikal North'), 'Karaikal');
  assert.equal(where.get('Karaikal South'), 'Karaikal');
});
