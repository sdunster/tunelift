import SwiftUI
import UniformTypeIdentifiers

struct RootView: View {
    @Environment(Model.self) private var model

    var body: some View {
        @Bindable var model = model
        VStack(spacing: 0) {
            if let stage = model.step.stage { StageBar(current: stage).padding(.top, 18) }
            Group {
                switch model.step {
                case .welcome: WelcomeView()
                case .device: DeviceView()
                case .library: LibraryView()
                case .copying: WorkingView(title: "\(model.saveSpace ? "Reading" : "Copying from") \(model.device?.name ?? "your iPhone")",
                                           note: "Keep it plugged in. If it asks, unlock it and tap Trust. Nothing on it will be changed.")
                case .copied: CopiedView()
                case .unplug: UnplugView()
                case .openLibrary: OpenLibraryView()
                case .review: ReviewView()
                case .importing: WorkingView(title: "Adding to Music",
                                             note: model.saveSpace
                                                ? "Music will restart, then songs are copied one at a time. Keep your iPhone plugged in once it's asked for, and please don't use Music until this finishes."
                                                : "Music will close and reopen while its library is backed up. Please don't use Music until this finishes.")
                case .done: DoneView()
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(width: 640, height: 560)
        .alert("Something needs your attention", isPresented: Binding(get: { model.problem != nil }, set: { if !$0 { model.problem = nil } }),
               presenting: model.problem) { p in
            if p.code == "automation" {
                Button("Open System Settings") {
                    NSWorkspace.shared.open(URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation")!)
                }
            }
            if p.code.hasPrefix("space") {
                Button("Copy One at a Time") { model.saveSpace = true; model.copyFromPhone() }
                if p.code == "space" { Button("Copy Anyway") { model.copyFromPhone(songsOnly: true) } }
                Button("Cancel", role: .cancel) {}
            } else {
                Button("OK", role: .cancel) {}
            }
        } message: { p in
            Text(p.message + (p.code.hasPrefix("space") ? "\n\nYou can copy one song at a time instead, which needs less free space. It's slower, your iPhone must stay connected, and you can't use Music until it finishes." : ""))
        }
        .alert("Import undone", isPresented: Binding(get: { model.undone != nil }, set: { if !$0 { model.undone = nil } }),
               presenting: model.undone) { _ in Button("OK") {} } message: { e in
            let n = if case .count(let n)? = e.songs { n } else { 0 }
            Text("Removed \(count(n, "song")) and \(count(e.playlists ?? 0, "playlist or folder", "playlists and folders")) from Music. The song files are in the Trash. "
                 + (e.problems ?? []).joined(separator: "\n"))
        }
    }
}

func count(_ n: Int, _ one: String, _ many: String? = nil) -> String {
    "\(n.formatted()) \(n == 1 ? one : many ?? one + "s")"
}

func size(_ bytes: Int?) -> String { Int64(bytes ?? 0).formatted(.byteCount(style: .file)) }

struct StageBar: View {
    let current: Int
    private let names = ["Choose", "Copy", "Review", "Add to Music"]

    var body: some View {
        HStack(spacing: 10) {
            ForEach(names.indices, id: \.self) { i in
                if i > 0 { Rectangle().fill(.quaternary).frame(width: 28, height: 1) }
                HStack(spacing: 6) {
                    Image(systemName: i < current ? "checkmark.circle.fill" : "\(i + 1).circle\(i == current ? ".fill" : "")")
                        .foregroundStyle(i <= current ? AnyShapeStyle(.tint) : AnyShapeStyle(.tertiary))
                    Text(names[i]).font(.callout).fontWeight(i == current ? .semibold : .regular)
                        .foregroundStyle(i == current ? .primary : .secondary)
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Step \(current + 1) of \(names.count): \(names[current])")
    }
}

/// The layout every step shares: heading, content, and buttons along the bottom.
struct Page<Content: View, Buttons: View>: View {
    let title: String, subtitle: String
    @ViewBuilder let content: Content
    @ViewBuilder let buttons: Buttons

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 8) {
                Text(title).font(.title).fontWeight(.semibold)
                Text(subtitle).foregroundStyle(.secondary).multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 60).padding(.top, 26)
            content.frame(maxWidth: .infinity, maxHeight: .infinity).padding(.horizontal, 48).padding(.vertical, 18)
            Divider()
            HStack { buttons }.controlSize(.large).padding(.horizontal, 20).padding(.vertical, 14)
        }
    }
}

struct InfoRow: View {
    let icon: String, title: String, text: String
    var tint: Color = .accentColor

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            Image(systemName: icon).font(.title2).foregroundStyle(tint).frame(width: 30)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).fontWeight(.semibold)
                Text(text).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
        }
        .accessibilityElement(children: .combine)
    }
}

struct WelcomeView: View {
    @Environment(Model.self) private var model
    @State private var confirmUndo = false

