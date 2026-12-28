import SwiftUI
import UIKit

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
        .alert("Not saved", isPresented: Binding(get: { library.editError != nil },
                                                 set: { if !$0 { library.editError = nil } })) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(library.editError ?? "")
        }
    }

    private var tabs: some View {
        // search is at the top of For You; Activity is in Settings
        TabView {
            Tab("For You", systemImage: "sparkles") { ForYouView().playerRail { openCard() } }
            Tab("Library", systemImage: "music.note.house") { LibraryView().playerRail { openCard() } }
            Tab("Settings", systemImage: "gear") { SettingsView().playerRail { openCard() } }
                .badge(library.needsAttention.count)
        }
        .environment(\.openPlayer, OpenPlayer { openCard() })
        .overlay {
            // the player card, flown out of the rail over everything (the tab bar too)
            ZStack {
                if showPlayer {
                    // a tap anywhere outside the card puts it away
                    Color.black.opacity(0.4)
                        .ignoresSafeArea()
                        .contentShape(Rectangle())
                        .onTapGesture { closeCard() }
                        .transition(.opacity)
                }
                // the card stays inside the safe area: clear of the status bar and the Dynamic
                // Island, wherever the system puts them (the side, on iPhone Duo's outer display)
                GeometryReader { geo in
                    // a wide screen (iPhone Duo's inner display): a card of phone size by the right
                    // edge, not the whole screen. A phone screen: a shorter card in the middle.
                    let wide = geo.size.width > 520
                    ZStack {
                        if showPlayer {
                            PlayerCard { closeCard() }
                                // taps on the card stay on the card (its buttons still work)
                                .contentShape(RoundedRectangle(cornerRadius: 40, style: .continuous))
                                .onTapGesture {}
                                .frame(maxWidth: wide ? 430 : 360,
                                       maxHeight: wide ? min(geo.size.height - 24, 880)
                                                       : min(geo.size.height - 24, 700))
                                .padding(.horizontal, wide ? 24 : 14)
                                .padding(.vertical, 12)
                                .transition(.flyOut)
                        }
                    }
                    .frame(width: geo.size.width, height: geo.size.height, alignment: wide ? .trailing : .center)
                    .contentShape(Rectangle())
                    .onTapGesture { closeCard() }
                }
                .allowsHitTesting(showPlayer)
            }
        }
    }

    /// The rail or the side bar's cover: opens the card, or puts it away when it's open.
    private func openCard() {
        if showPlayer { closeCard(); return }
        // from search: the keyboard would squeeze the card
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        withAnimation(.spring(duration: 0.5, bounce: 0.18)) { showPlayer = true }
    }

    private func closeCard() {
        withAnimation(.spring(duration: 0.4, bounce: 0.05)) { showPlayer = false }
    }
}

extension View {
    /// The player's controls in a column at the right edge of each tab, while something plays.
    func playerRail(open: @escaping () -> Void) -> some View {
        modifier(PlayerRailSpace(open: open))
    }
}

/// Opens Now Playing (the sheet is RootView's).
struct OpenPlayer {
    let action: () -> Void
    func callAsFunction() { action() }
}

extension EnvironmentValues {
    @Entry var openPlayer = OpenPlayer {}
}

/// Whether the system puts bars on the side here (iPhone Duo: the outer display, and the inner one
/// in landscape). Then the player's buttons go into that bar (PlayerBarItems) instead of the rail.
struct VerticalBarProbe: ViewModifier {
    let changed: (Bool) -> Void

    func body(content: Content) -> some View {
        if #available(iOS 27.1, *) {
            content.modifier(VerticalBarProbe271(changed: changed))
        } else {
            content
        }
    }
}

@available(iOS 27.1, *)
private struct VerticalBarProbe271: ViewModifier {
    @Environment(\.toolbarVerticalEdge) private var edge
    let changed: (Bool) -> Void

    func body(content: Content) -> some View {
        let vertical = edge.map { _ in true } ?? false
        content
            .onAppear { changed(vertical) }
            .onChange(of: vertical) { changed(vertical) }
    }
}

/// Makes room for the rail at the right edge (the tab's lists end before it). Not where the system
/// has a vertical bar (iPhone Duo): the player's buttons are in that bar then.
struct PlayerRailSpace: ViewModifier {
    @Environment(Player.self) private var player
    @State private var systemBar = false
    let open: () -> Void

    func body(content: Content) -> some View {
        content
            .modifier(VerticalBarProbe { systemBar = $0 })
            .safeAreaInset(edge: .trailing, spacing: 0) {
                if player.current != nil && !systemBar {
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

extension View {
    /// The player's buttons as items of the system's vertical bar, where there is one (iPhone Duo).
    /// Put inside a NavigationStack, on its first screen.
    func playerBarItems() -> some View {
        modifier(PlayerBarItems())
    }
}

struct PlayerBarItems: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 27.1, *) {
            content.modifier(PlayerBarItems271())
        } else {
            content
        }
    }
}

@available(iOS 27.1, *)
private struct PlayerBarItems271: ViewModifier {
    @Environment(Player.self) private var player
    @Environment(\.openPlayer) private var open
    @Environment(\.toolbarVerticalEdge) private var edge

    func body(content: Content) -> some View {
        let vertical = edge.map { _ in true } ?? false
        content.toolbar {
            if vertical, let track = player.current {
                ToolbarItem(placement: .bottomBar) {
                    Button { open() } label: {
                        ArtworkView(name: track.artwork, size: 30, corner: 6).id(track.id)
                    }
                    .accessibilityLabel("Now playing: \(track.title)")
                }
                .axisBehavior(.verticalPreferred)
                ToolbarItem(placement: .bottomBar) {
                    Button { player.previous() } label: { Image(systemName: "backward.fill") }
                        .accessibilityLabel("Previous")
                }
                .axisBehavior(.verticalPreferred)
                ToolbarItem(placement: .bottomBar) {
                    Button { player.togglePlay() } label: {
                        Image(systemName: player.isPlaying ? "pause.fill" : "play.fill")
                            .contentTransition(.symbolEffect(.replace))
                    }
                    .accessibilityLabel(player.isPlaying ? "Pause" : "Play")
                }
                .axisBehavior(.verticalPreferred)
                ToolbarItem(placement: .bottomBar) {
                    Button { player.next() } label: { Image(systemName: "forward.fill") }
                        .accessibilityLabel("Next")
                }
                .axisBehavior(.verticalPreferred)
            }
        }
    }
}
