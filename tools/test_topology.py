"""harvest/topology.py: polygons in, the small TopoJSON the pages draw out.

    python3 -m unittest discover -s tools -p 'test_*.py'

What a map built here must hold whatever the source looks like: a border two
seats share is one arc, so the two cannot drift apart; a seat drawn in pieces is
one seat; a small town seat keeps its shape beside a large rural one; and no
ring is simplified to nothing.
"""
import math
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from harvest import topology  # noqa: E402
from harvest.topology import build, decode, point_in_ring, signed_area  # noqa: E402


def square(x, y, side=1.0, extra=()):
    """A square with its corner at (x, y), anticlockwise, closed; `extra` adds points
    along its right-hand edge, bottom to top, as (dx, t)."""
    right = [(x + side + dx, y + side * t) for dx, t in extra]
    return [(x, y), (x + side, y)] + right + [(x + side, y + side), (x, y + side), (x, y)]


def wiggly(x, y, side=1.0, n=40, amp=0.02):
    """A square whose four edges wiggle: many points, the area of the square."""
    pts = []
    for (ax, ay), (bx, by) in zip([(0, 0), (1, 0), (1, 1), (0, 1)], [(1, 0), (1, 1), (0, 1), (0, 0)]):
        for i in range(n):
            t = i / n
            off = amp * math.sin(2 * math.pi * 4 * t)
            px, py = ax + (bx - ax) * t, ay + (by - ay) * t
            nx, ny = (by - ay), -(bx - ax)
            pts.append((x + side * (px + nx * off), y + side * (py + ny * off)))
    return pts + pts[:1]


def area(polygons):
    return sum(abs(signed_area(p[0])) - sum(abs(signed_area(h)) for h in p[1:]) for p in polygons)


class SharedBorders(unittest.TestCase):
    def setUp(self):
        wobble = [(0.0001, 0.3), (0.0002, 0.5), (0.0001, 0.7)]
        self.a = ({"no": 1}, [[square(0, 0, extra=wobble)]])
        self.b = ({"no": 2}, [[[(1, 0), (2, 0), (2, 1), (1, 1)]
                               + [(1 + dx, t) for dx, t in reversed(wobble)] + [(1, 0)]]])
        self.topo, self.report = build([self.a, self.b], "acs", points_per_feature=8)

    def test_a_border_two_features_share_is_one_arc_used_by_both(self):
        arcs = [g["arcs"][0] for g in self.topo["objects"]["acs"]["geometries"]]
        index = lambda a: a if a >= 0 else ~a
        shared = {index(a) for a in arcs[0]} & {index(a) for a in arcs[1]}
        self.assertEqual(len(shared), 1)
        (i,) = shared
        self.assertEqual({a for ring in arcs for a in ring if index(a) == i}, {i, ~i},
                         "one feature walks it forward, the other backward")
        self.assertEqual(len(self.topo["arcs"]), 3)
        self.assertGreater(self.report["shared_length"], 0.1)

    def test_neighbours_meet_exactly_after_simplifying(self):
        one, two = decode(self.topo, "acs")
        edge = lambda poly: {(round(x, 6), round(y, 6)) for x, y in poly[0][0] if abs(x - 1) < 0.01}
        self.assertEqual(edge(one), edge(two))

    def test_outlines_are_wound_clockwise_as_d3_geo_reads_them(self):
        for polygons in decode(self.topo, "acs"):
            for polygon in polygons:
                self.assertLess(signed_area(polygon[0]), 0)

    def test_the_file_is_quantized_delta_encoded_topojson(self):
        self.assertEqual(self.topo["type"], "Topology")
        self.assertEqual(set(self.topo), {"type", "arcs", "transform", "objects"})
        flat = [v for arc in self.topo["arcs"] for point in arc for v in point]
        self.assertTrue(all(isinstance(v, int) for v in flat))
        ends = []
        for arc in self.topo["arcs"]:
            x = y = 0
            for dx, dy in arc:
                x, y = x + dx, y + dy
                ends.append((x, y))
        self.assertTrue(all(0 <= x < topology.QUANTUM and 0 <= y < topology.QUANTUM for x, y in ends))

    def test_the_same_input_gives_the_same_bytes(self):
        again, _ = build([self.a, self.b], "acs", points_per_feature=8)
        self.assertEqual(again, self.topo)

    def test_properties_are_carried_as_given(self):
        self.assertEqual([g["properties"] for g in self.topo["objects"]["acs"]["geometries"]], [{"no": 1}, {"no": 2}])


