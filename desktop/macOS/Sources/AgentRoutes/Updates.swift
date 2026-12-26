import AppKit
import CryptoKit
import SwiftUI

struct Release: Decodable, Sendable {
    struct Asset: Decodable, Sendable {
        let name: String
        let browser_download_url: URL
        let digest: String?
    }
    let tag_name: String
    let draft, prerelease: Bool
    let assets: [Asset]
    var version: String { String(tag_name.dropFirst("macos-v".count)) }
    static let repository = "stslex/agent-routes"
    static let arch = "macos26-arm64"
    static func components(_ value: String) -> [Int]? {
        let parts = value.split(separator: ".", omittingEmptySubsequences: false)
        let numbers = parts.compactMap { Int($0) }
        guard parts.count == 3, numbers.count == 3, numbers.allSatisfy({ $0 >= 0 }),
              numbers.map(String.init).joined(separator: ".") == value else { return nil }
        return numbers
    }

    var asset: Asset? {
        let name = "AgentRoutes-\(version)-\(Self.arch).zip"
        let url = "https://github.com/\(Self.repository)/releases/download/\(tag_name)/\(name)"
        return assets.first {
            $0.name == name && $0.browser_download_url.absoluteString == url &&
            $0.digest?.range(of: "^sha256:[a-f0-9]{64}$", options: .regularExpression) != nil
        }
    }

    static func latest(_ list: [Release], after current: String) -> Release? {
        guard let installed = components(current) else { return nil }
        return list.filter {
            guard !$0.draft, !$0.prerelease, $0.tag_name.hasPrefix("macos-v"),
                  let parts = components($0.version), installed.lexicographicallyPrecedes(parts) else { return false }
            return $0.asset != nil
        }.max { components($0.version)!.lexicographicallyPrecedes(components($1.version)!) }
    }

    static func fetch(after version: String) async throws -> Release? {
        let url = URL(string: "https://api.github.com/repos/\(repository)/releases?per_page=100")!
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
        request.setValue("AgentRoutes/\(version)", forHTTPHeaderField: "User-Agent")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw Problem("GitHub is unavailable. Try again later.") }
        return latest(try JSONDecoder().decode([Release].self, from: data), after: version)
    }

    func verify(_ data: Data) throws {
        let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        guard asset?.digest == "sha256:" + hash else { throw Problem("The update checksum did not match GitHub.") }
    }

    private func run(_ path: String, _ arguments: [String], expecting output: String? = nil) throws {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: path)
        proc.arguments = arguments
        proc.standardError = FileHandle.nullDevice
        let reply = Pipe()
        if output != nil { proc.standardOutput = reply }
        try proc.run()
        let data = output == nil ? nil : try reply.fileHandleForReading.readToEnd()
        proc.waitUntilExit()
        guard proc.terminationStatus == 0 else { throw Problem("Could not unpack or verify the new app.") }
        if let output {
            let actual = String(decoding: data ?? Data(), as: UTF8.self)
            guard actual.trimmingCharacters(in: .whitespacesAndNewlines) == output else {
                throw Problem("Wrong application or version in this release.")
            }
        }
    }

    static func executable(in app: URL, path: String) throws -> URL {
        let fm = FileManager.default
        let parts = path.split(separator: "/")
        var binary = app
        // Inspect the bundle root and each child without following a link in that component.
        for component in parts {
            guard component != ".", component != "..",
                  try fm.attributesOfItem(atPath: binary.path)[.type] as? FileAttributeType == .typeDirectory else {
                throw Problem("Invalid bundle directory.")
            }
            binary.appendPathComponent(String(component), isDirectory: false)
        }
        guard try fm.attributesOfItem(atPath: binary.path)[.type] as? FileAttributeType == .typeRegular,
              fm.isExecutableFile(atPath: binary.path) else { throw Problem("Missing or invalid executable.") }
        return binary
    }

    func validate(_ candidate: URL, installed: URL) throws {
        let app = candidate.deletingLastPathComponent().resolvingSymlinksInPath()
            .appendingPathComponent(candidate.lastPathComponent, isDirectory: true)
        guard try app.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink == false,
              let bundle = Bundle(url: app), bundle.bundleIdentifier == "io.github.stslex.AgentRoutes",
              bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String == version,
              bundle.object(forInfoDictionaryKey: "LSMinimumSystemVersion") as? String == "26.0",
              bundle.executableURL?.lastPathComponent == "AgentRoutes" else {
            throw Problem("Wrong application or version in this release.")
        }
        try run("/usr/bin/codesign", ["--verify", "--deep", "--strict", app.path])
        for path in ["Contents/MacOS/AgentRoutes", "Contents/Resources/engine/agent-routes"] {
            let binary = try Self.executable(in: app, path: path)
            try run("/usr/bin/lipo", ["-archs", binary.path], expecting: "arm64")
            try run("/usr/bin/codesign", ["--verify", "--strict", binary.path])
        }
        // A Developer ID installation must keep satisfying its original designated requirement.
        var existing: SecStaticCode?
        var replacement: SecStaticCode?
        var info: CFDictionary?
        guard SecStaticCodeCreateWithPath(installed as CFURL, [], &existing) == errSecSuccess,
              let existing, SecCodeCopySigningInformation(existing, SecCSFlags(rawValue: kSecCSSigningInformation), &info) == errSecSuccess,
              let metadata = info as? [String: Any] else { throw Problem("Cannot verify the installed app.") }
        if metadata[kSecCodeInfoTeamIdentifier as String] != nil {
            var requirement: SecRequirement?
            guard SecCodeCopyDesignatedRequirement(existing, [], &requirement) == errSecSuccess,
                  let requirement, SecStaticCodeCreateWithPath(app as CFURL, [], &replacement) == errSecSuccess,
                  let replacement, SecStaticCodeCheckValidity(replacement, [], requirement) == errSecSuccess else {
                throw Problem("The update has a different signing identity.")
            }
        }
    }

    func stage(nextTo installed: URL) async throws -> URL {
        guard let asset else { throw Problem("No matching archive.") }
        let fm = FileManager.default
        let parent = installed.deletingLastPathComponent()
        guard fm.isWritableFile(atPath: parent.path), installed.pathExtension == "app",
              !installed.path.contains("/AppTranslocation/") else {
            throw Problem("Move Agent Routes to a writable Applications folder and reopen it.")
        }
        let (data, response) = try await URLSession.shared.data(from: asset.browser_download_url)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw Problem("Download failed.") }
        try verify(data)
        let temp = parent.appendingPathComponent(".agent-routes-\(UUID().uuidString)")
        try fm.createDirectory(at: temp, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        do {
            let zip = temp.appendingPathComponent("update.zip")
            try data.write(to: zip)
            try run("/usr/bin/ditto", ["-x", "-k", zip.path, temp.path])
            let app = temp.appendingPathComponent("Agent Routes.app")
            try validate(app, installed: installed)
            return app
        } catch {
            try? fm.removeItem(at: temp)
            throw error
        }
    }

    static func swap(_ a: URL, _ b: URL) throws {
        guard renameatx_np(AT_FDCWD, a.path, AT_FDCWD, b.path, UInt32(RENAME_SWAP)) == 0 else {
            throw Problem("Could not replace the app. Check folder permissions.")
        }
    }
}

