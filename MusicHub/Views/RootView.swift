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
        // search is at the top of For You; Activity is in Settings
        TabView {
            Tab("For You", systemImage: "sparkles") { ForYouView().playerRail { showPlayer = true } }
            Tab("Library", systemImage: "music.note.house") { LibraryView().playerRail { showPlayer = true } }
            Tab("Settings", systemImage: "gear") { SettingsView().playerRail { showPlayer = true } }
                .badge(library.needsAttention.count)
        }
        // wide screens show the tabs as a sidebar, with the player at its foot (no rail there)
        .tabViewStyle(.sidebarAdaptable)
        .defaultAdaptableTabBarPlacement(.sidebar)
        .tabViewSidebarBottomBar {
            if player.current != nil { SidebarPlayer { showPlayer = true } }
        }
        .sheet(isPresented: $showPlayer) { NowPlayingView() }
    }
}

extension View {
    /// The player's controls in a column at the right edge of each tab, while something plays.
    func playerRail(open: @escaping () -> Void) -> some View {
        modifier(PlayerRailSpace(open: open))
    }
}

/// Makes room for the rail at the right edge (the tab's lists end before it). Not on a wide
/// screen: there the player is in the sidebar.
struct PlayerRailSpace: ViewModifier {
    @Environment(Player.self) private var player
    @Environment(\.horizontalSizeClass) private var width
    let open: () -> Void

    func body(content: Content) -> some View {
        content
            .safeAreaInset(edge: .trailing, spacing: 0) {
                if player.current != nil && width != .regular {
                    PlayerRail(open: open)
                        .transition(.move(edge: .trailing).combined(with: .opacity))
                }
            }
            .animation(.spring(duration: 0.4), value: player.current != nil)
    }
}

/// Cover (opens Now Playing), previous, play/pause and next, stacked in a capsule.
struct PlayerRail: View {
    @Environment(Player.self) private var player
    let open: () -> Void

    var body: some View {
        if let track = player.current {
            VStack {
                Spacer(minLength: 0)
                VStack(spacing: 14) {
                    Button(action: open) {
                        ArtworkView(name: track.artwork, size: 38, corner: 7)
                            .id(track.id).transition(.scale(scale: 0.6).combined(with: .opacity))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Now playing: \(track.title)")
                    progress
                    Button { player.previous() } label: { Image(systemName: "backward.fill") }
                        .accessibilityLabel("Previous")
                    Button { player.togglePlay() } label: {
                        Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                            .font(.title2)
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
                    Button { player.next() } label: { Image(systemName: "forward.fill") }
                        .accessibilityLabel("Next")
                }
                .font(.title3)
                .buttonStyle(.plain)
                .foregroundStyle(.primary)
                .frame(width: 50)
                .padding(.vertical, 12)
                .background(.regularMaterial, in: Capsule())
                .animation(.snappy, value: track.id)
                Spacer(minLength: 0)
            }
            .padding(.trailing, 6)
            .padding(.leading, 4)
        }
    }

    /// How far into the song: a short bar under the cover.
    private var progress: some View {
        let done = player.duration > 0 ? min(1, player.elapsed / player.duration) : 0
        return ZStack(alignment: .leading) {
            Capsule().fill(.secondary.opacity(0.3))
            Capsule().fill(Color.accentColor).frame(width: 34 * done)
        }
        .frame(width: 34, height: 3)
        .padding(.top, -8)
    }
}

/// The player at the foot of the sidebar (wide screens): cover, names, progress and the buttons.
struct SidebarPlayer: View {
    @Environment(Player.self) private var player
    let open: () -> Void

    var body: some View {
        if let track = player.current {
            VStack(spacing: 10) {
                Button(action: open) {
                    ArtworkView(name: track.artwork, size: 150, corner: 12)
                        .id(track.id).transition(.scale(scale: 0.8).combined(with: .opacity))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Now playing: \(track.title)")
                VStack(spacing: 2) {
                    Text(track.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                    Text(track.displayArtist).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
                .id("names" + track.id).transition(.push(from: .bottom))
                ProgressView(value: player.duration > 0 ? min(1, player.elapsed / player.duration) : 0)
                    .tint(.accentColor)
                    .frame(width: 150)
                HStack(spacing: 30) {
                    Button { player.previous() } label: { Image(systemName: "backward.fill") }
                        .accessibilityLabel("Previous")
                    Button { player.togglePlay() } label: {
                        Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                            .font(.title)
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
                    Button { player.next() } label: { Image(systemName: "forward.fill") }
                        .accessibilityLabel("Next")
                }
                .font(.title3)
                .buttonStyle(.plain)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 12)
            .animation(.snappy, value: track.id)
        }
    }
}
