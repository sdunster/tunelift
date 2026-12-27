#if SNAPSHOT
import SwiftUI

/// Development only: draws each step with sample data to PNG files, so the design can be checked without a phone.
@MainActor
enum Snapshots {
    /// Runs a task while the device watcher is idle, the way the app does. Prints what arrives.
    static func checkHelpers(_ arguments: [String]) {
        let watcher = Helper()
        Task { for try await e in watcher.events(["watch"]) { print("watch:", e.event) } }
        Task {
            try? await Task.sleep(for: .seconds(3))
            let start = Date()
            do { for try await e in Helper().events(arguments) { print("task:", e.event, e.done ?? "", e.ready ?? "") } } catch { print("task failed:", error) }
            print("task finished in", String(format: "%.1f", Date().timeIntervalSince(start)), "s")
            watcher.closeInput()
            exit(0)
        }
    }

    static func run(_ m: Model) {
        if let task = ProcessInfo.processInfo.environment["TUNELIFT_TASK"] { return checkHelpers(task.components(separatedBy: "|")) }
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        func event(_ s: String) -> Event { try! d.decode(Event.self, from: Data(s.utf8)) }
        m.undoInfo = UndoInfo(started: "2026-12-26T20:00", library: "/Users/alex/Music/Music/Music Library.musiclibrary", songs: 13, playlists: 3)
        m.libraries = [Library(path: "/Users/alex/Music/Music/Music Library.musiclibrary", name: "Music Library", current: true, modified: 0),
                       Library(path: "/Volumes/Media/Old Library.musiclibrary", name: "Old Library", current: false, modified: 0)]
        m.pulled = event(#"{"event":"pulled","workspace":"/tmp","ready":1284,"protected":12,"cloud":801,"playlists":9,"problems":["Björk - Jóga: got 12 of 40 bytes"]}"#)
        m.plan = event(#"{"event":"plan","add":1271,"finish":0,"already":13,"playlists":8,"same_name":["Running"],"library_tracks":4639,"cloud_synced":4489,"songs":["Björk - Jóga"],"has_work":true}"#)
        m.result = event(#"{"event":"imported","added":1271,"playlists":8,"problems":[],"spare_bytes":9800000000}"#)
        m.activity = "Scott Joplin - The Entertainer"
        m.progress = (412, 1284)
        let dir = URL(filePath: ProcessInfo.processInfo.environment["SNAPSHOT_DIR"]!)
        let dark = ProcessInfo.processInfo.environment["SNAPSHOT_DARK"] != nil
        NSApp.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        if let icon = ProcessInfo.processInfo.environment["SNAPSHOT_ICON"] { NSApp.applicationIconImage = NSImage(contentsOfFile: icon) }
        Task { @MainActor in
            @MainActor func shoot(_ name: String) async {
                try? await Task.sleep(for: .milliseconds(350))
                let v = NSApp.windows.first { $0.isVisible }!.contentView!
                let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds)!
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
                (dark ? NSColor(white: 0.16, alpha: 1) : NSColor(white: 0.96, alpha: 1)).setFill()
                v.bounds.fill()
                NSGraphicsContext.restoreGraphicsState()
                v.cacheDisplay(in: v.bounds, to: rep)
                try! rep.representation(using: .png, properties: [:])!.write(to: dir.appending(path: name + ".png"))
            }
            await shoot("0-welcome")
            m.step = .device
            await shoot("1-no-device")
            m.devices = [Device(udid: "1", name: "Alex’s iPhone", wifi: false), Device(udid: "2", name: "Old iPhone", wifi: true)]
            m.device = m.devices[0]
            await shoot("2-device")
            m.choice = .existing(m.libraries[0].path)
            for (s, n) in [(Step.library, "3-library"), (.copying, "4-copying"), (.copied, "5-copied"), (.unplug, "6-unplug")] { m.step = s; await shoot(n) }
            m.choice = .existing(m.libraries[1].path)
            m.unexpectedLibrary = "/Users/alex/Music/Music/Music Library.musiclibrary"
            for (s, n) in [(Step.openLibrary, "7-open"), (.review, "8-review"), (.done, "9-done")] { m.step = s; await shoot(n) }
            m.saveSpace = true
            m.cleaned = event(#"{"event":"cleaned","bytes":9800000000,"kept":2,"kept_bytes":14000000}"#)
            for (s, n) in [(Step.library, "s3-library"), (.copied, "s5-copied"), (.unplug, "s6-unplug"), (.importing, "s8-importing"), (.done, "s9-done")] { m.step = s; await shoot(n) }
            exit(0)
        }
    }
}
#endif
