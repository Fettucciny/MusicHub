import SwiftUI

struct NowPlayingView: View {
    @Environment(Player.self) private var player
    @State private var showLyrics = false
    @State private var showQueue = false
    @State private var lines: [LyricLine] = []
    @State private var lyricsState = LyricsState.loading
    @State private var followPausedUntil = Date.distantPast   // the user is scrolling the lyrics
    @State private var tapped = 0                              // haptic on a seek by line

    enum LyricsState { case loading, loaded, none, searching }
    @State private var scrubbing: Double?

    var body: some View {
        VStack(spacing: 20) {
            Capsule().fill(.secondary.opacity(0.4)).frame(width: 40, height: 5).padding(.top, 8)
            if let track = player.current {
                Group {
                    if showLyrics { lyricsView } else if showQueue { queueView } else {
                        ArtworkView(name: track.artwork, size: 320, corner: 16)
                            .shadow(radius: 20, y: 10)
                            .frame(maxHeight: .infinity)
                    }
                }
                .frame(maxHeight: .infinity)

                VStack(alignment: .leading, spacing: 4) {
                    Text(track.title).font(.title2.bold()).lineLimit(2)
                    Text(track.displayArtist).font(.title3).foregroundStyle(.secondary).lineLimit(1)
                    Text(track.qualityLabel).font(.caption).foregroundStyle(.tertiary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                scrubber
                controls
                HStack {
                    Button { showLyrics.toggle(); showQueue = false } label: {
                        Image(systemName: "quote.bubble").symbolVariant(showLyrics ? .fill : .none)
                    }
                    Spacer()
                    Button { player.toggleShuffle() } label: {
                        Image(systemName: "shuffle").foregroundStyle(player.shuffle ? Color.accentColor : .secondary)
                    }
                    Spacer()
                    Button { cycleRepeat() } label: {
                        Image(systemName: player.repeatMode == .one ? "repeat.1" : "repeat")
                            .foregroundStyle(player.repeatMode == .off ? .secondary : Color.accentColor)
                    }
                    Spacer()
                    Button { showQueue.toggle(); showLyrics = false } label: {
                        Image(systemName: "list.bullet").symbolVariant(showQueue ? .circle.fill : .none)
                    }
                }
                .font(.title3)
                .padding(.horizontal, 24)
                .padding(.bottom, 12)
                .task(id: track.id) {
                    lines = []
                    lyricsState = .loading
                    followPausedUntil = .distantPast
                    if let text = await Lyrics.load(track: track) { lines = Lyrics.parse(text) }
                    lyricsState = lines.isEmpty ? .none : .loaded
                }
            } else {
                ContentUnavailableView("Nothing playing", systemImage: "music.note")
            }
        }
        .padding(.horizontal, 24)
        .presentationDragIndicator(.hidden)
    }

    private var scrubber: some View {
        VStack(spacing: 4) {
            Slider(value: Binding(get: { scrubbing ?? player.elapsed }, set: { scrubbing = $0 }),
                   in: 0...max(player.duration, 1)) { editing in
                if !editing, let s = scrubbing { player.seek(to: s); scrubbing = nil }
            }
            HStack {
                Text(time(scrubbing ?? player.elapsed))
                Spacer()
                Text("-" + time(max(0, player.duration - (scrubbing ?? player.elapsed))))
            }
            .font(.caption.monospacedDigit())
            .foregroundStyle(.secondary)
        }
    }

    private var controls: some View {
        HStack(spacing: 48) {
            Button { player.previous() } label: { Image(systemName: "backward.fill").font(.title) }
            Button { player.togglePlay() } label: {
                Image(systemName: player.isPlaying ? "pause.fill" : "play.fill").font(.system(size: 44))
            }
            Button { player.next() } label: { Image(systemName: "forward.fill").font(.title) }
        }
        .buttonStyle(.plain)
    }

    private var lyricsView: some View {
        ScrollViewReader { proxy in
            ScrollView {
                let now = Lyrics.current(in: lines, at: player.elapsed)
                let timed = Lyrics.isTimed(lines)
                VStack(alignment: .leading, spacing: 14) {
                    if !timed && !lines.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("These lyrics have no timing: they can't follow the song or seek.", systemImage: "clock.badge.xmark")
                                .font(.caption).foregroundStyle(.secondary)
                            Button("Look for timed lyrics") { searchLyrics() }.font(.caption)
                        }
                    }
                    ForEach(lines) { line in
                        Text(line.text.isEmpty ? "♪" : line.text)
                            .font(.title3.weight(.semibold))
                            .foregroundStyle(line.id == now ? .primary : .secondary)
                            .opacity(!timed || line.id == now ? 1 : 0.55)
                            .scaleEffect(line.id == now ? 1.03 : 1, anchor: .leading)
                            .animation(.easeOut(duration: 0.25), value: now)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .contentShape(Rectangle())
                            .id(line.id)
                            .onTapGesture {
                                // seek by lyric: play from this line
                                guard let t = line.time else { return }
                                player.seek(to: t)
                                if !player.isPlaying { player.resume() }
                                followPausedUntil = .distantPast
                                tapped += 1
                                withAnimation(.easeInOut) { proxy.scrollTo(line.id, anchor: .center) }
                            }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 120)
                .onChange(of: now) { _, value in
                    guard let value, Date() >= followPausedUntil else { return }
                    withAnimation(.easeInOut) { proxy.scrollTo(value, anchor: .center) }
                }
                .onAppear {
                    if let now { proxy.scrollTo(now, anchor: .center) }
                }
            }
            .scrollIndicators(.hidden)
            // while the user scrolls the lyrics (to find a line), stop following the song for a moment
            .onScrollPhaseChange { _, phase in
                if phase != .idle { followPausedUntil = Date().addingTimeInterval(4) }
            }
            .sensoryFeedback(.selection, trigger: tapped)
            .overlay {
                switch lyricsState {
                case .loading, .searching:
                    ProgressView()
                case .none:
                    VStack(spacing: 12) {
                        ContentUnavailableView("No lyrics", systemImage: "quote.bubble")
                        Button("Search again") { searchLyrics() }.buttonStyle(.bordered)
                    }
                case .loaded:
                    EmptyView()
                }
            }
        }
    }

    private func searchLyrics() {
        guard let track = player.current else { return }
        lyricsState = .searching
        Task {
            let text = try? await Lyrics.search(track: track)
            guard player.current?.id == track.id else { return }
            lines = text.map(Lyrics.parse) ?? []
            lyricsState = lines.isEmpty ? .none : .loaded
        }
    }

    private var queueView: some View {
        List {
            ForEach(Array(player.queue.enumerated()), id: \.offset) { i, track in
                Button { player.jump(to: i) } label: {
                    HStack {
                        ArtworkView(name: track.artwork, size: 36)
                        VStack(alignment: .leading) {
                            Text(track.title).lineLimit(1)
                            Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        }
                        Spacer()
                        if i == player.index { Image(systemName: "speaker.wave.2.fill").foregroundStyle(Color.accentColor) }
                    }
                }
                .buttonStyle(.plain)
            }
        }
        .listStyle(.plain)
    }

    private func cycleRepeat() {
        let all = Player.Repeat.allCases
        player.repeatMode = all[(all.firstIndex(of: player.repeatMode)! + 1) % all.count]
    }

    private func time(_ seconds: Double) -> String {
        guard seconds.isFinite else { return "0:00" }
        let s = Int(seconds.rounded())
        return String(format: "%d:%02d", s / 60, s % 60)
    }
}
