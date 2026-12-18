import SwiftUI
import UIKit

/// Add music from inside the app: paste a link, or search the sources and pick a result.
struct AddView: View {
    @Environment(Library.self) private var library
    @State private var query = ""
    @State private var results: [String: [Candidate]] = [:]
    @State private var searching = false
    @State private var message: String?
    @State private var added: Set<String> = []

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Button {
                        guard let text = UIPasteboard.general.string, !text.isEmpty else {
                            message = "The clipboard has no link."
                            return
                        }
                        Task { await share(text) }
                    } label: {
                        Label("Add the link on the clipboard", systemImage: "doc.on.clipboard")
                    }
                } footer: {
                    Text("Or share from YouTube, YouTube Music, NetEase or Apple Music: tap Share, then MusicHub.")
                }
                if let message {
                    Text(message).font(.callout).foregroundStyle(.secondary)
                }
                ForEach(Source.all, id: \.self) { source in
                    if let list = results[source], !list.isEmpty {
                        Section(Source.name(source)) {
                            ForEach(list) { c in row(c) }
                        }
                    }
                }
            }
            .navigationTitle("Add Music")
            .searchable(text: $query, prompt: "Search NetEase and YouTube")
            .onSubmit(of: .search) { Task { await search() } }
            .overlay { if searching { ProgressView() } }
        }
    }

    private func row(_ c: Candidate) -> some View {
        HStack(spacing: 12) {
            AsyncImage(url: c.artworkUrl.flatMap(URL.init(string:))) { image in
                image.resizable().scaledToFill()
            } placeholder: { Color.secondary.opacity(0.2) }
            .frame(width: 44, height: 44)
            .clipShape(RoundedRectangle(cornerRadius: 6))
            VStack(alignment: .leading, spacing: 2) {
                Text(c.title).lineLimit(1)
                Text([c.artist, c.album ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            if added.contains(c.id) {
                Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
            } else {
                Button {
                    Task {
                        do { try await library.add(c); added.insert(c.id) }
                        catch { message = error.localizedDescription }
                    }
                } label: { Image(systemName: "plus.circle").font(.title2) }
                .buttonStyle(.plain)
            }
        }
    }

    private func search() async {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty, let api = try? API() else { return }
        if links(q) { await share(q); return }
        searching = true
        defer { searching = false }
        do {
            results = try await api.get("v1/search", query: [URLQueryItem(name: "q", value: q)])
            message = results.values.allSatisfy(\.isEmpty) ? "Nothing found." : nil
        } catch {
            message = error.localizedDescription
        }
    }

    private func links(_ text: String) -> Bool { text.contains("http://") || text.contains("https://") }

    private func share(_ text: String) async {
        do {
            let api = try API()
            let job = try await api.share(url: nil, text: text, playlistId: nil, newPlaylist: nil)
            message = "Sent. MusicHub is getting it (see Activity)."
            _ = job
            await library.sync()
        } catch {
            message = error.localizedDescription
        }
    }
}
