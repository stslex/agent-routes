import XCTest
@testable import AgentRoutes

final class WorkflowGeometryTests: XCTestCase {
    @MainActor func testSharedLayoutAndDirectionalPorts() throws {
        let a = WorkflowStep(id: "a"), b = WorkflowStep(id: "b")
        let first = WorkflowStep(id: "first", requires: ["a"])
        let second = WorkflowStep(id: "second", requires: ["b"])
        let end = WorkflowStep(id: "end", requires: ["first", "second", "a"])
        var doc = WorkflowDocument(graph: WorkflowGraph(nodes: [a, b, second, first, end]))
        for horizontal in [false, true] {
            let topology = WorkflowGeometry.Topology(doc, horizontal: horizontal)
            let scene = try XCTUnwrap(WorkflowGeometry.build(topology))
            XCTAssertEqual(scene.links.count, 5)
            XCTAssertEqual(scene.card, CGSize(width: 216, height: 108))
            for link in scene.links {
                let from = CGRect(origin: try XCTUnwrap(scene.positions[link.from]), size: scene.card)
                let to = CGRect(origin: try XCTUnwrap(scene.positions[link.to]), size: scene.card)
                XCTAssertEqual(link.shape.points.first, horizontal ? CGPoint(x: from.maxX, y: from.midY)
                               : CGPoint(x: from.midX, y: from.maxY))
                XCTAssertEqual(link.shape.points.last, horizontal ? CGPoint(x: to.minX, y: to.midY)
                               : CGPoint(x: to.midX, y: to.minY))
                XCTAssertEqual(link.shape.arrow.count, 3)
                XCTAssertEqual(link.shape.curve.first, link.shape.points.first)
                XCTAssertEqual(link.shape.curve.last, link.shape.points.last)
                if link.shape.points.count > 2 {
                    XCTAssertGreaterThan(link.shape.curve.count, link.shape.points.count)
                }
                for point in link.shape.points { XCTAssertTrue(scene.bounds.contains(point)) }
                if link.to != "end" { XCTAssertEqual(link.shape.points.count, 2) }
                for (p, q) in zip(link.shape.points, link.shape.points.dropFirst()) {
                    XCTAssertTrue(p.x == q.x || p.y == q.y)
                    let segment = CGRect(x: min(p.x, q.x), y: min(p.y, q.y), width: abs(p.x-q.x), height: abs(p.y-q.y))
                    for origin in scene.positions.values {
                        XCTAssertFalse(CGRect(origin: origin, size: scene.card).insetBy(dx: 1, dy: 1).intersects(segment))
                    }
                }
            }
            doc.graph.nodes[0].outcome += " Edited"
            XCTAssertEqual(topology, WorkflowGeometry.Topology(doc, horizontal: horizontal))
        }
    }

    @MainActor func testDraftCycleAndManualLayout() throws {
        var doc = WorkflowDocument()
        doc.graph.nodes = [WorkflowStep(id: "a", requires: ["b"]), WorkflowStep(id: "b", requires: ["a"])]
        doc.layout["a"] = [125, 274]
        let scene = try XCTUnwrap(WorkflowGeometry.build(.init(doc, horizontal: false)))
        XCTAssertEqual(scene.links.count, 2)
        XCTAssertEqual(scene.positions["a"], CGPoint(x: 125, y: 274))
        XCTAssertEqual(scene.positions["b"]?.y, 32)
    }

    func testOpeningReadingScaleFitAndZoomAnchor() {
        var camera = WorkflowCamera()
        let size = CGSize(width: 720, height: 560)
        let bounds = CGRect(x: 12, y: 12, width: 256, height: 15988)
        let node = CGRect(x: 32, y: 8032, width: 216, height: 108)
        camera.fit(bounds, in: size, focus: node)
        XCTAssertEqual(camera.scale, 0.85)
        XCTAssertTrue(node.contains(camera.world(CGPoint(x: size.width / 2, y: size.height / 2))))
        let pointer = CGPoint(x: 324, y: 179)
        let anchor = camera.world(pointer)
        camera.zoom(1.7, around: pointer)
        XCTAssertEqual(anchor.x, camera.world(pointer).x, accuracy: 1e-8)
        XCTAssertEqual(anchor.y, camera.world(pointer).y, accuracy: 1e-8)
        camera.fit(bounds, in: size)
        XCTAssertEqual(bounds.height * camera.scale, size.height, accuracy: 1e-8)
        // A 100-step graph can fit below 4%. Pinching back out must still work.
        camera.zoom(1.05, around: pointer)
        camera.zoom(1 / 1.05, around: pointer)
        XCTAssertEqual(bounds.height * camera.scale, size.height, accuracy: 1e-8)
    }
}
