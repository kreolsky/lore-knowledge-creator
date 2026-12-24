// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "lore-audio-capture",
    // WHY: 14.2 is the first release with Core Audio process taps (system audio capture).
    platforms: [.macOS("14.2")],
    targets: [
        .executableTarget(
            name: "lore-audio-capture",
            path: "Sources",
            // WHY: Core Audio calls back on its own threads; every mutable field here is confined
            // to one dispatch queue by hand, which the Swift 6 checker cannot see.
            swiftSettings: [.swiftLanguageMode(.v5)],
            linkerSettings: [
                .linkedFramework("AVFoundation"),
                .linkedFramework("CoreAudio"),
            ]
        ),
    ]
)
