"""Polygons in, a small TopoJSON out: the shape of every map file the pages draw.

    from harvest.topology import build
    topo, report = build(features, object_name="acs", points_per_feature=16)

`features` is a list of (properties, polygons): `polygons` is a list of polygons,
each a list of rings, each a list of (longitude, latitude) pairs, the first ring
of a polygon its outline and the rest its holes (GeoJSON's MultiPolygon
coordinates). Two features with equal `key(properties)` are one feature drawn in
parts: the line between two parts that touch is removed (a dissolve).

What it does, in this order:

  1. Rounds every coordinate to 5 decimals (about a metre), so a border two
     neighbours share is the same points in both.
  2. Drops a part of a feature (an island, a sliver) under `min_part` (3 %) of
     the feature's whole area, and a hole that small unless a neighbour fills it.
     A feature always keeps its largest part.
  3. Cuts the rings into arcs at every point where three or more lines meet, so
     a shared border is one arc, stored once and simplified once: neighbours
     cannot drift apart.
  4. Simplifies each arc (Visvalingam's effective area), keeping its two ends,
     at the one threshold that brings the whole file to about
     `points_per_feature` points a feature. A ring that would come out with
     nothing inside it, or with an area more than 15 % off the one it had,
     gets more of its own points back until it does not: a small town seat keeps
     its shape beside a large rural one.
  5. Quantizes to a 10,000 by 10,000 grid over the bounding box and writes
     delta-encoded arcs, as TopoJSON does.

Outlines are wound clockwise and holes anticlockwise, which is what d3-geo
draws as "inside". Standard library only.
"""
import math

PRECISION = 100_000          # 5 decimals
QUANTUM = 10_000
MIN_PART = 0.03
AREA_DRIFT = 0.15


class TopologyError(ValueError):
    """The polygons cannot be made into a map this module stands behind."""


def signed_area(ring):
    """Shoelace area in the ring's own units; positive when anticlockwise (y up)."""
    s = 0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        s += x1 * y2 - x2 * y1
    return s / 2


def _clean_ring(ring):
    """A closed ring of rounded integer points, no point repeated in a row; None
    when fewer than three corners are left."""
    out = []
    for x, y in ring:
        p = (round(x * PRECISION), round(y * PRECISION))
        if not out or out[-1] != p:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    if len(out) < 3 or signed_area(out + out[:1]) == 0:
        return None
    return out + out[:1]


def point_in_ring(pt, ring):
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _prepare(features, key, min_part):
    """{key: (properties, [rings])}: every ring cleaned, outlines clockwise and holes
    anticlockwise, small parts dropped."""
    grouped, order = {}, []
    for props, polygons in features:
        k = key(props)
        if k not in grouped:
            grouped[k] = (props, [])
            order.append(k)
        for polygon in polygons:
            rings = [_clean_ring(r) for r in polygon]
            if not rings or rings[0] is None:
                continue
            outline = rings[0] if signed_area(rings[0]) < 0 else rings[0][::-1]
            holes = [(r if signed_area(r) > 0 else r[::-1]) for r in rings[1:] if r is not None]
            grouped[k][1].append((outline, holes))
    outlines = {}
    for k in order:
        for outline, _holes in grouped[k][1]:
            outlines[frozenset(outline[:-1])] = outlines.get(frozenset(outline[:-1]), 0) + 1
    out = {}
    for k in order:
        props, parts = grouped[k]
        if not parts:
            raise TopologyError(f'feature {k!r} has no polygon with an area')
        areas = [abs(signed_area(o)) - sum(abs(signed_area(h)) for h in hs) for o, hs in parts]
        total, biggest = sum(areas), max(range(len(parts)), key=lambda i: areas[i])
        rings = []
        for i, (outline, holes) in enumerate(parts):
            if i != biggest and areas[i] < min_part * total:
                continue
            rings.append(outline)
            # a hole stays when it is big, or when another feature's outline fills it
            rings += [h for h in holes
                      if abs(signed_area(h)) >= min_part * total or frozenset(h[:-1]) in outlines]
        out[k] = (props, rings)
    return out, order


def _arcs_of(prepared, order):
    """Cut every ring at the junctions: ({key: [[signed arc index, ...] per ring]}, arcs)."""
    neighbours = {}
    for k in order:
        for ring in prepared[k][1]:
            pts = ring[:-1]
            n = len(pts)
            for i, p in enumerate(pts):
                neighbours.setdefault(p, set()).update((pts[i - 1], pts[(i + 1) % n]))
    junction = {p for p, near in neighbours.items() if len(near) > 2}
    arcs, index, rings_of = [], {}, {}

    def arc_id(points, closed):
        if closed:
            body = points[:-1]
            best = None
            for seq in (body, body[::-1]):
                i = seq.index(min(seq))
                rot = tuple(seq[i:] + seq[:i])
                if best is None or rot < best[0]:
                    best = (rot, seq is body)
            canon, forward = best[0] + best[0][:1], best[1]
        else:
            fwd, rev = tuple(points), tuple(points[::-1])
            canon, forward = (fwd, True) if fwd <= rev else (rev, False)
        if canon not in index:
            index[canon] = len(arcs)
            arcs.append(list(canon))
        i = index[canon]
        return i if forward else ~i

    for k in order:
        out = []
        for ring in prepared[k][1]:
            pts = ring[:-1]
            cuts = [i for i, p in enumerate(pts) if p in junction]
            if not cuts:
                out.append([arc_id(ring, True)])
                continue
            n, pieces = len(pts), []
            for a, b in zip(cuts, cuts[1:] + [cuts[0] + n]):
                pieces.append(arc_id([pts[i % n] for i in range(a, b + 1)], False))
            out.append(pieces)
        rings_of[k] = out
    return rings_of, arcs


