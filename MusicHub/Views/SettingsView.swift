import SwiftUI
import UIKit

struct SettingsView: View {
    @AppStorage(Appearance.key) private var appearance = Appearance.dark
    @AppStorage(Player.carLyricsKey) private var carLyrics = true
    @AppStorage(Leveling.key) private var evenVolume = true
    @Environment(Player.self) private var player
    @Environment(Library.self) private var library
    @Environment(Downloads.self) private var downloads
    @State private var status: ServerStatus?
    @State private var error: String?
    @State private var order: [String] = Source.all
    @State private var confirmClear = false

    var body: some View {
        @Bindable var downloads = downloads
        NavigationStack {
            Form {
                Section {
                    NavigationLink { ActivityView() } label: {
                        Label("Activity", systemImage: "arrow.down.circle")
                    }
                    .badge(library.needsAttention.count)
                } footer: {
                    Text("Shares on their way, songs downloading, and matches that need a look.")
                }.listRowBackground(Theme.row)
                Section("Server") {
                    NavigationLink("Server and token") { ServerSettingsView {} }
                    if let status {
                        LabeledContent("Version", value: status.version)
                        LabeledContent("Songs", value: "\(status.tracks.values.reduce(0, +))")
                    }
                    if let error { Text(error).foregroundStyle(.red).font(.callout) }
                }.listRowBackground(Theme.row)
                Section {
                    ForEach(order, id: \.self) { Text(Source.name($0)) }
                        .onMove { from, to in
                            order.move(fromOffsets: from, toOffset: to)
                            Task { await saveOrder() }
                        }
                } header: {
                    Text("Where to look first")
                } footer: {
                    Text("Drag to reorder. A song comes from the first source that has it; NetEase gives lossless with VIP, YouTube Music gives 256 kbps AAC with Premium.")
                }.listRowBackground(Theme.row)
                .environment(\.editMode, .constant(.active))
                Section {
                    Picker("Theme", selection: $appearance) {
                        ForEach(Appearance.allCases, id: \.self) { Text($0.label).tag($0) }
                    }
                    .pickerStyle(.segmented)
                    Toggle("Lyrics on CarPlay", isOn: $carLyrics)
                        .onChange(of: carLyrics) { player.carLyricsChanged() }
                } header: { Text("Appearance") } footer: {
                    Text("CarPlay shows the line being sung where the album name goes (songs with timed lyrics).")
                }.listRowBackground(Theme.row)
                Section {
                    Toggle("Even Out Volume", isOn: $evenVolume)
                        .onChange(of: evenVolume) { player.levelingChanged() }
                } header: { Text("Playback") } footer: {
                    Text("Plays every song at about the same volume, as other music apps do. Songs mastered loud are turned down.")
                }.listRowBackground(Theme.row)
                Section("Accounts") {
                    NavigationLink {
                        NetEaseLoginView()
                    } label: {
                        LabeledContent("NetEase", value: neteaseLabel)
                    }
                    LabeledContent("YouTube Premium", value: status?.youtube.cookies == true ? "Cookies set" : "Not set")
                    LabeledContent("YouTube token helper", value: status?.youtube.potProvider == true ? "On" : "Off")
                }.listRowBackground(Theme.row)
                Section {
                    Toggle("Download on Wi-Fi only", isOn: $downloads.wifiOnly)
                    LabeledContent("On this iPhone", value: ByteCountFormatter.string(fromByteCount: downloads.usedBytes, countStyle: .file))
                    Button("Sync everything again") { Task { await library.sync(full: true) } }
                    Button("Remove downloads from this iPhone", role: .destructive) { confirmClear = true }
                } header: { Text("This iPhone") } footer: {
                    Text("Every song in your library is kept on this iPhone so it plays offline. The lossless originals stay on your server.")
                }.listRowBackground(Theme.row)
            }
            .themed()
            .navigationTitle("Settings")
            .playerBarItems()
            .task { await load() }
            .refreshable { await load() }
            .confirmationDialog("Remove all downloaded songs? They download again automatically.",
                                isPresented: $confirmClear, titleVisibility: .visible) {
                Button("Remove Downloads", role: .destructive) { downloads.removeAll() }
            }
        }
    }

