import SwiftUI

@main
struct TuneLiftApp: App {
    @NSApplicationDelegateAdaptor private var delegate: Delegate
    @State private var model = Model()

    var body: some Scene {
        Window("TuneLift", id: "main") {
            RootView()
                .environment(model)
                .onAppear {
                    delegate.model = model
                    #if SNAPSHOT
                    Snapshots.run(model)
                    #else
                    model.start()
                    #endif
                }
        }
        .windowResizability(.contentSize)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .help) {
                Button("Show Copied Music in Finder") {
                    NSWorkspace.shared.open(FileManager.default.homeDirectoryForCurrentUser.appending(path: "Music/TuneLift"))
                }
                Button("Show Log") { NSWorkspace.shared.open(Helper.logURL) }
                Button("Licences and Source Code") {
                    NSWorkspace.shared.open(Bundle.main.resourceURL!.appending(path: "Licences"))
                }
            }
        }
    }
}

@MainActor
final class Delegate: NSObject, NSApplicationDelegate {
    weak var model: Model?

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model, model.busy, model.step == .copying || model.step == .importing else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "TuneLift is still working"
        alert.informativeText = "If you quit now, what's already done is kept, and you can carry on next time."
        alert.addButton(withTitle: "Keep Going")
        alert.addButton(withTitle: "Quit")
        return alert.runModal() == .alertFirstButtonReturn ? .terminateCancel : .terminateNow
    }

    func applicationWillTerminate(_ notification: Notification) { model?.shutDown() }
}
