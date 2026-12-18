import AVFoundation
import Observation

/// Plays 30-second clips from the server (Check Song: the song as it was shared, the downloaded
/// file, other versions) so they can be compared by ear. The server cuts each clip; the app fetches
/// it with its token and plays it from memory. Starting a clip pauses the music.
@MainActor
@Observable
final class ClipPlayer: NSObject, AVAudioPlayerDelegate {
    private(set) var loading: String?
    private(set) var playing: String?
    var error: String?

    @ObservationIgnored private var audio: AVAudioPlayer?
    @ObservationIgnored private var task: Task<Void, Never>?

    /// Play the clip at `path` (a server path), or stop it if it's the one playing.
    func toggle(_ key: String, path: String, start: Double?, pausing player: Player) {
        if playing == key || loading == key { stop(); return }
        stop()
        loading = key
        error = nil
        player.pause()
        task = Task {
            do {
                let api = try API()
                var req = try api.request(path, query: start.map { [URLQueryItem(name: "start", value: String(Int($0)))] } ?? [])
                req.timeoutInterval = 90            // a YouTube clip is looked up and cut first
                let data = try await api.send(req)
                guard !Task.isCancelled, loading == key else { return }
                let session = AVAudioSession.sharedInstance()
                try? session.setCategory(.playback, mode: .default)
                try? session.setActive(true)
                let clip = try AVAudioPlayer(data: data, fileTypeHint: AVFileType.m4a.rawValue)
                clip.delegate = self
                clip.play()
                audio = clip
                playing = key
                loading = nil
            } catch {
                guard !Task.isCancelled, loading == key else { return }
                self.error = error.localizedDescription
                loading = nil
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
        audio?.stop()
        audio = nil
        playing = nil
        loading = nil
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        Task { @MainActor in
            if self.audio === player { self.audio = nil; self.playing = nil }
        }
    }

    /// Where clips start: about 45 s in (past the intro), earlier for short songs; the same point
    /// for every version, so they can be compared.
    static func start(for duration: Double?) -> Double {
        guard let duration, duration > 0 else { return 45 }
        return max(0, min(45, duration - 31))
    }
}