@MainActor
final class Updates: ObservableObject {
    static let current = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
    @Published var automatic = UserDefaults.standard.object(forKey: "automatic") == nil
        || UserDefaults.standard.bool(forKey: "automatic") {
        didSet {
            UserDefaults.standard.set(automatic, forKey: "automatic")
            if automatic { check() }
        }
    }
    @Published var available: Release?
    @Published var status = "No check yet"
    @Published var busy = false
    var canRestart: () -> Bool = { false }
    private var monitoring: Task<Void, Never>?

    func startMonitoring() {
        guard AppProfile.allowsUpdates, monitoring == nil else { return }
        monitoring = Task { [weak self] in
            while !Task.isCancelled {
                if self?.automatic == true { self?.check() }
                do { try await Task.sleep(for: .seconds(6 * 3600)) } catch { break }
            }
        }
    }

    func check() {
        guard AppProfile.allowsUpdates, !busy else { return }
        busy = true
        status = "Checking GitHub…"
        Task {
            defer { busy = false }
            do {
                available = try await Release.fetch(after: Self.current)
                status = available.map { "Version \($0.version) available" } ?? "No newer build available."
            } catch { status = error.localizedDescription }
        }
    }

    func install(_ release: Release) {
        guard AppProfile.allowsUpdates, !busy, canRestart() else { return }
        busy = true
        status = "Downloading and verifying…"
        Task {
            defer { busy = false }
            do {
                let current = Bundle.main.bundleURL
                let staged = try await release.stage(nextTo: current)
                var keep = false
                defer { if !keep { try? FileManager.default.removeItem(at: staged.deletingLastPathComponent()) } }
                guard canRestart() else { throw Problem("Save edits and finish active work before updating.") }
                try Release.swap(staged, current)
                // Wait for this instance to release the panel lock before reopening.
                let launcher = Process()
                launcher.executableURL = URL(fileURLWithPath: "/bin/sh")
                launcher.arguments = ["-c", #"while kill -0 "$1" 2>/dev/null; do sleep .2; done; exec /usr/bin/open "$2""#,
                                      "relaunch", String(getpid()), current.path]
                do { try launcher.run() }
                catch {
                    keep = true
                    try Release.swap(staged, current)
                    keep = false
                    throw error
                }
                try? FileManager.default.removeItem(at: staged.deletingLastPathComponent())
                keep = true
                NSApp.terminate(nil)
            } catch { status = error.localizedDescription }
        }
    }
}
