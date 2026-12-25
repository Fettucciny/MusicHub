import AVKit
import SwiftUI

/// The player: a tall card that flies out of the rail (or the system's side bar). Its first page is
/// Now Playing; swiping up shows the song's music video and songs like it. Swipe right, or drag
/// the grabber down, or tap outside it to put it away.
struct PlayerCard: View {
    @Environment(Player.self) private var player
    let close: () -> Void
    @State private var position = ScrollPosition(edge: .top)
    @State private var scrolled = false
    @State private var pull: CGFloat = 0          // swiping it away

    var body: some View {
        GeometryReader { geo in
            ScrollView {
                VStack(spacing: 0) {
                    NowPlayingView(// what's left for the cover once the names, buttons and lyrics fit
                                   coverSize: max(140, min(geo.size.width - 48, geo.size.height - 430)))
                        .frame(height: geo.size.height)
                    PlayerExtras()
                        .padding(.horizontal, 20)
                        .padding(.top, 66)
                        .padding(.bottom, 28)
                }
            }
            .scrollPosition($position)
            .scrollIndicators(.hidden)
            .onScrollGeometryChange(for: Bool.self) { $0.contentOffset.y > geo.size.height * 0.5 } action: { _, now in
                withAnimation(.snappy) { scrolled = now }
            }
            .overlay(alignment: .top) {
                if scrolled {
                    PlayerMiniBar { withAnimation(.smooth) { position.scrollTo(edge: .top) } }
                        .padding(.horizontal, 12)
                        .padding(.top, 10)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
        }
        .background { NowPlayingBackground(name: player.current?.artwork) }
        .clipShape(RoundedRectangle(cornerRadius: 40, style: .continuous))
        .overlay { RoundedRectangle(cornerRadius: 40, style: .continuous).strokeBorder(.white.opacity(0.1)) }
        .overlay(alignment: .top) {
            // the grabber: drag it down to put the card away
            Color.clear.frame(height: 28).contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 8)
                    .onEnded { if $0.translation.height > 60 { close() } })
        }
        .shadow(color: .black.opacity(0.5), radius: 30, y: 16)
        .environment(\.colorScheme, .dark)
        .offset(x: pull)
        .simultaneousGesture(DragGesture(minimumDistance: 24)
            .onChanged { g in
                // a sideways swipe to the right (not a scroll) takes the card back to the rail
                if g.translation.width > 0, abs(g.translation.width) > abs(g.translation.height) * 1.5 {
                    pull = g.translation.width
                }
            }
            .onEnded { g in
                if pull > 110 || g.predictedEndTranslation.width > 260 && pull > 0 { close() }
                withAnimation(.spring(duration: 0.35)) { pull = 0 }
            })
    }
}

/// How the card comes and goes: out of the right edge, small, turned a little, swinging into place.
struct FlyOut: ViewModifier {
    let shown: Bool

    func body(content: Content) -> some View {
        content
            .scaleEffect(shown ? 1 : 0.25, anchor: UnitPoint(x: 1, y: 0.45))
            .rotation3DEffect(.degrees(shown ? 0 : -28), axis: (x: 0, y: 1, z: 0),
                              anchor: .trailing, perspective: 0.6)
            .offset(x: shown ? 0 : 30)
            .opacity(shown ? 1 : 0)
    }
}

extension AnyTransition {
    static var flyOut: AnyTransition { .modifier(active: FlyOut(shown: false), identity: FlyOut(shown: true)) }
}

/// The song in a slim bar at the top of the card once it's scrolled down; tap it to go back up.
struct PlayerMiniBar: View {
    @Environment(Player.self) private var player
    let backUp: () -> Void

