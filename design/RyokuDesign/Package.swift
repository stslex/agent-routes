// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "RyokuDesign",
    platforms: [.macOS(.v26)],
    products: [.library(name: "RyokuDesign", targets: ["RyokuDesign"])],
    targets: [
        .target(name: "RyokuDesign"),
        .executableTarget(name: "DesignGallery", dependencies: ["RyokuDesign"]),
    ]
)
