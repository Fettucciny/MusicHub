import SwiftUI

struct NowPlayingView: View {
    @Environment(Player.self) private var player
    @State private var showLyrics = false
    @State private var showQueue = false
    @State private var lines: [LyricLine] = []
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
                    .disabled(track.hasLyrics == false)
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
                    if track.hasLyrics == true, let text = await Lyrics.load(trackId: track.id) {
                        lines = Lyrics.parse(text)
                    }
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
                VStack(alignment: .leading, spacing: 14) {
                    ForEach(lines) { line in
                        Text(line.text.isEmpty ? "♪" : line.text)
                            .font(.title3.weight(.semibold))
                            .foregroundStyle(line.id == now ? .primary : .secondary)
                            .opacity(line.time == nil || line.id == now ? 1 : 0.6)
                            .id(line.id)
                            .onTapGesture { if let t = line.time { player.seek(to: t) } }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.vertical, 120)
                .onChange(of: now) { _, value in
                    if let value { withAnimation(.easeInOut) { proxy.scrollTo(value, anchor: .center) } }
                }
            }
            .scrollIndicators(.hidden)
            .overlay { if lines.isEmpty { ProgressView() } }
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
