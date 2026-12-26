import Foundation

#if AGENT_ROUTES_DEMO && !DEBUG
#error("The demo can only be built in Debug")
#endif

enum AppProfile {
    #if DEBUG && AGENT_ROUTES_DEMO
    static let name = "Agent Routes Demo"
    static let allowsUpdates = false
    static let defaultLanguage = "ru"
    static let home = URL.applicationSupportDirectory.appending(path: name, directoryHint: .isDirectory)

    // Finder relaunches do not retain shell environment overrides. Supply an
    // isolated environment to every new engine, including reconnects.
    static var engineEnvironment: [String: String]? {
        [
            "HOME": home.path,
            "XDG_CONFIG_HOME": home.appending(path: ".config").path,
            "XDG_STATE_HOME": home.appending(path: ".local/state").path,
            "XDG_DATA_HOME": home.appending(path: ".local/share").path,
            "CODEX_HOME": home.appending(path: ".codex").path,
            "PATH": "/usr/bin:/bin", "AGENT_ROUTES_PATH_ONLY": "1"
        ]
    }

    static func prepareDemo() throws {
        guard Bundle.main.bundleIdentifier == "io.github.stslex.AgentRoutes.demo" else {
            throw Problem("Use the dedicated demo bundle")
        }
        try DemoFixtures.seed(home: home)
    }
    #else
    static let name = "Agent Routes"
    static let allowsUpdates = true
    static let defaultLanguage = "system"
    static let engineEnvironment: [String: String]? = nil
    #endif
}