    var body: some View {
        VStack(spacing: 0) {
            Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 92, height: 92).padding(.top, 30).accessibilityHidden(true)
            Text("Welcome to TuneLift").font(.largeTitle).fontWeight(.bold).padding(.top, 6)
            Text("Copy the music on your iPhone into the Music app on this Mac.").foregroundStyle(.secondary).padding(.top, 4)
            VStack(spacing: 16) {
                InfoRow(icon: "music.note.list", title: "Brings the details too",
                        text: "Playlists, ratings, play counts, favourites, lyrics and artwork come across with your songs.")
                InfoRow(icon: "iphone", title: "Your iPhone isn't changed", text: "TuneLift only reads from it.")
                InfoRow(icon: "arrow.uturn.backward", title: "You can change your mind",
                        text: "Your Music library is backed up first, and one click takes the new songs out again.")
                InfoRow(icon: "lock", title: "Some songs can't be copied",
                        text: "Apple Music downloads are copy-protected, and songs that are only in iCloud aren't stored on the iPhone.", tint: .secondary)
            }
            .padding(.horizontal, 70).padding(.top, 24)
            Spacer(minLength: 0)
            Divider()
            HStack {
                if let u = model.undoInfo {
                    Button("Undo Last Import…") { confirmUndo = true }.disabled(model.busy)
                        .confirmationDialog("Undo the last import?", isPresented: $confirmUndo) {
                            Button("Remove \(count(u.songs, "Song"))", role: .destructive) { model.undo() }
                        } message: { Text(undoMessage(u)) }
                    if model.busy { ProgressView().controlSize(.small) }
                }
                Spacer()
                Button("Get Started") { model.step = .device }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(model.busy)
            }
            .controlSize(.large).padding(.horizontal, 20).padding(.vertical, 14)
        }
    }
}

func undoMessage(_ u: UndoInfo) -> String {
    "This removes what TuneLift added to \((u.library as NSString).abbreviatingWithTildeInPath), including any changes you've made to those songs since. Their files go to the Trash. Nothing else is touched."
}

struct ChoiceRow: View {
    let icon: String, title: String, detail: String
    var badge: String?
    let selected: Bool
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 14) {
                Image(systemName: icon).font(.title2).frame(width: 30).foregroundStyle(selected ? AnyShapeStyle(.tint) : AnyShapeStyle(.secondary))
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Text(title).fontWeight(.medium)
                        if let badge { Text(badge).font(.caption).padding(.horizontal, 7).padding(.vertical, 2).background(.quaternary, in: .capsule) }
                    }
                    Text(detail).font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                Spacer()
                Image(systemName: selected ? "checkmark.circle.fill" : "circle").font(.title3)
                    .foregroundStyle(selected ? AnyShapeStyle(.tint) : AnyShapeStyle(.tertiary))
            }
            .padding(12)
            .background(selected ? AnyShapeStyle(.tint.opacity(0.1)) : AnyShapeStyle(.quinary), in: .rect(cornerRadius: 10))
            .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(selected ? AnyShapeStyle(.tint) : AnyShapeStyle(.clear), lineWidth: 1.5) }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct DeviceView: View {
    @Environment(Model.self) private var model

    var body: some View {
        Page(title: "Which iPhone?", subtitle: "Connect it with a cable and unlock it. If it asks whether to trust this computer, tap Trust.") {
            if model.devices.isEmpty {
                VStack(spacing: 14) {
                    Image(systemName: "cable.connector").font(.system(size: 46)).foregroundStyle(.secondary)
                    HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Looking for an iPhone…").foregroundStyle(.secondary) }
                }
            } else {
                ScrollView {
                    VStack(spacing: 10) {
                        ForEach(model.devices) { d in
                            ChoiceRow(icon: "iphone", title: d.name, detail: d.wifi ? "Connected over Wi-Fi (a cable is faster)" : "Connected by cable",
                                      selected: model.device == d) { model.device = d }
                        }
                    }
                }
            }
        } buttons: {
            Button("Back") { model.step = .welcome }
            Spacer()
            Button("Continue") { model.step = .library; Task { await model.refresh() } }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(model.device == nil)
        }
    }
}

