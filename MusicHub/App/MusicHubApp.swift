import SwiftUI
import UIKit

@main
struct MusicHubApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @State private var library: Library
    @State private var downloads: Downloads
    @State private var player: Player
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage(Appearance.key) private var appearance = Appearance.dark

    init() {
        let library = Library()
        let downloads = Downloads.shared
        let player = Player(downloads: downloads)
        downloads.library = library
        library.onChange = { [weak downloads, weak player, weak library] in
            downloads?.kick()
            if let library { player?.libraryChanged(library) }
        }
        _library = State(initialValue: library)
        _downloads = State(initialValue: downloads)
        _player = State(initialValue: player)
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(library)
                .environment(downloads)
                .environment(player)
                .preferredColorScheme(appearance.scheme)
                .task {
                    await library.sync()
                    downloads.kick()
                }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { Task { await library.sync() } }
        }
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
    /// iOS relaunched the app in the background because downloads finished.
    func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                     completionHandler: @escaping () -> Void) {
        guard identifier == Downloads.sessionID else { completionHandler(); return }
        MainActor.assumeIsolated { Downloads.shared.backgroundCompletion = completionHandler }
    }
}
