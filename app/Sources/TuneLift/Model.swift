import AppKit
import Observation

enum Step: Int, CaseIterable {
    case welcome, device, library, copying, copied, unplug, openLibrary, review, importing, done

    /// Which of the four headings at the top this belongs to.
    var stage: Int? {
        switch self {
        case .welcome: nil
        case .device, .library: 0
        case .copying, .copied: 1
        case .unplug, .openLibrary, .review: 2
        case .importing, .done: 3
        }
    }
}

enum LibraryChoice: Hashable {
    case existing(String), new
}

struct Problem: Identifiable {
    let id = UUID()
    let message: String, code: String
}

@MainActor @Observable
final class Model {
    var step = Step.welcome
    var devices: [Device] = []
    var device: Device?
    var libraries: [Library] = []
    var choice: LibraryChoice?
    var undoInfo: UndoInfo?
    /// Copy, import and delete one song at a time, instead of copying them all first.
    var saveSpace = false

    var progress: (done: Int, total: Int)?
    var activity = ""
    var pulled: Event?
    var plan: Event?
    var result: Event?
    var cleaned: Event?
    var warnings: [String] = []
    var problem: Problem?
    var busy = false
    var undone: Event?
    /// The library Music opened when it was not the one asked for.
    var unexpectedLibrary: String?

    private var watcher: Helper?
    private var worker: Helper?
    private var libraryPoll: Task<Void, Never>?
    private var knownBeforeNew: Set<String> = []

    var libraryPath: String? {
        if case .existing(let path) = choice { path } else { nil }
    }

    func start() {
        guard watcher == nil else { return }
        let w = Helper()
        watcher = w
        Task {
            do {
                for try await e in w.events(["watch"]) where e.event == "devices" { devicesChanged(e.devices ?? []) }
            } catch { problem = Problem(message: error.localizedDescription, code: "") }
        }
        Task { await refresh() }
    }

    func shutDown() {
        worker?.stop()
        watcher?.closeInput()
    }

    func refresh() async {
        for await e in quietly(["history"]) { undoInfo = e.undo }
        for await e in quietly(["libraries"]) {
            // Keep one added with Choose Other, which the search may not find.
            let found = e.libraries ?? []
            libraries = found + libraries.filter { old in !found.contains { $0.path == old.path } }
            if choice == nil, let c = found.first(where: \.current) { choice = .existing(c.path) }
        }
    }

    private func quietly(_ args: [String]) -> AsyncStream<Event> {
        let events = Helper().events(args)
        return AsyncStream { c in Task { do { for try await e in events { c.yield(e) } } catch {}; c.finish() } }
    }

    private func devicesChanged(_ now: [Device]) {
        devices = now
        if step == .welcome || step == .device {
            if let d = device, !now.contains(d) { device = nil }
            if device == nil, now.count == 1 { device = now[0] }
        }
        if step == .unplug, now.isEmpty { proceedToMusic() }
    }

    // MARK: Choosing

    func addLibrary(_ url: URL) {
        let path = url.path
        guard FileManager.default.fileExists(atPath: path + "/Library.musicdb") else {
            problem = Problem(message: "That isn't a Music library. Look for a file ending in .musiclibrary.", code: "")
            return
        }
        if !libraries.contains(where: { $0.path == path }) {
            libraries.append(Library(path: path, name: url.deletingPathExtension().lastPathComponent, current: path == Self.openLibrary(), modified: 0))
        }
        choice = .existing(path)
    }

    // MARK: Tasks

    private func run(_ args: [String], failTo: Step?, _ handle: @escaping (Event) -> Void) {
        guard !busy else { return }
        busy = true
        progress = nil
        activity = ""
        let h = Helper()
        worker = h
        let awake = ProcessInfo.processInfo.beginActivity(options: [.userInitiated, .idleSystemSleepDisabled], reason: "Copying music")
        Task {
            defer {
                ProcessInfo.processInfo.endActivity(awake)
                busy = false
                worker = nil
            }
            do {
                for try await e in h.events(args) {
                    switch e.event {
                    case "progress":
                        progress = (e.done ?? 0, e.total ?? 0)
                        activity = e.label ?? ""
                    case "info": activity = e.message?.components(separatedBy: "\n").first ?? ""
                    case "warning": warnings.append(e.message ?? "")
                    default: handle(e)
                    }
                }
            } catch {
                let e = error as? HelperError
                if let failTo { step = failTo }
                problem = Problem(message: error.localizedDescription, code: e?.code ?? "")
            }
        }
    }

