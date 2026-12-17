// swift-tools-version: 5.10
import PackageDescription

let package = Package(
    name: "AgentRoutes",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "AgentRoutes"),
        .testTarget(name: "AgentRoutesTests", dependencies: ["AgentRoutes"])
    ]
)
