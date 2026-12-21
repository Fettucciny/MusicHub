import SwiftUI
import UIKit

/// For You: music to discover, from what the library holds (the server builds it: NetEase's daily
/// picks, YouTube Music's radio after songs you have, more from your artists, the hot chart), and
/// a way back into the library. Tap a card to hear a clip; + adds it. Its search field searches
/// every platform (SearchResults take the page's place while something is typed).
struct ForYouView: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    @State private var sections: [DiscoverSection] = []
    @State private var loading = false
    @State private var error: String?
    @State private var clip = ClipPlayer()
    @State private var adder = Adder()
    @State private var played = 0
    @State private var query = ""
    @State private var submitted = 0

    /// Every song For You shows that can be played in full, each once.
    private var allSongs: [Candidate] {
        var seen = Set<String>()
        return sections.flatMap(\.songs).filter { $0.libraryId == nil && seen.insert($0.id).inserted }
    }

    /// Plays songs from For You (whole songs, streamed by the server), shuffled.
    private func playAll(_ songs: [Candidate], startAt first: Candidate? = nil) {
        let tracks = songs.compactMap(Track.init(listening:))
        guard !tracks.isEmpty else { return }
        clip.stop()
        played += 1
        // shuffled: start on a song the server has made already, so music starts at once
        let start = first ?? songs.filter { $0.ready == true }.randomElement()
        player.play(tracks, startAt: start.flatMap(Track.init(listening:)), shuffled: true)
    }

    var body: some View {
        NavigationStack {
            Group {
                if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    page
                } else {
                    SearchResults(query: $query, submitted: submitted)
                }
            }
            .navigationTitle("For You")
            .playerBarItems()
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "Songs, artists, or a link")
            .searchSuggestions { suggestions }
            .onSubmit(of: .search) { submitted += 1 }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { pasteLink() } label: { Image(systemName: "doc.on.clipboard") }
                        .accessibilityLabel("Add the link on the clipboard")
                }
            }
            .alert("Couldn't add", isPresented: Binding(get: { adder.error != nil }, set: { if !$0 { adder.error = nil } })) {
                Button("OK", role: .cancel) {}
            } message: { Text(adder.error ?? "") }
            .alert("No link on the clipboard", isPresented: $noLink) {
                Button("OK", role: .cancel) {}
            } message: { Text("Copy a link to a song, album or playlist first.") }
        }
    }

    @State private var noLink = false

    /// The link on the clipboard goes into the search field, which offers to add it.
    private func pasteLink() {
        guard let text = UIPasteboard.general.string, text.contains("http") else { noLink = true; return }
        query = text
    }

    /// Artists added lately, offered while the search field is empty.
    @ViewBuilder private var suggestions: some View {
        if query.isEmpty {
            ForEach(recentArtists, id: \.self) { artist in
                Label(artist, systemImage: "clock.arrow.circlepath").searchCompletion(artist)
            }
        }
    }

    private var recentArtists: [String] {
        var seen = Set<String>()
        return library.songs.compactMap { t -> String? in
            let a = t.artist.components(separatedBy: " / ").first ?? ""
            return !a.isEmpty && seen.insert(a).inserted ? a : nil
        }
        .prefix(6).map { $0 }
    }

    private var page: some View {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 28) {
                    header
                    if !library.songs.isEmpty { yourLibrary }
                    if sections.isEmpty && loading {
                        ForEach(0..<3, id: \.self) { _ in placeholderShelf }
                    }
                    ForEach(Array(sections.enumerated()), id: \.element.id) { i, section in
                        shelf(section, big: i == 0)
                            .transition(.opacity.combined(with: .move(edge: .bottom)))
                    }
                    if let error, sections.isEmpty {
                        ContentUnavailableView {
                            Label("Couldn't load For You", systemImage: "wifi.exclamationmark")
                        } description: { Text(error) } actions: {
                            Button("Try Again") { Task { await load(refresh: true) } }
                        }
                    }
                }
                .padding(.vertical)
                .animation(.smooth(duration: 0.45), value: sections.map(\.id))
            }
            .themed()
            .refreshable { await load(refresh: true) }
            .task { if sections.isEmpty { await load(refresh: false) } }
            .onDisappear { clip.stop() }
    }

    // MARK: - Parts

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(greeting).font(.title2.bold())
            Text("New music in the styles you listen to. Tap a cover for a clip, + to add.")
                .font(.subheadline).foregroundStyle(.secondary)
            Button { playAll(allSongs) } label: {
                Label("Play For You", systemImage: "shuffle")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 6)
            }
            .buttonStyle(.borderedProminent)
            .buttonBorderShape(.capsule)
            .disabled(allSongs.isEmpty)
            .padding(.top, 8)
            .symbolEffect(.bounce, value: played)
        }
        .padding(.horizontal)
    }

    private var greeting: String {
        switch Calendar.current.component(.hour, from: .now) {
        case 5..<12: "Good morning"
        case 12..<18: "Good afternoon"
        default: "Good evening"
        }
    }

    /// The whole library, newest first. A song tapped here plays with all of it as the queue, so
    /// next, shuffle and repeat go through every song.
    private var yourLibrary: some View {
        let songs = library.songs.filter { player.canPlay($0) }
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text("Your library").font(.title3.bold())
                Spacer()
                Button {
                    player.play(songs, shuffled: true)
                } label: { Label("Shuffle all", systemImage: "shuffle") }
                .font(.subheadline)
            }
            .padding(.horizontal)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 14) {
                    ForEach(songs) { track in
                        Button { player.play(songs, startAt: track) } label: {
                            VStack(alignment: .leading, spacing: 6) {
                                ZStack(alignment: .bottomTrailing) {
                                    ArtworkView(name: track.artwork, size: 130, corner: 10)
                                    if player.current?.id == track.id {
                                        PlayingBars(playing: player.isPlaying)
                                            .padding(6).background(.ultraThinMaterial, in: Circle()).padding(6)
                                    }
                                }
                                Text(track.title).font(.footnote.weight(.medium)).lineLimit(1)
                                Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                            }
                            .frame(width: 130)
                        }
                        .buttonStyle(PressableStyle())
                        .scrollTransition(.interactive) { view, phase in
                            view.scaleEffect(phase.isIdentity ? 1 : 0.92).opacity(phase.isIdentity ? 1 : 0.7)
                        }
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private func shelf(_ section: DiscoverSection, big: Bool) -> some View {
        let side: CGFloat = big ? 170 : 140
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(section.title).font(.title3.bold()).lineLimit(1)
                    if let s = section.subtitle, !s.isEmpty {
                        Text(s).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                    }
                }
                Spacer()
                Button { playAll(section.songs) } label: {
                    Image(systemName: "play.fill").font(.footnote.weight(.bold))
                        .padding(10).background(.tint.opacity(0.15), in: Circle())
                }
                .accessibilityLabel("Play \(section.title)")
            }
            .padding(.horizontal)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: 14) {
                    ForEach(section.songs) { song in
                        DiscoverCard(song: song, side: side, clip: clip, adder: adder) {
                            playAll(section.songs, startAt: song)
                        }
                            .scrollTransition(.interactive) { view, phase in
                                view.scaleEffect(phase.isIdentity ? 1 : 0.92).opacity(phase.isIdentity ? 1 : 0.7)
                            }
                    }
                }
                .scrollTargetLayout()
                .padding(.horizontal)
            }
            .scrollTargetBehavior(.viewAligned)
        }
    }

    private var placeholderShelf: some View {
        VStack(alignment: .leading, spacing: 10) {
            RoundedRectangle(cornerRadius: 4).fill(.quaternary).frame(width: 180, height: 18).padding(.horizontal)
            HStack(spacing: 14) {
                ForEach(0..<3, id: \.self) { _ in
                    RoundedRectangle(cornerRadius: 12).fill(.quaternary).frame(width: 140, height: 140)
                }
            }
            .padding(.horizontal)
        }
        .phaseAnimator([0.4, 1.0]) { view, phase in view.opacity(phase) } animation: { _ in .easeInOut(duration: 0.9) }
    }

    private func load(refresh: Bool) async {
        guard let api = try? API() else { return }
        loading = true
        defer { loading = false }
        do {
            let got: [DiscoverSection] = try await api.get("v1/discover", query: refresh ? [URLQueryItem(name: "refresh", value: "true")] : [])
            withAnimation(.smooth) { sections = got; error = nil }
        } catch {
            guard !(error is CancellationError) else { return }
            self.error = error.localizedDescription
        }
    }
}

