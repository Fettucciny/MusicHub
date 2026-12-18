import AVFoundation
import MediaPlayer
import Observation
import UIKit

/// Plays the downloaded files with AVQueuePlayer. The next song is always queued behind the
/// current one, so songs follow each other without a gap. Lock screen, Control Center and
/// headphone controls go through MPRemoteCommandCenter.
@MainActor
@Observable
final class Player {
    enum Repeat: String, CaseIterable { case off, all, one }

    private(set) var queue: [Track] = []        // in play order (already shuffled when shuffle is on)
    private(set) var index = 0
    private(set) var isPlaying = false
    private(set) var elapsed: Double = 0
    private(set) var duration: Double = 0
    private(set) var shuffle = false
    var repeatMode: Repeat = .off { didSet { refillNext() } }
    var errorMessage: String?

    var current: Track? { queue.indices.contains(index) ? queue[index] : nil }

    @ObservationIgnored private let player = AVQueuePlayer()
    @ObservationIgnored private var original: [Track] = []
    @ObservationIgnored private var timeObserver: Any?
    @ObservationIgnored private var itemTrack: [ObjectIdentifier: String] = [:]
    @ObservationIgnored private var artworkCache: (String, MPMediaItemArtwork)?
    @ObservationIgnored private var artworkLoading: String?
    let downloads: Downloads

