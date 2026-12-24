"""Verify the Qt Quick workflow layout and routing with small draft graphs."""

import importlib.util
import itertools
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_routes


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "desktop extra required")
class WorkflowGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QUrl
        from PySide6.QtQml import QQmlComponent, QQmlEngine
        from PySide6.QtWidgets import QApplication

        cls.enterClassContext(patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}))
        cls.app = QApplication.instance() or QApplication([])
        cls.engine = QQmlEngine()
        cls.component = QQmlComponent(cls.engine)
        # Nix runs tests from a different store path than the installed app.
        ui = Path(agent_routes.__file__).resolve().with_name("ui")
        cls.component.setData(
            b"""
            import QtQuick
            import "WorkflowGeometry.js" as Geometry
            QtObject {
                function inspect(raw) {
                    const d = JSON.parse(raw)
                    const result = Geometry.build(d.nodes, d.edges, d.layout, d.horizontal)
                    // Project QML point values into plain arrays for transport.
                    function pair(p) { return [p.x, p.y] }
                    return JSON.stringify({
                        positions: result.positions,
                        limit: Geometry.maxCoordinate,
                        bounds: result.bounds,
                        links: result.links.map(link => ({
                            from: link.from, to: link.to,
                            points: link.shape.points.map(pair),
                            curve: link.shape.curve.map(pair),
                            arrow: link.shape.arrow.map(pair)
                        }))
                    })
                }
            }
            """,
            QUrl.fromLocalFile(str(ui / "GeometryHarness.qml")),
        )
        cls.harness = cls.component.create()
        if cls.harness is None:
            raise RuntimeError(cls.component.errorString())

    def geometry(self, ids, edges, layout=None, horizontal=False):
        return json.loads(
            self.harness.inspect(
                json.dumps(
                    {
                        "nodes": [{"id": key} for key in ids],
                        "edges": [{"from": start, "to": end} for start, end in edges],
                        "layout": layout or {},
                        "horizontal": horizontal,
                    }
                )
            )
        )

    def assert_clear_connections(self, scene, horizontal=False):
        positions = scene["positions"]
        for edge in scene["links"]:
            with self.subTest(edge=(edge["from"], edge["to"]), horizontal=horizontal):
                x, y = positions[edge["from"]]
                self.assertEqual(edge["points"][0], [x + 216, y + 54] if horizontal else [x + 108, y + 108])
                x, y = positions[edge["to"]]
                self.assertEqual(edge["points"][-1], [x, y + 54] if horizontal else [x + 108, y])
                curve = edge["curve"]
                self.assertEqual(curve[0], edge["points"][0])
                self.assertEqual(curve[-1], edge["points"][-1])
                for x, y in curve:
                    for left, top in positions.values():
                        self.assertFalse(left < x < left + 216 and top < y < top + 108)
                forward_axis = 0 if horizontal else 1
                self.assertLess(edge["arrow"][0][forward_axis], edge["arrow"][1][forward_axis])
                for a, b in zip(edge["points"], edge["points"][1:]):
                    self.assertTrue(a[0] == b[0] or a[1] == b[1])
                    for left, top in positions.values():
                        if a[0] == b[0]:
                            intersects = left < a[0] < left + 216 and (
                                min(a[1], b[1]) < top + 108 and max(a[1], b[1]) > top
                            )
                        else:
                            intersects = top < a[1] < top + 108 and (
                                min(a[0], b[0]) < left + 216 and max(a[0], b[0]) > left
                            )
                        self.assertFalse(intersects, (a, b, left, top))

    def test_dependency_levels_are_stable_centered_and_route_skip_edges(self):
        ids = ["finish", "right", "start", "solo", "left"]
        edges = [
            ("start", "left"), ("start", "right"), ("left", "finish"),
            ("right", "finish"), ("start", "finish"), ("missing", "finish"),
        ]
        scene = self.geometry(ids, edges)
        self.assertEqual(scene, self.geometry(ids, edges))
        x = scene["positions"]
        self.assertEqual(x["start"][1], x["solo"][1])
        self.assertLess(x["start"][1], x["left"][1])
        self.assertLess(x["left"][1], x["finish"][1])
        self.assertEqual(x["left"][1], x["right"][1])
        self.assertLess(x["right"][0], x["left"][0])
        self.assertEqual(x["finish"][0], (x["right"][0] + x["left"][0]) / 2)
        self.assertEqual(len(scene["links"]), 5)
        self.assert_clear_connections(scene)

    def test_diagonal_branches_have_smooth_bends_in_both_orientations(self):
        for horizontal in (False, True):
            scene = self.geometry(["a", "b", "c"], [("a", "b"), ("a", "c")], horizontal=horizontal)
            for edge in scene["links"]:
                curve = edge["curve"]
                self.assertGreater(len(curve), len(edge["points"]))
                self.assertTrue(any(x != u and y != v for (x, y), (u, v) in itertools.pairwise(curve)))
                for corner in edge["points"][1:-1]:
                    self.assertNotIn(corner, curve)
            self.assert_clear_connections(scene, horizontal)

    def test_last_bend_stays_clear_of_the_arrowhead(self):
        scene = self.geometry(["a", "b"], [("a", "b")], {"a": [32, 32], "b": [304, 32]})
        edge = scene["links"][0]
        self.assertEqual(edge["curve"][-2][0], edge["curve"][-1][0])
        self.assertLessEqual(edge["curve"][-2][1], edge["arrow"][0][1])

    def test_reversed_children_follow_their_parents_without_crossing(self):
        for horizontal in (False, True):
            scene = self.geometry(["a", "b", "second", "first"], [("a", "first"), ("b", "second")],
                                  horizontal=horizontal)
            for link in scene["links"]:
                self.assertEqual(len(link["points"]), 2)
            self.assert_clear_connections(scene, horizontal=horizontal)

    def test_cycle_and_self_dependency_have_directed_routes(self):
        ids = ["start", "a", "b", "finish"]
        edges = [("a", "b"), ("b", "a"), ("a", "a"), ("start", "b"), ("b", "finish")]
        scene = self.geometry(ids, edges, horizontal=True)
        x = scene["positions"]
        self.assertLess(x["start"][0], x["a"][0])
        self.assertEqual(x["a"][0], x["b"][0])
        self.assertLess(x["b"][0], x["finish"][0])
        self.assert_clear_connections(scene, horizontal=True)

    def test_manual_card_blocks_both_simple_exits_without_changing_saved_coordinates(self):
        # The cards left and right of the source's output block its horizontal
        # exits, and the card below blocks the direct path to the destination.
        ids = ["source", "target", "left", "right", "below"]
        overrides = {
            "source": [300, 240],
            "target": [300, 620],
            "left": [110, 354],
            "right": [490, 354],
            "below": [300, 474],
        }
        scene = self.geometry(ids, [("source", "target")], overrides)
        self.assertEqual(scene["positions"], overrides)
        self.assert_clear_connections(scene)

        sideways = self.geometry(ids, [("source", "target")], overrides, horizontal=True)
        self.assertEqual(sideways["positions"], overrides)
        self.assert_clear_connections(sideways, horizontal=True)

    def test_port_next_to_another_card_can_leave_by_the_free_side(self):
        layout = {"a": [100, 100], "b": [209, 210], "c": [600, 500], "d": [0, 0]}
        scene = self.geometry(list(layout), [("a", "c")], layout)
        self.assert_clear_connections(scene)

    def test_inserting_a_step_keeps_the_pinned_card_clear_in_both_directions(self):
        for horizontal in (False, True):
            pinned = {"b": [312, 32] if horizontal else [40, 192]}
            edges = [("a", "new"), ("new", "b"), ("b", "c")]
            scene = self.geometry(["a", "new", "b", "c"], edges, pinned, horizontal)
            self.assertEqual(scene["positions"]["b"], pinned["b"])
            for (x, y), (u, v) in itertools.combinations(scene["positions"].values(), 2):
                self.assertTrue(abs(x - u) >= 216 or abs(y - v) >= 108)
            self.assert_clear_connections(scene, horizontal=horizontal)

    def test_all_100_cards_fit_in_persistable_coordinates(self):
        from agent_routes import process

        ids = [f"n{i}" for i in range(100)]
        for horizontal in (False, True):
            for edges in ([], list(itertools.pairwise(ids))):
                scene = self.geometry(ids, edges, horizontal=horizontal)
                self.assertEqual(len(scene["positions"]), 100)
                self.assertEqual(scene["limit"], process.MAX_LAYOUT_COORDINATE)
                for x, y in scene["positions"].values():
                    self.assertLessEqual(max(x, y), scene["limit"])

    def test_close_manual_cards_leave_room_for_the_wire(self):
        layout = {"source": [50, 30], "target": [50, 148]}
        scene = self.geometry(["source", "target"], [("source", "target")], layout)
        self.assert_clear_connections(scene)