    func stopWork() { worker?.stop() }

    /// `songsOnly` goes ahead even if there may not be room for the copies made later.
    func copyFromPhone(songsOnly: Bool = false) {
        guard let device else { return }
        step = .copying
        warnings = []
        run(["pull", "--udid", device.udid] + (saveSpace ? ["--list-only"] : songsOnly ? ["--songs-only"] : []), failTo: .library) { [self] e in
            pulled = e
            step = .copied
        }
    }

    func afterCopy() {
        if devices.isEmpty { proceedToMusic() } else { step = .unplug }
    }

    /// Continue once Music has the chosen library open.
    func proceedToMusic() {
        unexpectedLibrary = nil
        if let path = libraryPath, Self.same(path, Self.openLibrary()) {
            review()
        } else {
            knownBeforeNew = Set(libraries.map(\.path) + [Self.openLibrary()].compactMap { $0 })
            step = .openLibrary
        }
    }

    func review() {
        guard let path = libraryPath, let workspace = pulled?.workspace else { return }
        libraryPoll?.cancel()
        step = .review
        plan = nil
        run(["plan", "--workspace", workspace, "--library", path] + (saveSpace ? ["--from-phone"] : []), failTo: nil) { [self] e in plan = e }
    }

    func importNow() {
        guard let path = libraryPath, let workspace = pulled?.workspace else { return }
        step = .importing
        warnings = []
        cleaned = nil
        run(["import", "--workspace", workspace, "--library", path] + (saveSpace ? ["--from-phone"] : []), failTo: .review) { [self] e in
            result = e
            step = .done
            Task { await refresh() }
        }
    }

    /// Delete the copies from the iPhone that Music has its own copy of.
    func deleteCopies() {
        guard let path = libraryPath, let workspace = pulled?.workspace else { return }
        run(["clean", "--workspace", workspace, "--library", path], failTo: nil) { [self] e in cleaned = e }
    }

    func undo() {
        run(["undo"], failTo: nil) { [self] e in
            undone = e
            result = nil
            Task { await refresh() }
            step = .welcome
        }
    }

    func startOver() {
        pulled = nil
        plan = nil
        result = nil
        cleaned = nil
        choice = nil
        step = .welcome
        Task { await refresh() }
    }

    // MARK: Music

    /// Music has no way to be told which library to open. Its own chooser appears if Option is held as it launches.
    func openMusicChooser() {
        guard NSEvent.modifierFlags.contains(.option) else {
            problem = Problem(message: "Hold down the Option (⌥) key, and keep holding it while you click the button.", code: "")
            return
        }
        unexpectedLibrary = nil
        libraryPoll?.cancel()
        libraryPoll = Task {
            for app in Self.runningMusic() { app.terminate() }
            for _ in 0..<40 where !Self.runningMusic().isEmpty { try? await Task.sleep(for: .milliseconds(250)) }
            guard Self.runningMusic().isEmpty else {
                problem = Problem(message: "Music didn't quit. Close any open windows or messages in Music, then try again.", code: "")
                return
            }
            let before = Self.openLibrary()
            guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.apple.Music") else { return }
            _ = try? await NSWorkspace.shared.openApplication(at: url, configuration: .init())
            while !Task.isCancelled, step == .openLibrary {
                try? await Task.sleep(for: .seconds(1))
                guard let now = Self.openLibrary(), !Self.runningMusic().isEmpty else { continue }
                if let path = libraryPath {
                    if Self.same(path, now) { return review() }
                    if !Self.same(now, before) { unexpectedLibrary = now }
                } else if !knownBeforeNew.contains(where: { Self.same($0, now) }) {
                    use(now)
                    return
                } else if !Self.same(now, before) { unexpectedLibrary = now }
            }
        }
    }

    func use(_ path: String) {
        addLibrary(URL(filePath: path))
        if libraryPath == path { review() }
    }

    static func runningMusic() -> [NSRunningApplication] {
        NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.Music")
    }

    static func openLibrary() -> String? {
        let app = "com.apple.Music" as CFString
        CFPreferencesAppSynchronize(app)
        guard let s = CFPreferencesCopyAppValue("library-url" as CFString, app) as? String else { return nil }
        return URL(string: s)?.path
    }

    static func same(_ a: String, _ b: String?) -> Bool {
        guard let b else { return false }
        return URL(filePath: a).resolvingSymlinksInPath().path == URL(filePath: b).resolvingSymlinksInPath().path
    }
}