    init(downloads: Downloads) {
        self.downloads = downloads
        player.actionAtItemEnd = .advance
        timeObserver = player.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.5, preferredTimescale: 600),
                                                      queue: .main) { [weak self] time in
            MainActor.assumeIsolated { self?.tick(time) }
        }
        NotificationCenter.default.addObserver(forName: AVPlayerItem.didPlayToEndTimeNotification, object: nil,
                                               queue: .main) { [weak self] note in
            let item = note.object as? AVPlayerItem
            MainActor.assumeIsolated { self?.itemEnded(item) }
        }
        NotificationCenter.default.addObserver(forName: AVPlayerItem.failedToPlayToEndTimeNotification, object: nil,
                                               queue: .main) { [weak self] note in
            let item = note.object as? AVPlayerItem
            MainActor.assumeIsolated { self?.itemFailed(item) }
        }
        NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification, object: nil,
                                               queue: .main) { [weak self] note in
            let info = note.userInfo
            MainActor.assumeIsolated { self?.interrupted(info) }
        }
        setUpRemoteCommands()
    }

    // MARK: - Playing

    /// Plays `tracks` from `start`. Songs not on the phone yet are skipped.
    func play(_ tracks: [Track], startAt start: Track? = nil, shuffled: Bool = false) {
        let playable = tracks.filter { $0.isStream || downloads.isDownloaded($0) }
        guard !playable.isEmpty else {
            errorMessage = "These songs aren't on your phone yet. They download automatically when the server has them."
            return
        }
        original = playable
        shuffle = shuffled
        if shuffled {
            var rest = playable.filter { $0 != start }.shuffled()
            if let start, playable.contains(start) { rest.insert(start, at: 0) }
            queue = rest
            index = 0
        } else {
            queue = playable
            index = start.flatMap { playable.firstIndex(of: $0) } ?? 0
        }
        startCurrent()
    }

    func toggleShuffle() {
        shuffle.toggle()
        reshuffle()
    }

    func togglePlay() {
        if isPlaying { pause() } else { resume() }
    }

    func resume() {
        guard current != nil else { return }
        activateSession()
        if player.currentItem == nil { startCurrent(); return }
        player.play()
        isPlaying = true
        updateNowPlaying()
    }

    func pause() {
        player.pause()
        isPlaying = false
        updateNowPlaying()
    }

    func next() {
        guard !queue.isEmpty else { return }
        if index + 1 < queue.count { index += 1 }
        else if repeatMode != .off { index = 0 }
        else { stopAtEnd(); return }
        startCurrent()
    }

    func previous() {
        if elapsed > 3 || index == 0 { seek(to: 0); return }
        index -= 1
        startCurrent()
    }

    func seek(to seconds: Double) {
        player.seek(to: CMTime(seconds: seconds, preferredTimescale: 600), toleranceBefore: .zero, toleranceAfter: .zero)
        elapsed = seconds
        updateNowPlaying()
    }

    func jump(to i: Int) {
        guard queue.indices.contains(i) else { return }
        index = i
        startCurrent()
    }

    func playNext(_ track: Track) {
        guard track.isStream || downloads.isDownloaded(track) else { return }
        if queue.isEmpty { play([track]); return }
        queue.insert(track, at: index + 1)
        original.append(track)
        refillNext()
    }

    func addToQueue(_ track: Track) {
        guard track.isStream || downloads.isDownloaded(track) else { return }
        if queue.isEmpty { play([track]); return }
        queue.append(track)
        original.append(track)
        refillNext()
    }

    /// The library changed (a song was edited, replaced, deleted, or is being downloaded again on
    /// the server). Songs whose file is on the phone stay in the queue whatever the server is doing
    /// with them, and the song playing keeps its place.
    func libraryChanged(_ library: Library) {
        let playingId = current?.id
        let nextId = queue.indices.contains(index + 1) ? queue[index + 1].id : nil
        let keep: (Track) -> Track? = { old in
            if old.isStream { return old }                                    // not in the library
            guard let fresh = library.tracks[old.id] else { return nil }      // deleted
            return fresh.id == playingId || self.downloads.isDownloaded(fresh) ? fresh : nil
        }
        queue = queue.compactMap(keep)
        original = original.compactMap(keep)
        if let playingId, let i = queue.firstIndex(where: { $0.id == playingId }) { index = i }
        else if index >= queue.count { index = max(0, queue.count - 1) }
        let newNext = queue.indices.contains(index + 1) ? queue[index + 1].id : nil
        if newNext != nextId { refillNext() }
        updateNowPlaying()
    }

    // MARK: - The AVQueuePlayer behind it

    private func item(for track: Track) -> AVPlayerItem? {
        let item: AVPlayerItem
        if let path = track.streamPath {
            // from the server (made on the first request: a few seconds); the next song is asked
            // for while this one plays, so it's ready in time
            guard let api = try? API(), let req = try? api.request(path), let url = req.url else { return nil }
            let asset = AVURLAsset(url: url, options: ["AVURLAssetHTTPHeaderFieldsKey": req.allHTTPHeaderFields ?? [:]])
            item = AVPlayerItem(asset: asset)
            item.preferredForwardBufferDuration = 30
        } else {
            guard let url = downloads.localURL(for: track) else { return nil }
            item = AVPlayerItem(url: url)
        }
        itemTrack[ObjectIdentifier(item)] = track.id
        return item
    }

    private func startCurrent(skipped: Int = 0) {
        player.removeAllItems()
        itemTrack = [:]
        guard let track = current, let item = item(for: track) else {
            // not on the phone (any more): the next one, but don't go round a queue of missing files
            guard skipped < queue.count, !queue.isEmpty else { stopAtEnd(); return }
            if index + 1 < queue.count { index += 1 } else if repeatMode != .off { index = 0 } else { stopAtEnd(); return }
            startCurrent(skipped: skipped + 1)
            return
        }
        activateSession()
        player.insert(item, after: nil)
        refillNext()
        elapsed = 0
        duration = track.duration ?? 0
        player.play()
        isPlaying = true
        updateNowPlaying()
    }

    /// Keeps exactly one item queued after the current one (gapless).
    private func refillNext() {
        let items = player.items()
        for extra in items.dropFirst() { player.remove(extra) }
        let nextIndex: Int?
        switch repeatMode {
        case .one: nextIndex = index
        case .all: nextIndex = queue.isEmpty ? nil : (index + 1) % queue.count
        case .off: nextIndex = index + 1 < queue.count ? index + 1 : nil
        }
        if let nextIndex, let item = item(for: queue[nextIndex]) {
            player.insert(item, after: player.items().first)
        }
    }

    private func itemEnded(_ item: AVPlayerItem?) {
        guard let item, itemTrack[ObjectIdentifier(item)] != nil else { return }
        itemTrack[ObjectIdentifier(item)] = nil
        // AVQueuePlayer has already moved on to the queued item
        switch repeatMode {
        case .one: break
        case .all: index = queue.isEmpty ? 0 : (index + 1) % queue.count
        case .off:
            if index + 1 < queue.count { index += 1 } else { stopAtEnd(); return }
        }
        elapsed = 0
        duration = current?.duration ?? 0
        // AVQueuePlayer moved on to whatever was queued; if that isn't this song (nothing was queued,
        // or the queue changed meanwhile), start this song ourselves
        let playing = player.currentItem.flatMap { itemTrack[ObjectIdentifier($0)] }
        if playing == nil || playing != current?.id {
            startCurrent()
            return
        }
        refillNext()
        updateNowPlaying()
    }

    /// A file that can't be played (replaced or removed meanwhile): go on with the next song.
    private func itemFailed(_ item: AVPlayerItem?) {
        guard let item, itemTrack[ObjectIdentifier(item)] != nil else { return }
        let failedCurrent = player.currentItem === item
        itemTrack[ObjectIdentifier(item)] = nil
        if failedCurrent { next() } else { refillNext() }
    }

    private func stopAtEnd() {
        player.pause()
        player.removeAllItems()
        isPlaying = false
        elapsed = 0
        updateNowPlaying()
    }

    private func reshuffle() {
        guard !original.isEmpty else { return }
        let now = current
        if shuffle {
            var rest = original.filter { $0 != now }.shuffled()
            if let now { rest.insert(now, at: 0) }
            queue = rest
            index = 0
        } else {
            queue = original
            index = now.flatMap { original.firstIndex(of: $0) } ?? 0
        }
        refillNext()
    }

    private func tick(_ time: CMTime) {
        let seconds = time.seconds
        if seconds.isFinite { elapsed = seconds }
        if let d = player.currentItem?.duration.seconds, d.isFinite, d > 0 { duration = d }
    }

    private func activateSession() {
        let session = AVAudioSession.sharedInstance()
        try? session.setCategory(.playback, mode: .default, policy: .longFormAudio)
        try? session.setActive(true)
    }

    private func interrupted(_ info: [AnyHashable: Any]?) {
        guard let raw = info?[AVAudioSessionInterruptionTypeKey] as? UInt,
              let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
        if type == .began {
            isPlaying = false
        } else if let opts = info?[AVAudioSessionInterruptionOptionKey] as? UInt,
                  AVAudioSession.InterruptionOptions(rawValue: opts).contains(.shouldResume) {
            resume()
        }
        updateNowPlaying()
    }

    // MARK: - Lock screen and Control Center

    private func setUpRemoteCommands() {
        let c = MPRemoteCommandCenter.shared()
        c.playCommand.addTarget { [weak self] _ in MainActor.assumeIsolated { self?.resume() }; return .success }
        c.pauseCommand.addTarget { [weak self] _ in MainActor.assumeIsolated { self?.pause() }; return .success }
        c.togglePlayPauseCommand.addTarget { [weak self] _ in MainActor.assumeIsolated { self?.togglePlay() }; return .success }
        c.nextTrackCommand.addTarget { [weak self] _ in MainActor.assumeIsolated { self?.next() }; return .success }
        c.previousTrackCommand.addTarget { [weak self] _ in MainActor.assumeIsolated { self?.previous() }; return .success }
        // shuffle and repeat on the lock screen's and CarPlay's Now Playing
        c.changeShuffleModeCommand.addTarget { [weak self] event in
            guard let e = event as? MPChangeShuffleModeCommandEvent else { return .commandFailed }
            let on = e.shuffleType != .off
            MainActor.assumeIsolated {
                guard let self, self.shuffle != on else { return }
                self.toggleShuffle()
                self.updateNowPlaying()
            }
            return .success
        }
        c.changeRepeatModeCommand.addTarget { [weak self] event in
            guard let e = event as? MPChangeRepeatModeCommandEvent else { return .commandFailed }
            let mode: Repeat = switch e.repeatType { case .one: .one; case .all: .all; default: .off }
            MainActor.assumeIsolated { self?.repeatMode = mode; self?.updateNowPlaying() }
            return .success
        }
        for unused in [c.skipForwardCommand, c.skipBackwardCommand, c.seekForwardCommand, c.seekBackwardCommand] {
            unused.isEnabled = false        // show ⏮ ⏭ (songs), not ±15 s
        }
        c.changePlaybackPositionCommand.addTarget { [weak self] event in
            guard let e = event as? MPChangePlaybackPositionCommandEvent else { return .commandFailed }
            let t = e.positionTime
            MainActor.assumeIsolated { self?.seek(to: t) }
            return .success
        }
    }

    private func updateNowPlaying() {
        guard let track = current else {
            MPNowPlayingInfoCenter.default().nowPlayingInfo = nil
            return
        }
        var info: [String: Any] = [
            MPMediaItemPropertyTitle: track.title,
            MPMediaItemPropertyArtist: track.displayArtist,
            MPMediaItemPropertyAlbumTitle: track.album,
            MPMediaItemPropertyPlaybackDuration: duration > 0 ? duration : (track.duration ?? 0),
            MPNowPlayingInfoPropertyElapsedPlaybackTime: elapsed,
            MPNowPlayingInfoPropertyPlaybackRate: isPlaying ? 1.0 : 0.0,
            MPNowPlayingInfoPropertyDefaultPlaybackRate: 1.0,
            MPNowPlayingInfoPropertyMediaType: MPNowPlayingInfoMediaType.audio.rawValue,
            MPNowPlayingInfoPropertyPlaybackQueueIndex: index,
            MPNowPlayingInfoPropertyPlaybackQueueCount: queue.count,
            MPNowPlayingInfoPropertyExternalContentIdentifier: track.id,
        ]
        if let year = track.year { info[MPMediaItemPropertyReleaseDate] = DateComponents(calendar: .current, year: year).date }
        if let name = track.artwork {
            if artworkCache?.0 == name {
                info[MPMediaItemPropertyArtwork] = artworkCache?.1
            } else if let image = ArtworkStore.shared.fullImage(name) ?? ArtworkStore.shared.cachedImage(name) {
                // the lock screen, CarPlay and AirPlay each ask for their own size: hand each a sharp copy
                let art = MPMediaItemArtwork(boundsSize: image.size) { size in
                    guard size.width > 0, size.width < image.size.width else { return image }
                    return UIGraphicsImageRenderer(size: size).image { _ in image.draw(in: CGRect(origin: .zero, size: size)) }
                }
                artworkCache = (name, art)
                info[MPMediaItemPropertyArtwork] = art
            } else if artworkLoading != name {
                // not on the phone yet: fetch it, then show it
                artworkLoading = name
                Task { [weak self] in
                    _ = await ArtworkStore.shared.image(name)
                    self?.artworkLoading = nil
                    if self?.current?.artwork == name { self?.updateNowPlaying() }
                }
            }
        }
        MPNowPlayingInfoCenter.default().nowPlayingInfo = info
        let c = MPRemoteCommandCenter.shared()
        c.changeShuffleModeCommand.currentShuffleType = shuffle ? .items : .off
        c.changeRepeatModeCommand.currentRepeatType = switch repeatMode { case .one: .one; case .all: .all; case .off: .off }
    }
}