    private var neteaseLabel: String {
        guard let n = status?.netease else { return "…" }
        if !n.configured { return "Not set up on the server" }
        if !n.loggedIn { return n.error ?? "Signed out" }
        return (n.nickname ?? "Signed in") + (n.vip == true ? " · VIP" : "")
    }

    private func load() async {
        do {
            let s = try await API().status()
            status = s
            order = s.sourceOrder + Source.all.filter { !s.sourceOrder.contains($0) }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func saveOrder() async {
        struct Saved: Decodable { let sourceOrder: [String] }
        do {
            let _: Saved = try await API().call("PUT", "v1/settings", json: ["source_order": order])
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct ServerSettingsView: View {
    @Environment(Library.self) private var library
    @Environment(\.dismiss) private var dismiss
    let done: () -> Void
    @State private var url = ServerConfig.saved?.url ?? "https://"
    @State private var token = ServerConfig.saved?.token ?? ""
    @State private var checking = false
    @State private var message: String?

    var body: some View {
        Form {
            Section {
                TextField("https://music.example.com", text: $url)
                    .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                SecureField("Token", text: $token)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
            } footer: {
                Text("The address of your MusicHub server and the MUSICHUB_TOKEN from its settings file.")
            }.listRowBackground(Theme.row)
            Button {
                Task { await check() }
            } label: {
                if checking { ProgressView() } else { Text("Connect") }
            }
            .disabled(checking || token.isEmpty)
            if let message { Text(message).foregroundStyle(.secondary) }
        }
        .themed()
        .navigationTitle("Server")
    }

    private func check() async {
        checking = true
        defer { checking = false }
        let config = ServerConfig(url: url, token: token.trimmingCharacters(in: .whitespacesAndNewlines))
        do {
            let status = try await API(config: config).status()
            let changed = ServerConfig.saved?.baseURL != config.baseURL
            ServerConfig.saved = config
            message = "Connected to MusicHub \(status.version)."
            if changed { library.reset() }
            await library.sync()
            done()
        } catch {
            message = error.localizedDescription
        }
    }
}

/// NetEase sign-in by QR code: the server asks NetEase for a code, and you scan it with the
/// NetEase app (from another screen, or save it and use the scanner's photo button).
struct NetEaseLoginView: View {
    @State private var qr: QRLogin?
    @State private var state = "Getting a code…"
    @State private var image: UIImage?

    var body: some View {
        VStack(spacing: 20) {
            if let image {
                Image(uiImage: image).interpolation(.none).resizable().scaledToFit().frame(width: 240, height: 240)
                ShareLink(item: Image(uiImage: image), preview: SharePreview("NetEase sign-in code", image: Image(uiImage: image))) {
                    Label("Save or share the code", systemImage: "square.and.arrow.up")
                }
            }
            Text(state).multilineTextAlignment(.center).foregroundStyle(.secondary)
            Text("Open NetEase Cloud Music → Scan (扫一扫), and scan this code. On this iPhone: save the code, then use the photo button in NetEase's scanner.")
                .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Button("New code") { Task { await start() } }
        }
        .padding()
        .themed()
        .navigationTitle("NetEase")
        .task { await start() }
    }

    private func start() async {
        do {
            let api = try API()
            let login: QRLogin = try await api.call("POST", "v1/netease/qr")
            qr = login
            image = decode(login.qrImage)
            state = "Waiting for you to scan…"
            while !Task.isCancelled {
                try await Task.sleep(for: .seconds(2))
                let check: QRCheck = try await api.get("v1/netease/qr/\(login.key)")
                switch check.status {
                case "ok": state = "Signed in as \(check.nickname ?? "you")."; return
                case "scanned": state = "Scanned. Confirm in the NetEase app."
                case "expired": state = "The code expired. Tap New code."; return
                default: break
                }
            }
        } catch {
            state = error.localizedDescription
        }
    }

    private func decode(_ dataURL: String?) -> UIImage? {
        guard let dataURL, let comma = dataURL.firstIndex(of: ","),
              let data = Data(base64Encoded: String(dataURL[dataURL.index(after: comma)...])) else { return nil }
        return UIImage(data: data)
    }
}
