import Foundation

struct Device: Decodable, Identifiable, Hashable {
    let udid: String, name: String, wifi: Bool
    var id: String { udid }
}

struct Library: Decodable, Identifiable, Hashable {
    let path: String, name: String
    var current: Bool
    let modified: Double
    var id: String { path }
    var folder: String { ((path as NSString).deletingLastPathComponent as NSString).abbreviatingWithTildeInPath }
}

struct UndoInfo: Decodable { let started: String, library: String, songs: Int, playlists: Int }

/// One line from the helper. Each kind of event fills in only some of these.
struct Event: Decodable {
    let event: String
    var message: String?, code: String?
    var done: Int?, total: Int?, label: String?
    var devices: [Device]?, libraries: [Library]?, undo: UndoInfo?
    var workspace: String?, ready: Int?, protected: Int?, cloud: Int?, playlists: Int?
    var problems: [String]?, notes: [String]?
    var add: Int?, finish: Int?, already: Int?, sameName: [String]?, bytes: Int?
    var libraryTracks: Int?, cloudSynced: Int?, songs: Songs?, hasWork: Bool?
    var added: Int?, backup: String?, spareBytes: Int?, keptBytes: Int?

    /// "songs" is a list of titles in a plan and a count after an undo.
    enum Songs: Decodable {
        case titles([String]), count(Int)
        init(from decoder: Decoder) throws {
            let c = try decoder.singleValueContainer()
            if let n = try? c.decode(Int.self) { self = .count(n) } else { self = .titles(try c.decode([String].self)) }
        }
    }
}

struct HelperError: LocalizedError {
    let message: String, code: String
    var errorDescription: String? { message }
}

/// Runs the bundled Python helper, one process per task.
final class Helper {
    private let process = Process()
    private let input = Pipe()

    static let logURL = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Library/Logs/TuneLift.log")

    private static func logHandle() -> FileHandle {
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        guard let h = try? FileHandle(forWritingTo: logURL) else { return .nullDevice }
        _ = try? h.seekToEnd()
        return h
    }

    func events(_ arguments: [String]) -> AsyncThrowingStream<Event, Error> {
        let output = Pipe()
        process.executableURL = Bundle.main.resourceURL!.appending(path: "helper/tunelift-helper")
        #if SNAPSHOT
        if let path = ProcessInfo.processInfo.environment["TUNELIFT_HELPER"] { process.executableURL = URL(filePath: path) }
        #endif
        process.arguments = arguments
        process.standardOutput = output
        process.standardInput = input
        process.standardError = Self.logHandle()
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return AsyncThrowingStream { continuation in
            // Each helper gets its own thread. FileHandle's async `bytes` reads every file on one shared queue,
            // so the device watcher, which is nearly always waiting, would hold up every other helper.
            Thread.detachNewThread { [process] in
                do {
                    try process.run()
                    var buffer = Data()
                    var failure: HelperError?
                    while true {
                        let chunk = output.fileHandleForReading.availableData
                        if chunk.isEmpty { break }
                        buffer.append(chunk)
                        while let end = buffer.firstIndex(of: 0x0A) {
                            let line = Data(buffer[buffer.startIndex..<end])
                            buffer = Data(buffer[buffer.index(after: end)...])
                            guard let event = try? decoder.decode(Event.self, from: line) else { continue }
                            if event.event == "error" {
                                failure = HelperError(message: event.message ?? "Unknown problem", code: event.code ?? "")
                            } else {
                                continuation.yield(event)
                            }
                        }
                    }
                    process.waitUntilExit()
                    if let failure { throw failure }
                    if process.terminationStatus != 0 {
                        throw HelperError(message: "TuneLift's helper stopped unexpectedly. Details are in ~/Library/Logs/TuneLift.log.", code: "unexpected")
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
        }
    }

    /// Ask it to stop cleanly. It records what it has done, so the work can be resumed.
    func stop() {
        if process.isRunning { process.interrupt() }
    }

    func closeInput() { try? input.fileHandleForWriting.close() }
}