/// A song to discover: its cover (tap for a clip, with a ring for the 30 seconds), names, and +.
struct DiscoverCard: View {
    @Environment(Player.self) private var player
    let song: Candidate
    let side: CGFloat
    let clip: ClipPlayer
    let adder: Adder
    var play: () -> Void = {}
    @State private var progress = 0.0

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button {
                guard let path = song.clipPath else { return }
                clip.toggle(song.id, path: path, start: ClipPlayer.start(for: song.duration), pausing: player)
            } label: {
                ZStack {
                    RemoteArtwork(url: song.artworkUrl, size: side, corner: 12)
                        .shadow(color: .black.opacity(isPlaying ? 0.35 : 0.12), radius: isPlaying ? 14 : 6, y: 4)
                    overlay
                }
                .scaleEffect(isPlaying ? 1.03 : 1)
                .animation(.spring(duration: 0.4, bounce: 0.35), value: isPlaying)
            }
            .buttonStyle(PressableStyle())
            .contextMenu {
                Button(action: play) { Label("Play", systemImage: "play") }
                CandidateMenu(candidate: song, adder: adder, offerPlay: false)
            }
            HStack(alignment: .top, spacing: 4) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(song.title).font(.footnote.weight(.medium)).lineLimit(1)
                    Text(song.artist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer(minLength: 0)
                AddButton(candidate: song, adder: adder, size: .title3)
            }
        }
        .frame(width: side)
        .onChange(of: isPlaying) { _, now in
            progress = 0
            if now { withAnimation(.linear(duration: 30)) { progress = 1 } }
        }
    }

    private var isPlaying: Bool { clip.playing == song.id }

    @ViewBuilder private var overlay: some View {
        if clip.loading == song.id {
            Circle().fill(.ultraThinMaterial).frame(width: 46, height: 46)
            ProgressView()
        } else if isPlaying {
            Circle().fill(.ultraThinMaterial).frame(width: 46, height: 46)
            Circle().trim(from: 0, to: progress).stroke(Color.accentColor, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                .rotationEffect(.degrees(-90)).frame(width: 46, height: 46)
            Image(systemName: "stop.fill").foregroundStyle(.primary)
        } else {
            Image(systemName: "play.fill")
                .font(.footnote).padding(9)
                .background(.ultraThinMaterial, in: Circle())
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                .padding(8)
        }
    }
}

/// Shrinks a little while pressed.
struct PressableStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed ? 0.95 : 1)
            .animation(.spring(duration: 0.25, bounce: 0.3), value: configuration.isPressed)
    }
}