struct LibraryView: View {
    @Environment(Model.self) private var model
    @State private var choosing = false

    var body: some View {
        @Bindable var model = model
        Page(title: "Which Music library?", subtitle: "Most people have just one. Your songs will be added to the library you pick, alongside what's already there.") {
            VStack(spacing: 12) {
                ScrollView {
                    VStack(spacing: 10) {
                        ForEach(model.libraries) { l in
                            ChoiceRow(icon: "music.note.house", title: l.name, detail: l.folder, badge: l.current ? "Open in Music" : nil,
                                      selected: model.choice == .existing(l.path)) { model.choice = .existing(l.path) }
                        }
                        ChoiceRow(icon: "plus.square.dashed", title: "A new, empty library", detail: "Keeps these songs separate from your own",
                                  selected: model.choice == .new) { model.choice = .new }
                        Button("Choose Another Library…") { choosing = true }.buttonStyle(.link).padding(.top, 4)
                    }
                }
                Toggle(isOn: $model.saveSpace) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Use less space while copying").fontWeight(.medium)
                        Text("Only needed if this Mac is short on space. Songs are copied one at a time, which is slower. Your iPhone must stay connected and you can't use Music until it finishes.")
                            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        } buttons: {
            Button("Back") { model.step = .device }
            Spacer()
            Button(model.saveSpace ? "Find Songs" : "Copy from iPhone") { model.copyFromPhone() }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(model.choice == nil || model.device == nil)
        }
        .fileImporter(isPresented: $choosing, allowedContentTypes: [UTType("com.apple.Music.library") ?? .package]) { r in
            if case .success(let url) = r { model.addLibrary(url) }
        }
    }
}

struct WorkingView: View {
    @Environment(Model.self) private var model
    let title: String, note: String

    var body: some View {
        Page(title: title, subtitle: note) {
            VStack(spacing: 12) {
                if let p = model.progress, p.total > 0 {
                    ProgressView(value: Double(p.done), total: Double(p.total))
                    Text("\(p.done.formatted()) of \(p.total.formatted())").monospacedDigit()
                } else {
                    ProgressView().controlSize(.large)
                }
                Text(model.activity).foregroundStyle(.secondary).lineLimit(2).multilineTextAlignment(.center).frame(height: 36, alignment: .top)
            }
            .frame(maxWidth: 420)
        } buttons: {
            Spacer()
            Button("Stop") { model.stopWork() }
        }
    }
}

struct Details: View {
    let title: String, lines: [String]

    var body: some View {
        if !lines.isEmpty {
            DisclosureGroup(title) {
                ScrollView {
                    Text(lines.joined(separator: "\n")).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 110)
            }
        }
    }
}

struct CopiedView: View {
    @Environment(Model.self) private var model

