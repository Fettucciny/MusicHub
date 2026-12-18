import SwiftUI
import UIKit

/// One search for everything: the library (as you type), then NetEase, YouTube Music, Apple Music
/// and YouTube at once. Any result can be heard (▶ a 30-second clip) and added; a link is added
/// as if it had been shared.
struct SearchView: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    @State private var query = ""
    @State private var results: [String: [Candidate]] = [:]
    @State private var searchedFor = ""
    @State private var searching = false
    @State private var message: String?
    @State private var filter = "all"
    @State private var clip = ClipPlayer()
    @State private var adder = Adder()

    var body: some View {
        NavigationStack {
            List {
                if trimmed.isEmpty {
                    emptyState
                } else if isLink {
                    Button { Task { await share(trimmed) } } label: {
                        Label("Add this link", systemImage: "link.badge.plus")
                    }
                } else {
                    librarySection
                    platformSections
                }
                if let message {
                    Text(message).font(.callout).foregroundStyle(.secondary)
                        .transition(.opacity.combined(with: .move(edge: .top)))
                }
            }
            .animation(.snappy, value: resultKey)
            .animation(.snappy, value: filter)
            .themed()
            .navigationTitle("Search")
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "Songs, artists, or a link")
            .searchSuggestions { suggestions }
            .onSubmit(of: .search) { Task { await search() } }
            .task(id: trimmed) {
                // search the platforms once typing pauses
                guard !trimmed.isEmpty, !isLink else { results = [:]; searchedFor = ""; return }
                try? await Task.sleep(for: .milliseconds(650))
                guard !Task.isCancelled else { return }
                await search()
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { pasteLink() } label: { Image(systemName: "doc.on.clipboard") }
                        .accessibilityLabel("Add the link on the clipboard")
                }
            }
            .onDisappear { clip.stop() }
            .alert("Couldn't add", isPresented: Binding(get: { adder.error != nil }, set: { if !$0 { adder.error = nil } })) {
                Button("OK", role: .cancel) {}
            } message: { Text(adder.error ?? "") }
        }
    }

    private var trimmed: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var isLink: Bool { trimmed.contains("http://") || trimmed.contains("https://") }
    private var resultKey: String { searchedFor + "|" + results.values.map { String($0.count) }.joined() }

    // MARK: - Sections

    private var emptyState: some View {
        Section {
            VStack(spacing: 14) {
                HStack(spacing: 18) {
                    ForEach(Source.searchable, id: \.self) { s in
                        Image(systemName: Source.icon(s)).font(.title2).foregroundStyle(.secondary)
                    }
                }
                .symbolEffect(.pulse, options: .repeating.speed(0.5))
                Text("Search every platform at once").font(.headline)
                Text("Your library, NetEase, YouTube Music, Apple Music and YouTube. Tap a result to hear a clip, + to add it. Paste a link to add a song, album or playlist.")
                    .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 28)
        }
        .listRowBackground(Color.clear)
    }

    @ViewBuilder private var librarySection: some View {
        let mine = librarySongs
        if !mine.isEmpty {
            Section {
                ForEach(mine.prefix(filter == "library" ? 50 : 4)) { track in
                    SongRow(track: track, context: mine)
                }
                if mine.count > 4 && filter != "library" {
                    Button("See all \(mine.count) in your library") { withAnimation { filter = "library" } }.font(.callout)
                }
            } header: {
                Label("In your library", systemImage: "music.note.house")
            }.listRowBackground(Theme.row)
        }
    }

    @ViewBuilder private var platformSections: some View {
        if !searchedFor.isEmpty || searching {
            Section {
                Picker("Platform", selection: $filter) {
                    Text("All").tag("all")
                    ForEach(Source.searchable, id: \.self) { s in
                        Text(short(s)).tag(s)
                    }
                }
                .pickerStyle(.segmented)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }.listRowBackground(Theme.row)
        }
        if searching && results.isEmpty {
            Section { ForEach(0..<5, id: \.self) { _ in placeholderRow } }.listRowBackground(Theme.row)
        }
        ForEach(Source.searchable.filter { filter == "all" || filter == "library" || filter == $0 }, id: \.self) { source in
            if let list = results[source], !list.isEmpty {
                Section {
                    ForEach(list.prefix(filter == "all" ? 4 : 12)) { c in
                        CandidateRow(candidate: c, clip: clip, adder: adder, showSource: false)
                            .transition(.opacity.combined(with: .offset(y: 8)))
                    }
                    if filter == "all" && list.count > 4 {
                        Button("More from \(Source.name(source))") { withAnimation { filter = source } }.font(.callout)
                    }
                } header: {
                    HStack {
                        Label(Source.name(source), systemImage: Source.icon(source))
                        if source == "apple" {
                            Spacer()
                            Text("found on the others when added").font(.caption2).textCase(nil)
                        }
                    }
                }.listRowBackground(Theme.row)
            }
        }
        if !searching && !searchedFor.isEmpty && results.values.allSatisfy(\.isEmpty) && librarySongs.isEmpty {
            ContentUnavailableView.search(text: searchedFor)
        }
    }

    private var placeholderRow: some View {
        HStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 6).fill(.quaternary).frame(width: 48, height: 48)
            VStack(alignment: .leading, spacing: 6) {
                RoundedRectangle(cornerRadius: 3).fill(.quaternary).frame(width: 160, height: 12)
                RoundedRectangle(cornerRadius: 3).fill(.quaternary).frame(width: 100, height: 10)
            }
        }
        .phaseAnimator([0.4, 1.0]) { view, phase in view.opacity(phase) } animation: { _ in .easeInOut(duration: 0.8) }
    }

    @ViewBuilder private var suggestions: some View {
        if trimmed.isEmpty {
            ForEach(recentArtists, id: \.self) { artist in
                Label(artist, systemImage: "clock.arrow.circlepath").searchCompletion(artist)
            }
        }
    }

    // MARK: - Work

    private var librarySongs: [Track] {
        let q = trimmed
        guard !q.isEmpty else { return [] }
        return library.songs.filter {
            $0.title.localizedStandardContains(q) || $0.artist.localizedStandardContains(q) || $0.album.localizedStandardContains(q)
        }
    }

    /// Artists added lately, as suggestions for an empty search.
    private var recentArtists: [String] {
        var seen = Set<String>()
        return library.songs.compactMap { t -> String? in
            let a = t.artist.components(separatedBy: " / ").first ?? ""
            return !a.isEmpty && seen.insert(a).inserted ? a : nil
        }
        .prefix(6).map { $0 }
    }

    private func short(_ s: String) -> String {
        switch s { case "netease": "NetEase"; case "ytmusic": "YT Music"; case "apple": "Apple"; default: "YouTube" }
    }

    private func search() async {
        let q = trimmed
        guard !q.isEmpty, !isLink, q != searchedFor || results.isEmpty, let api = try? API() else { return }
        searching = true
        defer { searching = false }
        do {
            let found: [String: [Candidate]] = try await api.get("v1/search", query: [
                URLQueryItem(name: "q", value: q), URLQueryItem(name: "apple", value: "true")])
            guard q == trimmed else { return }          // typed on meanwhile
            withAnimation(.snappy) {
                results = found
                searchedFor = q
                message = nil
                if filter == "library" { filter = "all" }
            }
        } catch {
            guard !(error is CancellationError) else { return }
            message = error.localizedDescription
        }
    }

    private func pasteLink() {
        guard let text = UIPasteboard.general.string, text.contains("http") else {
            withAnimation { message = "The clipboard has no link." }
            return
        }
        Task { await share(text) }
    }

    private func share(_ text: String) async {
        do {
            _ = try await API().share(url: nil, text: text, playlistId: nil, newPlaylist: nil)
            withAnimation { message = "Sent. MusicHub is getting it (see Activity)."; query = "" }
            await library.sync()
        } catch {
            withAnimation { message = error.localizedDescription }
        }
    }
}
