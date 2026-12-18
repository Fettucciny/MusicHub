import SwiftUI
import Observation

/// A cover from a source's address (search results, For You), faded in when it arrives.
struct RemoteArtwork: View {
    let url: String?
    var size: CGFloat = 48
    var corner: CGFloat = 6

    var body: some View {
        AsyncImage(url: url.flatMap(URL.init(string:)), transaction: Transaction(animation: .easeOut(duration: 0.25))) { phase in
            switch phase {
            case .success(let image):
                image.resizable().scaledToFill().transition(.opacity)
            default:
                ZStack {
                    LinearGradient(colors: [.accentColor.opacity(0.45), .accentColor.opacity(0.15)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
                    Image(systemName: "music.note").font(.system(size: size * 0.35)).foregroundStyle(.white.opacity(0.8))
                }
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
    }
}

/// The little moving bars beside the song that's playing.
struct PlayingBars: View {
    let playing: Bool

    var body: some View {
        Image(systemName: "waveform")
            .symbolEffect(.variableColor.iterative.dimInactiveLayers, options: .repeating, isActive: playing)
            .foregroundStyle(Color.accentColor)
            .font(.footnote.weight(.semibold))
    }
}

/// Which source a result comes from.
struct SourceBadge: View {
    let source: String

    var body: some View {
        Label(Source.name(source), systemImage: Source.icon(source))
            .labelStyle(.titleAndIcon)
            .font(.caption2.weight(.medium))
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(.quaternary, in: Capsule())
            .foregroundStyle(.secondary)
    }
}

/// Adding a song found by Search or For You, with what became of it. Shared by the rows and cards.
@MainActor
@Observable
final class Adder {
    private(set) var adding: Set<String> = []
    private(set) var added: [String: String] = [:]      // candidate id -> "added" (or the error)
    var error: String?

    func state(_ c: Candidate) -> State {
        if adding.contains(c.id) { return .adding }
        if c.libraryId != nil || added[c.id] != nil { return .added }
        return .none
    }

    enum State { case none, adding, added }

    func add(_ c: Candidate, library: Library, to playlist: Playlist? = nil) {
        guard state(c) == .none || playlist != nil else { return }
        adding.insert(c.id)
        Task {
            defer { adding.remove(c.id) }
            do {
                try await library.add(c, to: playlist)
                withAnimation(.spring(duration: 0.35, bounce: 0.4)) { added[c.id] = "added" }
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}

/// A song from another platform: cover, names, where it's from, ▶ to hear a clip, + to add it.
struct CandidateRow: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    @Environment(Downloads.self) private var downloads
    let candidate: Candidate
    let clip: ClipPlayer
    let adder: Adder
    var showSource = true

    var body: some View {
        HStack(spacing: 12) {
            ZStack {
                RemoteArtwork(url: candidate.artworkUrl, size: 48)
                clipButton
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(candidate.title).lineLimit(1)
                Text([candidate.artist, candidate.album ?? ""].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                HStack(spacing: 6) {
                    if showSource { SourceBadge(source: candidate.source) }
                    if let d = candidate.duration { Text(time(d)).font(.caption2.monospacedDigit()).foregroundStyle(.tertiary) }
                }
            }
            Spacer(minLength: 4)
            AddButton(candidate: candidate, adder: adder)
        }
        .contentShape(Rectangle())
        .onTapGesture { playOrPreview() }
        .contextMenu { CandidateMenu(candidate: candidate, adder: adder) }
    }

    private var clipButton: some View {
        let key = candidate.id
        return ZStack {
            if clip.loading == key {
                Circle().fill(.black.opacity(0.45))
                ProgressView().tint(.white)
            } else if clip.playing == key {
                Circle().fill(.black.opacity(0.45))
                Image(systemName: "waveform").symbolEffect(.variableColor.iterative, options: .repeating)
                    .foregroundStyle(.white)
            }
        }
        .frame(width: 48, height: 48)
        .animation(.easeOut(duration: 0.2), value: clip.playing)
        .animation(.easeOut(duration: 0.2), value: clip.loading)
    }

    /// In the library and on the phone: play it. Otherwise: a clip from the source.
    private func playOrPreview() {
        if let id = candidate.libraryId, let track = library.tracks[id], downloads.isDownloaded(track) {
            clip.stop()
            player.play([track])
        } else if let path = candidate.clipPath {
            clip.toggle(candidate.id, path: path, start: ClipPlayer.start(for: candidate.duration), pausing: player)
        }
    }

    private func time(_ s: Double) -> String { String(format: "%d:%02d", Int(s) / 60, Int(s) % 60) }
}

/// + that turns into a spinner, then a check.
struct AddButton: View {
    @Environment(Library.self) private var library
    let candidate: Candidate
    let adder: Adder
    var size: Font = .title2

    var body: some View {
        let state = adder.state(candidate)
        Button {
            adder.add(candidate, library: library)
        } label: {
            ZStack {
                if state == .adding {
                    ProgressView()
                } else {
                    Image(systemName: state == .added ? "checkmark.circle.fill" : "plus.circle")
                        .font(size)
                        .foregroundStyle(state == .added ? Color.green : Color.accentColor)
                        .contentTransition(.symbolEffect(.replace))
                }
            }
            .frame(width: 34, height: 34)
        }
        .buttonStyle(.plain)
        .disabled(state != .none)
        .sensoryFeedback(.success, trigger: state == .added)
    }
}

/// Long-press menu of a found song.
struct CandidateMenu: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    let candidate: Candidate
    let adder: Adder
    var offerPlay = true

    var body: some View {
        if offerPlay, candidate.libraryId == nil, let track = Track(listening: candidate) {
            Button { player.play([track]) } label: { Label("Play the Whole Song", systemImage: "play") }
            Button { player.playNext(track) } label: { Label("Play Next", systemImage: "text.insert") }
        }
        if adder.state(candidate) == .none {
            Button { adder.add(candidate, library: library) } label: { Label("Add to Library", systemImage: "plus") }
        }
        Menu {
            ForEach(library.sortedPlaylists) { p in
                Button(p.name) { adder.add(candidate, library: library, to: p) }
            }
        } label: { Label("Add to Playlist", systemImage: "music.note.list") }
    }
}