class Parts(unittest.TestCase):
    def test_a_feature_given_in_two_rows_that_touch_is_one_shape(self):
        topo, _ = build([({"no": 1}, [[square(0, 0)]]), ({"no": 1}, [[square(1, 0)]]), ({"no": 2}, [[square(0, 1, 2)]])],
                        "acs", points_per_feature=12)
        geoms = topo["objects"]["acs"]["geometries"]
        self.assertEqual([g["properties"]["no"] for g in geoms], [1, 2])
        self.assertEqual(geoms[0]["type"], "Polygon")
        self.assertAlmostEqual(area(decode(topo, "acs")[0]), 2.0, places=2)

    def test_a_sliver_is_dropped_and_a_real_second_part_is_kept(self):
        island, sliver = square(3, 0, 0.5), square(5, 5, 0.01)
        topo, _ = build([({"no": 1}, [[square(0, 0)], [island], [sliver]])], "acs", points_per_feature=12)
        (g,) = topo["objects"]["acs"]["geometries"]
        self.assertEqual(g["type"], "MultiPolygon")
        self.assertEqual(len(g["arcs"]), 2)

    def test_a_feature_always_keeps_its_largest_part(self):
        topo, _ = build([({"no": 1}, [[square(0, 0, 0.001)]])], "acs")
        self.assertEqual(topo["objects"]["acs"]["geometries"][0]["type"], "Polygon")

    def test_a_hole_another_feature_fills_is_kept(self):
        inner = square(4, 4, 0.5)
        outer = ({"no": 1}, [[square(0, 0, 10), inner[::-1]]])
        topo, _ = build([outer, ({"no": 2}, [[inner]])], "acs", points_per_feature=10)
        ring_count = [len(g["arcs"]) for g in topo["objects"]["acs"]["geometries"]]
        self.assertEqual(ring_count, [2, 1])
        middle = (4.25, 4.25)
        outer_drawn, inner_drawn = decode(topo, "acs")
        self.assertTrue(point_in_ring(middle, inner_drawn[0][0]))
        self.assertTrue(point_in_ring(middle, outer_drawn[0][1]), "the hole is where the other feature is")

    def test_a_feature_with_nothing_to_draw_stops_the_build(self):
        with self.assertRaises(topology.TopologyError):
            build([({"no": 1}, [[[(0, 0), (1, 1), (0, 0)]]])], "acs")


class Simplifying(unittest.TestCase):
    def test_the_file_is_brought_to_about_the_points_asked_for(self):
        features = [({"no": i + 1}, [[wiggly(i % 3, i // 3)]]) for i in range(9)]
        topo, report = build(features, "acs", points_per_feature=10)
        self.assertLess(report["points"], report["source_points"] / 3)
        # equal shapes tie at the threshold and are kept together, so "about": within twice the budget
        self.assertLessEqual(report["points"], 2 * 10 * 9)

    def test_a_small_seat_keeps_its_area_beside_a_large_one(self):
        small = [({"no": i + 2}, [[wiggly(10 + 0.02 * i, 0, 0.02, n=12, amp=0.2)]]) for i in range(3)]
        features = [({"no": 1}, [[wiggly(0, 0, 10, n=200)]])] + small
        topo, _ = build(features, "acs", points_per_feature=8)
        drawn = decode(topo, "acs")
        for (props, polygons), got in zip(features, drawn):
            was = area([[[(round(x, 5), round(y, 5)) for x, y in ring] for ring in p] for p in polygons])
            self.assertLess(abs(area(got) - was) / was, topology.AREA_DRIFT + 0.02, props)

    def test_no_ring_is_simplified_to_nothing(self):
        features = [({"no": 1}, [[wiggly(0, 0, 10, n=300)]]), ({"no": 2}, [[square(20, 20, 0.004)]])]
        topo, _ = build(features, "acs", points_per_feature=4)
        for polygons in decode(topo, "acs"):
            for polygon in polygons:
                self.assertGreaterEqual(len(set(polygon[0])), 3)
                self.assertNotEqual(signed_area(polygon[0]), 0)


if __name__ == "__main__":
    unittest.main()