def _dissolve(rings, arcs):
    """One feature's rings with the arcs its own parts share removed, and what is
    left joined back into rings."""
    used = {}
    for ring in rings:
        for a in ring:
            used[a] = used.get(a, 0) + 1
    if not any(~a in used for a in used):
        return rings
    left = []
    for a, n in used.items():
        left += [a] * max(0, n - used.get(~a, 0))
    ends = lambda a: (arcs[a][0], arcs[a][-1]) if a >= 0 else (arcs[~a][-1], arcs[~a][0])
    starts = {}
    for a in left:
        starts.setdefault(ends(a)[0], []).append(a)
    out = []
    while left:
        first = left.pop()
        starts[ends(first)[0]].remove(first)
        ring, at = [first], ends(first)[1]
        while at != ends(first)[0]:
            if not starts.get(at):
                raise TopologyError('a dissolved feature does not close into rings')
            nxt = starts[at].pop()
            left.remove(nxt)
            ring.append(nxt)
            at = ends(nxt)[1]
        out.append(ring)
    return out


def _effective_areas(points, kx):
    """Visvalingam: for each inner point, the area of the smallest triangle it was
    the middle of when it was removed (never less than a point removed before it)."""
    n = len(points)
    area = [math.inf] * n
    if n < 3:
        return area
    prev, nxt = list(range(-1, n - 1)), list(range(1, n + 1))

    def tri(i):
        (ax, ay), (bx, by), (cx, cy) = points[prev[i]], points[i], points[nxt[i]]
        return abs((ax - cx) * kx * (by - ay) - (ax - bx) * kx * (cy - ay)) / 2

    import heapq
    heap = [(tri(i), i) for i in range(1, n - 1)]
    heapq.heapify(heap)
    current = {i: a for a, i in heap}
    removed, floor = set(), 0.0
    while heap:
        a, i = heapq.heappop(heap)
        if i in removed or current.get(i) != a:
            continue
        floor = max(floor, a)
        area[i] = floor
        removed.add(i)
        p, q = prev[i], nxt[i]
        nxt[p], prev[q] = q, p
        for j in (p, q):
            if 0 < j < n - 1:
                current[j] = tri(j)
                heapq.heappush(heap, (current[j], j))
    return area


def _ring_points(ring, arcs):
    pts = []
    for a in ring:
        seq = arcs[a] if a >= 0 else arcs[~a][::-1]
        pts += seq if not pts else seq[1:]
    return pts


def _quantizer(arcs):
    xs = [x for arc in arcs for x, _ in arc]
    ys = [y for arc in arcs for _, y in arc]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    sx = (x1 - x0) / (QUANTUM - 1) or 1
    sy = (y1 - y0) / (QUANTUM - 1) or 1
    q = lambda p: (round((p[0] - x0) / sx), round((p[1] - y0) / sy))
    return q, {'scale': [sx / PRECISION, sy / PRECISION], 'translate': [x0 / PRECISION, y0 / PRECISION]}