    var body: some View {
        if let track = player.current {
            HStack(spacing: 10) {
                ArtworkView(name: track.artwork, size: 44, corner: 9)
                VStack(alignment: .leading, spacing: 1) {
                    Text(track.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                Spacer()
                Button { player.togglePlay() } label: {
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill").font(.title2)
                        .contentTransition(.symbolEffect(.replace)).frame(width: 40, height: 40)
                }
                Button { player.next() } label: { Image(systemName: "forward.fill").font(.title3).frame(width: 40, height: 40) }
            }
            .buttonStyle(.plain)
            .padding(8)
            .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            .contentShape(Rectangle())
            .onTapGesture(perform: backUp)
        }
    }
}

struct MusicVideo: Decodable, Equatable {
    let videoId: String
    let title: String
    let channel: String
    let duration: Double?
    let thumbnail: String
}

/// Below Now Playing: the song's music video (YouTube, played from the server) and songs like it.
struct PlayerExtras: View {
    @Environment(Player.self) private var player
    @State private var video: MusicVideo?
    @State private var videoChecked = false
    @State private var similar: [Candidate] = []
    @State private var similarChecked = false
    @State private var adder = Adder()
    @State private var watch: VideoWatch?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Music video").font(.title3.bold())
            videoSection
            Text("Similar songs").font(.title3.bold()).padding(.top, 16)
            similarSection
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .task(id: player.current?.id) { await load() }
        .onChange(of: player.current?.id) { stopVideo() }
        .onDisappear { stopVideo() }
        .alert("Couldn't add", isPresented: Binding(get: { adder.error != nil }, set: { if !$0 { adder.error = nil } })) {
            Button("OK", role: .cancel) {}
        } message: { Text(adder.error ?? "") }
    }

    // MARK: - Music video

    @ViewBuilder private var videoSection: some View {
        if let video {
            ZStack {
                if let watch {
                    VideoPlayer(player: watch.player)
                        .overlay {
                            if !watch.started {
                                VStack(spacing: 8) {
                                    ProgressView()
                                    Text("Getting the video…").font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                } else {
                    Button { startVideo(video) } label: {
                        AsyncImage(url: URL(string: video.thumbnail)) { image in
                            image.resizable().scaledToFill()
                        } placeholder: { Rectangle().fill(.white.opacity(0.08)) }
                        .overlay {
                            Image(systemName: "play.fill").font(.title)
                                .frame(width: 62, height: 62)
                                .background(.ultraThinMaterial, in: Circle())
                        }
                        .overlay(alignment: .bottomTrailing) {
                            if let d = video.duration {
                                Text(time(d)).font(.caption.weight(.semibold).monospacedDigit())
                                    .padding(.horizontal, 6).padding(.vertical, 2)
                                    .background(.black.opacity(0.6), in: RoundedRectangle(cornerRadius: 5))
                                    .padding(8)
                            }
                        }
                    }
                    .buttonStyle(.plain)
                }
            }
            .aspectRatio(16 / 9, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            .shadow(color: .black.opacity(0.35), radius: 12, y: 6)
            HStack(spacing: 6) {
                Image(systemName: "play.rectangle")
                Text(video.title).lineLimit(1)
                if watch != nil {
                    Spacer()
                    Button("Back to the song") { stopVideo() }.font(.caption.weight(.semibold))
                }
            }
            .font(.caption).foregroundStyle(.secondary)
        } else if videoChecked {
            Label("No music video found on YouTube", systemImage: "play.slash")
                .font(.callout).foregroundStyle(.secondary)
        } else {
            RoundedRectangle(cornerRadius: 16).fill(.white.opacity(0.06))
                .aspectRatio(16 / 9, contentMode: .fit)
                .overlay { ProgressView() }
        }
    }

    /// The video takes over from the song: the song pauses, the video starts where the song was when
    /// they're about as long (else from its start); stopping it carries on with the song from there.
    private func startVideo(_ video: MusicVideo) {
        guard let api = try? API(), let req = try? api.request("v1/video/\(video.videoId)"), let url = req.url else { return }
        let asset = AVURLAsset(url: url, options: ["AVURLAssetHTTPHeaderFieldsKey": req.allHTTPHeaderFields ?? [:]])
        let avp = AVPlayer(playerItem: AVPlayerItem(asset: asset))
        let together = abs((video.duration ?? 0) - player.duration) < 10
        let at = player.elapsed
        let w = VideoWatch(player: avp, songId: player.current?.id, together: together, wasPlaying: player.isPlaying)
        player.pause()
        if together && at > 2 { avp.seek(to: CMTime(seconds: at, preferredTimescale: 600)) }
        avp.play()
        withAnimation(.smooth) { watch = w }
        w.follow()
    }

    private func stopVideo() {
        guard let w = watch else { return }
        let at = w.player.currentTime().seconds
        w.player.pause()
        w.stop()
        withAnimation(.smooth) { watch = nil }
        if w.together && at.isFinite && at > 1 && player.current?.id == w.songId { player.seek(to: at) }
        if w.wasPlaying { player.resume() }
    }

    // MARK: - Similar songs

    @ViewBuilder private var similarSection: some View {
        if similar.isEmpty {
            if similarChecked {
                Text("Nothing found for this song.").font(.callout).foregroundStyle(.secondary)
            } else {
                ForEach(0..<4, id: \.self) { _ in
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 8).fill(.white.opacity(0.08)).frame(width: 48, height: 48)
                        VStack(alignment: .leading, spacing: 6) {
                            RoundedRectangle(cornerRadius: 3).fill(.white.opacity(0.08)).frame(width: 140, height: 12)
                            RoundedRectangle(cornerRadius: 3).fill(.white.opacity(0.06)).frame(width: 90, height: 10)
                        }
                    }
                }
            }
        } else {
            VStack(spacing: 0) {
                ForEach(similar) { c in
                    HStack(spacing: 12) {
                        Button { play(c) } label: {
                            HStack(spacing: 12) {
                                ArtworkView(name: c.artworkUrl, size: 48, corner: 8)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(c.title).font(.body.weight(.semibold)).lineLimit(1)
                                    HStack(spacing: 6) {
                                        SourceBadge(source: c.source)
                                        Text(c.artist).font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
                                    }
                                }
                                Spacer(minLength: 0)
                            }
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        AddButton(candidate: c, adder: adder)
                    }
                    .padding(.vertical, 8)
                    Divider().opacity(0.4)
                }
            }
        }
    }

    /// A similar song: plays next, now (the queue carries on after it).
    private func play(_ c: Candidate) {
        guard let track = Track(listening: c) else { return }
        stopVideo()
        player.playNext(track)
        player.next()
    }

    // MARK: - Loading

    private func load() async {
        guard let track = player.current, let api = try? API() else { return }
        video = nil; videoChecked = false; similar = []; similarChecked = false
        var query: [URLQueryItem]
        if track.isStream {
            query = [URLQueryItem(name: "title", value: track.title), URLQueryItem(name: "artist", value: track.artist)]
            if let s = track.source { query.append(URLQueryItem(name: "source", value: s)) }
            if let id = track.sourceId { query.append(URLQueryItem(name: "source_id", value: id)) }
            if let d = track.duration { query.append(URLQueryItem(name: "duration", value: String(Int(d)))) }
        } else {
            query = [URLQueryItem(name: "track_id", value: track.id)]
        }
        async let mv: MusicVideo? = try? api.get("v1/music_video", query: query)
        async let like: [Candidate]? = try? api.get("v1/similar", query: query)
        let (v, s) = await (mv, like)
        guard player.current?.id == track.id else { return }
        withAnimation(.smooth) {
            video = v; videoChecked = true
            similar = s ?? []; similarChecked = true
        }
    }

    private func time(_ seconds: Double) -> String {
        let s = Int(seconds.rounded())
        return String(format: "%d:%02d", s / 60, s % 60)
    }
}

/// A music video being watched, and whether it has started showing yet.
@MainActor
@Observable
final class VideoWatch {
    let player: AVPlayer
    let songId: String?         // the song it belongs to: after a skip, the next one starts from its start
    let together: Bool          // as long as the song: started where the song was, and back
    let wasPlaying: Bool
    private(set) var started = false
    @ObservationIgnored private var watch: NSKeyValueObservation?

    init(player: AVPlayer, songId: String?, together: Bool, wasPlaying: Bool) {
        self.player = player
        self.songId = songId
        self.together = together
        self.wasPlaying = wasPlaying
    }

    func follow() {
        watch = player.observe(\.timeControlStatus, options: [.new]) { [weak self] p, _ in
            let playing = p.timeControlStatus == .playing
            DispatchQueue.main.async { MainActor.assumeIsolated { if playing { self?.started = true } } }
        }
    }

    func stop() { watch = nil }
}
