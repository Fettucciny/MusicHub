import SwiftUI

struct RootView: View {
    @Environment(Library.self) private var library
    @Environment(Player.self) private var player
    @State private var showPlayer = false
    @State private var configured = ServerConfig.saved != nil

    var body: some View {
        Group {
            if configured {
                tabs
            } else {
                NavigationStack {
                    ServerSettingsView { configured = true }
                        .navigationTitle("Welcome to MusicHub")
                }
            }
        }
        .task(id: library.inProgress.count) {
            // while the server is still fetching songs, look for news every few seconds
            while !Task.isCancelled && !library.inProgress.isEmpty {
                try? await Task.sleep(for: .seconds(3))
                await library.sync()
            }
        }
        .alert("Can't play", isPresented: Binding(get: { player.errorMessage != nil },
                                                  set: { if !$0 { player.errorMessage = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(player.errorMessage ?? "")
        }
    }

    private var tabs: some View {
        TabView {
            Tab("For You", systemImage: "sparkles") { ForYouView() }
            Tab("Library", systemImage: "music.note.house") { LibraryView() }
            Tab("Activity", systemImage: "arrow.down.circle") { ActivityView() }
                .badge(library.needsAttention.count)
            Tab("Settings", systemImage: "gear") { SettingsView() }
            Tab("Search", systemImage: "magnifyingglass", role: .search) { SearchView() }
        }
        .modifier(MiniPlayerPlacement(visible: player.current != nil) { showPlayer = true })
        .animation(.spring(duration: 0.4), value: player.current != nil)
        .sheet(isPresented: $showPlayer) { NowPlayingView() }
    }
}

/// iOS 26+: the system's spot above the tab bar (tabViewBottomAccessory). Earlier: an inset.
struct MiniPlayerPlacement: ViewModifier {
    let visible: Bool
    let open: () -> Void

    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            if visible {
                content.tabViewBottomAccessory { MiniPlayer(open: open, compact: true) }
            } else {
                content
            }
        } else {
            content.safeAreaInset(edge: .bottom, spacing: 0) {
                if visible { MiniPlayer(open: open).padding(.bottom, 52) }
            }
        }
    }
}

struct MiniPlayer: View {
    @Environment(Player.self) private var player
    let open: () -> Void
    var compact = false     // inside the system's accessory, which draws its own background

    var body: some View {
        if let track = player.current, compact {
            HStack(spacing: 10) {
                ArtworkView(name: track.artwork, size: 30, corner: 5)
                    .id(track.id).transition(.scale(scale: 0.6).combined(with: .opacity))
                VStack(alignment: .leading, spacing: 0) {
                    Text(track.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text(track.displayArtist).font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                }
                .id("names" + track.id).transition(.push(from: .bottom))
                Spacer()
                Button { player.togglePlay() } label: {
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill").contentTransition(.symbolEffect(.replace))
                }
                    .buttonStyle(.plain).frame(width: 32, height: 32)
                Button { player.next() } label: { Image(systemName: "forward.fill") }
                    .buttonStyle(.plain).frame(width: 32, height: 32)
            }
            .padding(.horizontal, 12)
            .contentShape(Rectangle())
            .animation(.snappy, value: track.id)
            .onTapGesture(perform: open)
        } else if let track = player.current {
            HStack(spacing: 12) {
                ArtworkView(name: track.artwork, size: 42)
                    .id(track.id).transition(.scale(scale: 0.6).combined(with: .opacity))
                VStack(alignment: .leading, spacing: 2) {
                    Text(track.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                .id("names" + track.id).transition(.push(from: .bottom))
                Spacer()
                Button { player.togglePlay() } label: {
                    Image(systemName: player.isPlaying ? "pause.fill" : "play.fill").font(.title3)
                        .contentTransition(.symbolEffect(.replace))
                }
                .buttonStyle(.plain)
                .frame(width: 36, height: 36)
                Button { player.next() } label: { Image(systemName: "forward.fill").font(.title3) }
                    .buttonStyle(.plain)
                    .frame(width: 36, height: 36)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(alignment: .bottom) {
                GeometryReader { geo in
                    Capsule().fill(Color.accentColor)
                        .frame(width: geo.size.width * (player.duration > 0 ? player.elapsed / player.duration : 0), height: 2)
                }
                .frame(height: 2)
                .padding(.horizontal, 14)
            }
            .padding(.horizontal, 8)
            .contentShape(Rectangle())
            .animation(.snappy, value: track.id)
            .onTapGesture(perform: open)
        }
    }
}