    var body: some View {
        let e = model.pulled
        let ready = e?.ready ?? 0
        Page(title: ready > 0 ? "\(count(ready, "song")) \(model.saveSpace ? "found" : "copied")" : "No songs to copy",
             subtitle: ready > 0 ? (model.saveSpace ? "They'll be copied into Music one at a time. No other copies are kept on this Mac, so importing them again would need your iPhone." : "They're on this Mac now. Next, they need to go into Music.") : "TuneLift didn't find any songs on this iPhone that it can copy.") {
            VStack(alignment: .leading, spacing: 16) {
                if let n = e?.playlists, n > 0 { InfoRow(icon: "music.note.list", title: count(n, "playlist"), text: "These will be recreated in Music.") }
                if let n = e?.cloud, n > 0 {
                    InfoRow(icon: "icloud", title: "\(count(n, "song")) only in iCloud", text: "They aren't stored on the iPhone. Download them on it first if you want them included.", tint: .secondary)
                }
                if let n = e?.protected, n > 0 {
                    InfoRow(icon: "lock", title: "\(count(n, "song")) copy-protected", text: "Apple Music downloads and some older purchases can't be copied.", tint: .secondary)
                }
                Details(title: "Problems", lines: (e?.notes ?? []) + (e?.problems ?? []) + model.warnings)
                Spacer(minLength: 0)
            }
        } buttons: {
            Button("Start Over") { model.startOver() }
            Spacer()
            Button("Continue") { model.afterCopy() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(ready == 0)
        }
    }
}

struct UnplugView: View {
    @Environment(Model.self) private var model

    var body: some View {
        Page(title: "Now unplug your iPhone", subtitle: "\(model.saveSpace ? "You'll plug it back in shortly." : "TuneLift has everything it needs.") Music can refuse to switch or reopen a library while an iPhone is connected.") {
            VStack(spacing: 14) {
                Image(systemName: "iphone.slash").font(.system(size: 46)).foregroundStyle(.secondary)
                HStack(spacing: 8) { ProgressView().controlSize(.small); Text("Waiting for it to be unplugged…").foregroundStyle(.secondary) }
                if model.devices.contains(where: \.wifi) {
                    Text("It's still connected over Wi-Fi. Turn off Wi-Fi in the iPhone's Settings for now, or continue anyway.")
                        .font(.callout).multilineTextAlignment(.center)
                }
            }
        } buttons: {
            Spacer()
            Button("Continue Anyway") { model.proceedToMusic() }
        }
    }
}

struct OpenLibraryView: View {
    @Environment(Model.self) private var model

    var body: some View {
        let target = model.libraryPath
        let library = model.libraries.first { $0.path == target }
        Page(title: target == nil ? "Create the new library" : "Open the library in Music",
             subtitle: "Only you can switch libraries, so this part needs your help.") {
            VStack(alignment: .leading, spacing: 18) {
                InfoRow(icon: "1.circle", title: "Hold down the Option (⌥) key", text: "It's near the bottom left of the keyboard. Keep holding it.")
                InfoRow(icon: "2.circle", title: "Click Open Music below", text: "Music will restart. Let go of the key when a small window appears.")
                if let library {
                    InfoRow(icon: "3.circle", title: "Click Choose Library", text: "Pick “\(library.name)” in \(library.folder).")
                } else {
                    InfoRow(icon: "3.circle", title: "Click Create Library", text: "Give it any name you like and save it.")
                }
                if let other = model.unexpectedLibrary {
                    VStack(alignment: .leading, spacing: 8) {
                        Label("Music opened a different library: \((other as NSString).abbreviatingWithTildeInPath)", systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                        Button("Use This One Instead") { model.use(other) }
                    }
                }
                Text("If Music says the library is in use by a device, make sure the iPhone is unplugged, wait a minute, and try again.")
                    .font(.callout).foregroundStyle(.secondary)
                Spacer(minLength: 0)
            }
        } buttons: {
            Button("Back") { model.step = .copied }
            Spacer()
            Button("⌥ Open Music") { model.openMusicChooser() }.buttonStyle(.borderedProminent)
        }
    }
}

struct ReviewView: View {
    @Environment(Model.self) private var model

