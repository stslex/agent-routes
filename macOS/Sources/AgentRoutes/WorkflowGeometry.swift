import Foundation
import JavaScriptCore

struct WorkflowGeometry: Decodable {
    struct Link: Decodable {
        struct Shape: Decodable {
            let points, curve, arrow: [CGPoint]
        }
        let from, to: String
        let shape: Shape

        func touches(_ id: String) -> Bool { from == id || to == id }
    }

    let positions: [String: CGPoint]
    let links: [Link]
    let card: CGSize
    let maxCoordinate: CGFloat
    let bounds: CGRect

    struct Topology: Equatable {
        struct Node: Equatable {
            let id: String
            let requires: [String]
        }
        let nodes: [Node]
        let layout: [String: [Int]]
        let horizontal: Bool

        init(_ document: WorkflowDocument, horizontal: Bool) {
            nodes = document.graph.nodes.map { Node(id: $0.id, requires: $0.requires) }
            layout = document.layout
            self.horizontal = horizontal
        }
    }

    // JavaScriptCore executes the same bundled, pure layout functions as Qt.
    // The graph is passed as values, never interpolated into the script.
    @MainActor private static let layout: JSValue? = {
        guard let url = interfaceResource("WorkflowGeometry", "js"),
              let script = try? String(contentsOf: url, encoding: .utf8),
              let context = JSContext() else { return nil }
        context.evaluateScript(script)
        return context.objectForKeyedSubscript("nativeLayout")
    }()

    @MainActor static func build(_ topology: Topology) -> Self? {
        let nodes: [[String: Any]] = topology.nodes.map { ["id": $0.id, "requires": $0.requires] }
        guard let json = layout?.call(withArguments: [nodes, topology.layout, topology.horizontal])?.toString()
        else { return nil }
        return try? JSONDecoder().decode(Self.self, from: Data(json.utf8))
    }
}

struct WorkflowCamera {
    var offset = CGPoint.zero
    var scale: CGFloat = 1
    private var minimumScale: CGFloat = 0.04

    func world(_ p: CGPoint) -> CGPoint {
        CGPoint(x: (p.x - offset.x) / scale, y: (p.y - offset.y) / scale)
    }

    mutating func zoom(_ factor: CGFloat, around location: CGPoint) {
        let anchor = world(location)
        scale = min(3, max(minimumScale, scale * factor))
        offset = CGPoint(x: location.x - anchor.x * scale, y: location.y - anchor.y * scale)
    }

    mutating func fit(_ bounds: CGRect, in size: CGSize, focus: CGRect? = nil) {
        guard !bounds.isEmpty, size.width > 0, size.height > 0 else { self = Self(); return }
        scale = min(1, size.width / bounds.width, size.height / bounds.height)
        minimumScale = min(0.04, scale)
        if focus != nil { scale = max(0.85, scale) }
        func origin(_ size: CGFloat, _ start: CGFloat, _ end: CGFloat, _ center: CGFloat) -> CGFloat {
            if (end - start) * scale <= size { return (size - (start + end) * scale) / 2 }
            return min(-start * scale, max(size - end * scale, size / 2 - center * scale))
        }
        offset = CGPoint(x: origin(size.width, bounds.minX, bounds.maxX, focus?.midX ?? bounds.midX),
                         y: origin(size.height, bounds.minY, bounds.maxY, focus?.midY ?? bounds.midY))
    }
}
