// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "AgentRoutes",
    platforms: [.macOS(.v26)],
    dependencies: [.package(url: "https://github.com/stslex/SlexUi.git", exact: "1.2.0")],
    targets: [
        .executableTarget(name: "AgentRoutes", dependencies: ["SlexUi"]),
        .testTarget(name: "AgentRoutesTests", dependencies: ["AgentRoutes", "SlexUi"])
    ]
)
