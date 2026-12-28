import SwiftUI
import UIKit

/// The first page of the player card (PlayerCard draws the background and the rounded edges).
struct NowPlayingView: View {
    let coverSize: CGFloat
    @Environment(Player.self) private var player
    @Environment(Library.self) private var library
    @State private var estimated = false        // timed by MusicHub from the song, not by a lyrics site
    @State private var timing = false           // the server is timing them now
    @State private var showLyrics = false
    @State private var showQueue = false
    @State private var editing = false
    @State private var lines: [LyricLine] = []
    @State private var lyricsState = LyricsState.loading
    @State private var followPausedUntil = Date.distantPast   // the user is scrolling the lyrics
    @State private var tapped = 0                              // haptic on a seek by line

    enum LyricsState { case loading, loaded, none, searching }
    @State private var scrubbing: Double?
    @State private var skips = (back: 0, forward: 0)            // bounces the skip buttons
    @State private var adder = Adder()                          // + for a song played from For You

    var body: some View {
        VStack(spacing: 20) {
            Capsule().fill(.secondary.opacity(0.4)).frame(width: 40, height: 5).padding(.top, 8)
            if let track = player.current {
                Group {
                    if showLyrics {
                        lyricsView.transition(.opacity.combined(with: .scale(scale: 0.96)))
                    } else if showQueue {
                        queueView.transition(.opacity.combined(with: .move(edge: .bottom)))
                    } else {
                        // big while playing, sinks back when paused, slides on a song change
                        ArtworkView(name: track.artwork, size: coverSize, corner: 16)
                            .shadow(color: .black.opacity(player.isPlaying ? 0.45 : 0.2), radius: player.isPlaying ? 28 : 10, y: 12)
                            .scaleEffect(player.isPlaying ? 1 : 0.84)
                            .animation(.spring(duration: 0.5, bounce: 0.35), value: player.isPlaying)
                            .id(track.id)
                            .transition(.asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                                                    removal: .move(edge: .leading).combined(with: .opacity)))
                            .frame(maxHeight: .infinity)
                    }
                }
                .frame(maxHeight: .infinity)
                .animation(.smooth(duration: 0.35), value: showLyrics)
                .animation(.smooth(duration: 0.35), value: showQueue)
                .animation(.spring(duration: 0.45), value: track.id)

                HStack(alignment: .center) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(track.title).font(.title2.bold()).lineLimit(2)
                        Text(track.displayArtist).font(.title3).foregroundStyle(.secondary).lineLimit(1)
                        if track.isStream {
                            Label("From \(Source.name(track.source ?? "")) · not in your library", systemImage: "antenna.radiowaves.left.and.right")
                                .font(.caption).foregroundStyle(.tertiary)
                        } else {
                            Text(track.qualityLabel).font(.caption).foregroundStyle(.tertiary)
                        }
                    }
                    Spacer(minLength: 8)
                    PlaylistMenu(trackId: track.isStream ? nil : track.id) { p in
                        if let c = track.asCandidate { adder.add(c, library: library, to: p) }
                        else { library.attempt { try await library.add(track, to: p) } }
                    } label: {
                        Image(systemName: "text.badge.plus").font(.title3.weight(.semibold))
                            .frame(width: 40, height: 40)
                            .background(.white.opacity(0.12), in: Circle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Add to Playlist")
                    if let c = track.asCandidate {
                        AddButton(candidate: c, adder: adder, size: .title)
                    } else {
                        // a library song: fix its title, artist or album (the file's tags follow)
                        Button { editing = true } label: {
                            Image(systemName: "pencil").font(.title3.weight(.semibold))
                                .frame(width: 40, height: 40)
                                .background(.white.opacity(0.12), in: Circle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Edit Details")
                    }
                }
                .sheet(isPresented: $editing) { EditTrackView(track: track) }
                .alert("Couldn't add", isPresented: Binding(get: { adder.error != nil }, set: { if !$0 { adder.error = nil } })) {
                    Button("OK", role: .cancel) {}
                } message: { Text(adder.error ?? "") }
                .frame(maxWidth: .infinity, alignment: .leading)
                .id("names" + track.id)
                .transition(.opacity.combined(with: .offset(y: 6)))
                .animation(.smooth, value: track.id)

                scrubber
                controls
                if !showLyrics { lyricLine }
                HStack {
                    Button { withAnimation { showLyrics.toggle(); showQueue = false } } label: {
                        Image(systemName: "quote.bubble").symbolVariant(showLyrics ? .fill : .none)
                    }
                    Spacer()
                    Button { player.toggleShuffle() } label: {
                        Image(systemName: "shuffle").foregroundStyle(player.shuffle ? Color.accentColor : .secondary)
                            .symbolEffect(.bounce, value: player.shuffle)
                    }
                    Spacer()
                    Button { cycleRepeat() } label: {
                        Image(systemName: player.repeatMode == .one ? "repeat.1" : "repeat")
                            .contentTransition(.symbolEffect(.replace))
                            .foregroundStyle(player.repeatMode == .off ? .secondary : Color.accentColor)
                    }
                    Spacer()
                    Button { withAnimation { showQueue.toggle(); showLyrics = false } } label: {
                        Image(systemName: "list.bullet").symbolVariant(showQueue ? .circle.fill : .none)
                    }
                }
                .font(.title3)
                .padding(.horizontal, 24)
                .padding(.bottom, 4)
                .task(id: "\(track.id)|\(track.updatedAt)") {
                    // the id changes when the server's copy does (lyrics just timed, say)
                    if lines.isEmpty { lyricsState = .loading }
                    followPausedUntil = .distantPast
                    let text = await Lyrics.load(track: track)
                    withAnimation(.smooth) {
                        lines = text.map(Lyrics.parse) ?? []
                        estimated = text?.contains("[re:MusicHub aligned]") ?? false
                        lyricsState = lines.isEmpty ? .none : .loaded
                    }
                    if Lyrics.isTimed(lines) && (!timing || estimated) { timing = false }
                }
                .task(id: timing) {
                    // while the server times the lyrics (a minute or two), look for them now and then
                    var tries = 0
                    while timing && tries < 20 && !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(15))
                        await library.sync()
                        tries += 1
                    }
                    timing = false
                }
                HStack {
                    Text("Music video").font(.headline)
                    Spacer()
                    Label("Swipe up", systemImage: "chevron.up").font(.caption).foregroundStyle(.secondary)
                        .labelStyle(.titleAndIcon)
                }
                .padding(.bottom, 14)
            } else {
                ContentUnavailableView("Nothing playing", systemImage: "music.note")
            }
        }
        .padding(.horizontal, 24)
        .environment(\.colorScheme, .dark)
    }

    /// The line being sung (glowing) and the next one, under the buttons.
    @ViewBuilder private var lyricLine: some View {
        if Lyrics.isTimed(lines), let now = Lyrics.current(in: lines, at: player.elapsed),
           let i = lines.firstIndex(where: { $0.id == now }) {
            VStack(spacing: 4) {
                Text(lines[i].text.isEmpty ? "♪" : lines[i].text)
                    .font(.headline)
                    .shadow(color: .white.opacity(0.45), radius: 10)
                    .id(now)
                    .transition(.push(from: .bottom))
                if i + 1 < lines.count {
                    Text(lines[i + 1].text).font(.subheadline).foregroundStyle(.tertiary)
                        .id("next\(now)")
                        .transition(.push(from: .bottom))
                }
            }
            .lineLimit(1)
            .frame(maxWidth: .infinity)
            .frame(height: 48)
            .animation(.smooth(duration: 0.35), value: now)
            .contentShape(Rectangle())
            .onTapGesture { withAnimation { showLyrics = true; showQueue = false } }
        }
    }

    private var scrubber: some View {
        VStack(spacing: 4) {
            Slider(value: Binding(get: { scrubbing ?? player.elapsed }, set: { scrubbing = $0 }),
                   in: 0...max(player.duration, 1)) { editing in
                if !editing, let s = scrubbing { player.seek(to: s); scrubbing = nil }
            }
            HStack {
                Text(time(scrubbing ?? player.elapsed)).contentTransition(.numericText())
                Spacer()
                Text("-" + time(max(0, player.duration - (scrubbing ?? player.elapsed)))).contentTransition(.numericText())
            }
            .animation(.default, value: Int(scrubbing ?? player.elapsed))
            .font(.caption.monospacedDigit())
            .foregroundStyle(.secondary)
        }
    }

    private var controls: some View {
        HStack(spacing: 48) {
            Button { skips.back += 1; player.previous() } label: {
                Image(systemName: "backward.fill").font(.title).symbolEffect(.bounce.down, value: skips.back)
            }
            Button { player.togglePlay() } label: {
                Image(systemName: player.isPlaying ? "pause.fill" : "play.fill").font(.system(size: 44))
                    .contentTransition(.symbolEffect(.replace.downUp))
                    .frame(width: 60, height: 60)
            }
            Button { skips.forward += 1; player.next() } label: {
                Image(systemName: "forward.fill").font(.title).symbolEffect(.bounce.down, value: skips.forward)
            }
        }
        .buttonStyle(.plain)
        .sensoryFeedback(.impact(weight: .light), trigger: player.isPlaying)
    }

    private var lyricsView: some View {
        ScrollViewReader { proxy in
            ScrollView {
                let now = Lyrics.current(in: lines, at: player.elapsed)
                let timed = Lyrics.isTimed(lines)
                VStack(alignment: .leading, spacing: 14) {
                    if timed && estimated && !timing {
                        Label("Timed by MusicHub from the song", systemImage: "waveform")
                            .font(.caption2).foregroundStyle(.tertiary)
                    }
                    if timed && timing {
                        Label("MusicHub is lining these lyrics up with this recording. They'll follow along in a minute or two.",
                              systemImage: "waveform.badge.magnifyingglass")
                            .font(.caption).foregroundStyle(.secondary)
                            .symbolEffect(.pulse, options: .repeating)
                    } else if timed && !estimated, let track = player.current, !track.isStream {
                        // lyrics timed for another recording (a live version, a video): time them again
                        Button { retime(track) } label: {
                            Label("Wrong or out of time? Fix them from this recording", systemImage: "waveform")
                        }
                        .font(.caption).foregroundStyle(.secondary)
                    }
                    if !timed && !lines.isEmpty {
                        VStack(alignment: .leading, spacing: 6) {
                            Label("These lyrics have no timing: they can't follow the song or seek.", systemImage: "clock.badge.xmark")
                                .font(.caption).foregroundStyle(.secondary)
                            if timing {
                                Label("MusicHub is timing these lyrics from the song. They'll follow along in a minute or two.",
                                      systemImage: "waveform.badge.magnifyingglass")
                                    .font(.caption).foregroundStyle(.secondary)
                                    .symbolEffect(.pulse, options: .repeating)
                            } else {
                                Button("Look for timed lyrics") { searchLyrics() }.font(.caption)
                            }
                        }
                    }
                    ForEach(lines) { line in
                        Text(line.text.isEmpty ? "♪" : line.text)
                            .font(.title3.weight(.semibold))
                            .foregroundStyle(line.id == now ? .primary : .secondary)
                            .opacity(!timed || line.id == now ? 1 : 0.55)
                            // the line being sung: a little larger, with a soft glow behind it
                            .shadow(color: .white.opacity(line.id == now ? 0.45 : 0), radius: 12)
                            .shadow(color: .white.opacity(line.id == now ? 0.25 : 0), radius: 4)
                            .scaleEffect(line.id == now ? 1.08 : 1, anchor: .leading)
                            .animation(.easeOut(duration: 0.3), value: now)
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

    private func retime(_ track: Track) {
        Task {
            guard let api = try? API(),
                  var req = try? api.request("v1/tracks/\(track.id)/lyrics/align", method: "POST",
                                             query: [URLQueryItem(name: "retime", value: "true")]) else { return }
            req.timeoutInterval = 20
            if (try? await api.send(req)) != nil { withAnimation { timing = true } }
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
            // no timed lyrics anywhere: the server now times these from the song itself
            if !lines.isEmpty && !Lyrics.isTimed(lines) && !track.isStream { withAnimation { timing = true } }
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
                        if i == player.index { PlayingBars(playing: player.isPlaying) }
                    }
                }
                .buttonStyle(.plain)
                .listRowBackground(i == player.index ? Color.white.opacity(0.08) : Color.clear)
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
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

/// The cover, blurred and darkened, filling the screen behind Now Playing; it cross-fades between songs.
struct NowPlayingBackground: View {
    let name: String?
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Color.black
            if let image {
                Image(uiImage: image).resizable().scaledToFill()
                    .blur(radius: 70, opaque: true)
                    .saturation(1.4)
                    .scaleEffect(1.3)
                    .transition(.opacity)
                    .id(name)
            }
            LinearGradient(colors: [.black.opacity(0.15), .black.opacity(0.55)], startPoint: .top, endPoint: .bottom)
        }
        .ignoresSafeArea()
        .animation(.easeInOut(duration: 0.8), value: name)
        .task(id: name) {
            guard let name else { image = nil; return }
            image = ArtworkStore.shared.cachedImage(name)
            if image == nil { image = await ArtworkStore.shared.image(name) }
        }
    }
}
