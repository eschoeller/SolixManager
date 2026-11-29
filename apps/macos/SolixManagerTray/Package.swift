// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "SolixManagerTray",
    platforms: [.macOS(.v14)],
    targets: [
        // Everything that does not need a screen, so it can be tested.
        .target(name: "SolixManagerTrayCore", path: "Sources/SolixManagerTrayCore"),
        .executableTarget(name: "SolixManagerTray", dependencies: ["SolixManagerTrayCore"], path: "Sources/SolixManagerTray"),
        .testTarget(
            name: "SolixManagerTrayCoreTests",
            dependencies: ["SolixManagerTrayCore"],
            path: "Tests/SolixManagerTrayCoreTests"
        ),
    ]
)
