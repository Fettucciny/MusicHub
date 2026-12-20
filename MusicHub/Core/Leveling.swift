import AVFoundation

/// Plays every song at about the same loudness, as Apple Music's Sound Check does. Songs are
/// mastered anywhere from about -21 to -5 LUFS; the server measures each one (loudness.py) and
/// loud songs are turned down to the target. Quieter songs play as they are: an audio mix can lower
/// a song, not raise it.
enum Leveling {
    static let key = "evenOutVolume"
    static let target = -16.0          // LUFS, about where Apple Music's Sound Check plays songs
    static let guess = -9.0            // not measured yet: about where most pop is mastered
    static var on: Bool { UserDefaults.standard.object(forKey: key) as? Bool ?? true }

    static func volume(for loudness: Double?) -> Float {
        guard on else { return 1 }
        let gain = target - (loudness ?? guess)
        return Float(min(1, max(0.1, pow(10, gain / 20))))
    }

    /// The song's level, as an audio mix on its own item (so the next song in the queue keeps its own).
    @MainActor static func apply(_ volume: Float, to item: AVPlayerItem) async {
        guard let tracks = try? await item.asset.loadTracks(withMediaType: .audio), !tracks.isEmpty else { return }
        let mix = AVMutableAudioMix()
        mix.inputParameters = tracks.map { t in
            let p = AVMutableAudioMixInputParameters(track: t)
            p.setVolume(volume, at: .zero)
            return p
        }
        item.audioMix = mix
    }

    /// A song played without adding it: the server measures it once it has made the file (a few
    /// seconds after the first request); until then it plays at the guess.
    @MainActor static func follow(stream source: String, _ sourceId: String, item: AVPlayerItem) async {
        guard on, let api = try? API() else { return }
        struct Measured: Decodable { let loudness: Double }
        for _ in 0..<15 {
            if let m: Measured = try? await api.get("v1/listen/\(source)/\(sourceId)/loudness") {
                await apply(volume(for: m.loudness), to: item)
                return
            }
            try? await Task.sleep(for: .seconds(2))
        }
    }
}
