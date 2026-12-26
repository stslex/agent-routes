// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "AgentRoutes",
    platforms: [.macOS(.v26)],
    dependencies: [.package(path: "../../design/RyokuDesign")],
    targets: [
        .executableTarget(name: "AgentRoutes", dependencies: ["RyokuDesign"]),
        .testTarget(name: "AgentRoutesTests", dependencies: ["AgentRoutes"])
    ]
)