    var body: some View {
        let p = model.plan
        Page(title: "Ready to add your music", subtitle: p == nil ? "Checking your library. If macOS asks whether TuneLift can control Music, click Allow." : "Nothing has been changed in Music yet.") {
            if let p {
                VStack(alignment: .leading, spacing: 14) {
                    InfoRow(icon: "music.note", title: count((p.add ?? 0) + (p.finish ?? 0), "song") + " to add",
                            text: "Going into \((model.libraryPath.map { ($0 as NSString).abbreviatingWithTildeInPath }) ?? ""), which has \(count(p.libraryTracks ?? 0, "song")) now.")
                    if let n = p.playlists, n > 0 { InfoRow(icon: "music.note.list", title: "\(count(n, "playlist")) to create", text: "Smart playlists become ordinary ones, with the songs they hold now.") }
                    if let n = p.already, n > 0 { InfoRow(icon: "checkmark.circle", title: "\(count(n, "song")) already there", text: "These are left as they are.", tint: .secondary) }
                    if let names = p.sameName, !names.isEmpty {
                        InfoRow(icon: "equal.circle", title: "\(count(names.count, "playlist")) skipped", text: "Music already has: \(names.joined(separator: ", ")).", tint: .secondary)
                    }
                    if let n = p.cloudSynced, n > 0 {
                        InfoRow(icon: "icloud", title: "This library syncs with iCloud", text: "New songs will also be uploaded and appear on your other devices.", tint: .orange)
                    }
                    if case .titles(let t)? = p.songs { Details(title: "Songs to add", lines: t) }
                    Spacer(minLength: 0)
                }
            } else if model.busy {
                ProgressView().controlSize(.large)
            } else {
                Button("Try Again") { model.review() }.controlSize(.large)
            }
        } buttons: {
            Button("Back") { model.step = .copied }.disabled(model.busy)
            Spacer()
            if p != nil, p?.hasWork != true {
                Text("There's nothing new to add.").foregroundStyle(.secondary)
                Button("Finish") { model.startOver() }.buttonStyle(.borderedProminent)
            } else {
                Button("Add to Music") { model.importNow() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(p == nil || model.busy)
            }
        }
    }
}

struct DoneView: View {
    @Environment(Model.self) private var model
    @State private var confirmUndo = false

    var body: some View {
        let e = model.result
        let problems = (e?.problems ?? []) + model.warnings
        Page(title: "All done", subtitle: "\(count(e?.added ?? 0, "song")) and \(count(e?.playlists ?? 0, "playlist or folder", "playlists and folders")) are now in Music.") {
            VStack(spacing: 18) {
                Image(systemName: problems.isEmpty ? "checkmark.circle.fill" : "exclamationmark.circle.fill")
                    .font(.system(size: 64)).foregroundStyle(problems.isEmpty ? .green : .orange)
                if problems.isEmpty { Text("Everything was checked and matches your iPhone.").foregroundStyle(.secondary) }
                Details(title: count(problems.count, "thing") + " to know about", lines: problems)
                if model.busy { ProgressView() }
                if let c = model.cleaned {
                    Text("\(size(c.bytes)) freed." + ((c.keptBytes ?? 0) > 0 ? " \(size(c.keptBytes)) was kept, because Music may not have its own copy." : ""))
                        .foregroundStyle(.secondary).multilineTextAlignment(.center)
                } else if let n = e?.spareBytes, n > 0 {
                    VStack(spacing: 8) {
                        Text("Music has its own copies of these songs, so the ones TuneLift made can go.").foregroundStyle(.secondary)
                        Button("Delete Extra Copies (\(size(n)))") { model.deleteCopies() }.disabled(model.busy)
                    }
                }
            }
        } buttons: {
            Button("Undo…") { confirmUndo = true }.disabled(model.busy || model.undoInfo == nil)
                .confirmationDialog("Undo this import?", isPresented: $confirmUndo) {
                    Button("Remove Songs", role: .destructive) { model.undo() }
                } message: { if let u = model.undoInfo { Text(undoMessage(u)) } }
            Spacer()
            Button("Start Over") { model.startOver() }.disabled(model.busy)
            Button("Open Music") { NSWorkspace.shared.open(URL(filePath: "/System/Applications/Music.app")) }
                .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
        }
    }
}
