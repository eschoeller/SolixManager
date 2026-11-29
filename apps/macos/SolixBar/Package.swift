// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "SolixBar",
    platforms: [.macOS(.v14)],
    targets: [
        // Everything that does not need a screen, so it can be tested.
        .target(name: "SolixBarCore", path: "Sources/SolixBarCore"),
        .executableTarget(name: "SolixBar", dependencies: ["SolixBarCore"], path: "Sources/SolixBar"),
        .testTarget(
            name: "SolixBarCoreTests",
            dependencies: ["SolixBarCore"],
            path: "Tests/SolixBarCoreTests"
        ),
    ]
)
