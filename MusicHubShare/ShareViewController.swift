import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// "Share → MusicHub" from YouTube, YouTube Music, NetEase, Apple Music (or anything with a
/// link): sends the link to the server, optionally into a playlist, then closes.
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        let model = ShareModel(context: extensionContext)
        let host = UIHostingController(rootView: ShareView(model: model))
        addChild(host)
        host.view.frame = view.bounds
        host.view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(host.view)
        host.didMove(toParent: self)
        Task { await model.load() }
    }
}

@MainActor
@Observable
final class ShareModel {
    enum Phase { case loading, ready, sending, sent, failed(String) }

    var phase = Phase.loading
    var url: String?
    var text: String?
    var playlists: [PlaylistSummary] = []
    var playlistId: String?          // nil = library only
    var makePlaylist = true          // a shared playlist/album becomes a playlist
    private weak var context: NSExtensionContext?

    init(context: NSExtensionContext?) { self.context = context }

    var looksLikeList: Bool {
        guard let s = url ?? text else { return false }
        return s.contains("list=") || s.contains("/playlist") || s.contains("/album") && !s.contains("?i=")
    }

    func load() async {
        let items = (context?.inputItems as? [NSExtensionItem]) ?? []
        for provider in items.flatMap({ $0.attachments ?? [] }) {
            if url == nil, provider.hasItemConformingToTypeIdentifier(UTType.url.identifier),
               let u = try? await provider.loadItem(forTypeIdentifier: UTType.url.identifier) as? URL {
                url = u.absoluteString
            } else if text == nil, provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier),
                      let t = try? await provider.loadItem(forTypeIdentifier: UTType.plainText.identifier) as? String {
                text = t
            }
        }
        if url == nil, text == nil, let t = items.first?.attributedContentText?.string { text = t }
        guard url != nil || text != nil else { phase = .failed("Nothing to send: share a link."); return }
        guard let api = try? API() else { phase = .failed(APIError.notSetUp.localizedDescription); return }
        phase = .ready
        playlists = (try? await api.playlists()) ?? []
    }

    func send() {
        phase = .sending
        Task {
            do {
                let api = try API()
                _ = try await api.share(url: url, text: text, playlistId: playlistId,
                                        newPlaylist: playlistId == nil ? makePlaylist : false)
                phase = .sent
                try? await Task.sleep(for: .seconds(0.9))
                close()
            } catch {
                phase = .failed(error.localizedDescription)
            }
        }
    }

    func close() { context?.completeRequest(returningItems: nil) }
}

struct ShareView: View {
    @Bindable var model: ShareModel

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(model.url ?? model.text ?? "…").font(.callout).lineLimit(4).foregroundStyle(.secondary)
                }
                switch model.phase {
                case .loading:
                    ProgressView()
                case .failed(let message):
                    Text(message).foregroundStyle(.red)
                case .sent:
                    Label("Sent. MusicHub is getting it.", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                case .ready, .sending:
                    Section("Add to") {
                        Picker("Playlist", selection: $model.playlistId) {
                            Text("Library only").tag(String?.none)
                            ForEach(model.playlists) { p in Text(p.name).tag(Optional(p.id)) }
                        }
                        if model.looksLikeList && model.playlistId == nil {
                            Toggle("Make it a playlist", isOn: $model.makePlaylist)
                        }
                    }
                }
            }
            .navigationTitle("MusicHub")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { model.close() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Send") { model.send() }
                        .disabled(!isReady)
                }
            }
        }
    }

    private var isReady: Bool {
        if case .ready = model.phase { return true }
        return false
    }
}