def build(features, object_name, key=lambda props: props['no'], points_per_feature=16, min_part=MIN_PART):
    """-> (topology, report). `report` says what was kept: features, arcs, points,
    the simplification threshold, and how much of the arcs' length is a border two
    features share."""
    prepared, order = _prepare(features, key, min_part)
    rings_of, arcs = _arcs_of(prepared, order)
    rings_of = {k: _dissolve(rings, arcs) for k, rings in rings_of.items()}

    used = {}
    for rings in rings_of.values():
        for ring in rings:
            for a in ring:
                used[a if a >= 0 else ~a] = used.get(a if a >= 0 else ~a, 0) + 1
    live = sorted(used)
    lat = sum(y for i in live for _, y in arcs[i]) / max(1, sum(len(arcs[i]) for i in live)) / PRECISION
    kx = math.cos(math.radians(lat))
    areas = {i: _effective_areas(arcs[i], kx) for i in live}
    closed = {i for i in live if arcs[i][0] == arcs[i][-1]}
    # each arc's inner points, the one that matters most first
    ranked = {i: sorted(range(1, len(arcs[i]) - 1), key=lambda n, a=areas[i]: -a[n]) for i in live}
    base_keep = {i: (min(2, len(ranked[i])) if i in closed else 0) for i in live}   # a closed arc keeps a triangle

    quantize, transform = _quantizer([arcs[i] for i in live])
    grid = {i: [quantize(p) for p in arcs[i]] for i in live}
    source_area = {id(ring): abs(signed_area(_ring_points(ring, grid)))
                   for rings in rings_of.values() for ring in rings}

    def simplify_arc(i, threshold, keep):
        a, order_ = areas[i], ranked[i]
        n = keep
        while n < len(order_) and a[order_[n]] >= threshold:
            n += 1
        pts, last = [], None
        for at in [0] + sorted(order_[:n]) + [len(arcs[i]) - 1]:
            qp = grid[i][at]
            if qp != last:
                pts.append(qp)
                last = qp
        if len(pts) == 1:
            pts.append(pts[0])
        return pts

    def misshapen(simple):
        """Rings that enclose nothing on the grid, or have lost or gained more than
        `AREA_DRIFT` of the area they had before simplification."""
        bad = []
        for rings in rings_of.values():
            for ring in rings:
                pts = _ring_points(ring, simple)
                area, was = abs(signed_area(pts)), source_area[id(ring)]
                if len(set(pts)) < 3 or area == 0 or (was and abs(area - was) > AREA_DRIFT * was):
                    bad.append(ring)
        return bad

    def settle(threshold):
        """Simplify, giving a misshapen ring more of its own points (twice as many each
        round) until none is. -> (the simplified arcs, how many points that took)."""
        keep = dict(base_keep)
        simple = {i: simplify_arc(i, threshold, keep[i]) for i in live}
        for _ in range(40):
            bad = misshapen(simple)
            if not bad:
                return simple, sum(keep.values()) - sum(base_keep.values())
            grew = set()
            for ring in bad:
                for a in ring:
                    i = a if a >= 0 else ~a
                    if i not in grew and keep[i] < len(ranked[i]):
                        keep[i] = min(len(ranked[i]), max(keep[i] * 2, keep[i] + 1))
                        grew.add(i)
            if not grew:
                break
            for i in grew:
                simple[i] = simplify_arc(i, threshold, keep[i])
        raise TopologyError('a ring keeps a wrong shape on the grid even with every point it has')

    # every arc keeps its two ends; the rest of the budget goes to the points that matter most
    every = sorted((a for i in live for a in areas[i][1:-1]), reverse=True)
    spare = points_per_feature * len(order) - sum(len(simplify_arc(i, math.inf, base_keep[i])) for i in live)
    threshold = math.inf if spare <= 0 else every[spare - 1] if spare <= len(every) else 0.0
    simple, forced = settle(threshold)

    renumber = {i: n for n, i in enumerate(live)}
    out_arcs = []
    for i in live:
        pts, deltas, prev = simple[i], [], (0, 0)
        for p in pts:
            deltas.append([p[0] - prev[0], p[1] - prev[1]])
            prev = p
        out_arcs.append(deltas)

    geometries = []
    for k in order:
        props, _ = prepared[k]
        rings = rings_of[k]
        outlines = [r for r in rings if signed_area(_ring_points(r, arcs)) < 0]
        holes = [r for r in rings if signed_area(_ring_points(r, arcs)) > 0]
        if not outlines:
            raise TopologyError(f'feature {k!r} has no outline left')
        polygons = [[o] for o in outlines]
        for h in holes:
            at = _ring_points(h, arcs)[0]
            home = next((p for p in polygons if point_in_ring(at, _ring_points(p[0], arcs))), polygons[0])
            home.append(h)
        enc = lambda ring: [renumber[a] if a >= 0 else ~renumber[~a] for a in ring]
        if len(polygons) == 1:
            geometries.append({'arcs': [enc(r) for r in polygons[0]], 'type': 'Polygon', 'properties': props})
        else:
            geometries.append({'arcs': [[enc(r) for r in p] for p in polygons], 'type': 'MultiPolygon',
                               'properties': props})

    length = lambda pts: sum(math.hypot((x2 - x1) * kx, y2 - y1) for (x1, y1), (x2, y2) in zip(pts, pts[1:]))
    total = sum(length(arcs[i]) for i in live)
    shared = sum(length(arcs[i]) for i in live if used[i] > 1)
    report = {
        'features': len(order), 'arcs': len(live), 'points': sum(len(a) for a in out_arcs),
        'source_points': sum(len(arcs[i]) for i in live),
        'threshold': threshold, 'shared_length': round(shared / total, 4) if total else 0,
        'forced_points': forced,
    }
    topology = {'type': 'Topology', 'arcs': out_arcs, 'transform': transform,
                'objects': {object_name: {'type': 'GeometryCollection', 'geometries': geometries}}}
    return topology, report


def decode(topology, object_name):
    """{index of geometry: [polygons of rings of (lon, lat)]}, the way a page reads it."""
    sx, sy = topology['transform']['scale']
    tx, ty = topology['transform']['translate']
    arcs = []
    for arc in topology['arcs']:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            pts.append((x * sx + tx, y * sy + ty))
        arcs.append(pts)
    out = []
    for g in topology['objects'][object_name]['geometries']:
        polys = [g['arcs']] if g['type'] == 'Polygon' else g['arcs'] if g['type'] == 'MultiPolygon' else []
        out.append([[_ring_points(ring, arcs) for ring in poly] for poly in polys])
    return out
