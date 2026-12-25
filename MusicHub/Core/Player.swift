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
    @ObservationIgnored private var itemWatch: NSKeyValueObservation?
    @ObservationIgnored private var statusWatch: [ObjectIdentifier: NSKeyValueObservation] = [:]
    @ObservationIgnored private var shownItem: ObjectIdentifier?     // the item `index` was last matched to
    // the line being sung, on CarPlay's album line (Settings > Lyrics on CarPlay)
    @ObservationIgnored private var carLines: [LyricLine] = []
    @ObservationIgnored private var carLinesFor: String?
    @ObservationIgnored private var carLine: Int?
    // what's being listened to: a song counts as played after 15 s of hearing it, and as skipped
    // when the user moves on before that (Listening tells the server; For You uses it)
    @ObservationIgnored private let listening = Listening()
    @ObservationIgnored private var hearing: (track: Track, heard: Double, counted: Bool)?
    @ObservationIgnored private var lastTick: Date?
    static let carLyricsKey = "lyricsOnCarPlay"
    static var carLyricsOn: Bool { UserDefaults.standard.object(forKey: carLyricsKey) as? Bool ?? true }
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
        // headphones unplugged or out of reach: iOS stops the sound by itself, so show it as paused
        NotificationCenter.default.addObserver(forName: AVAudioSession.routeChangeNotification, object: nil,
                                               queue: .main) { [weak self] note in
            let reason = note.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt
            guard reason == AVAudioSession.RouteChangeReason.oldDeviceUnavailable.rawValue else { return }
            MainActor.assumeIsolated { self?.pause() }
        }
        // AVQueuePlayer moves on by itself (a song ended, or one it couldn't load was dropped):
        // keep `index`, the title and the cover on the song actually playing
        itemWatch = player.observe(\.currentItem, options: [.new]) { [weak self] _, _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.followPlayer() } }
        }
        setUpRemoteCommands()
        listening.flush()
    }

    // MARK: - Playing

    /// On the phone, or ready on the server (played from there until the phone has it), or a song
    /// from For You / Search.
    func canPlay(_ track: Track) -> Bool {
        track.isStream || downloads.isDownloaded(track) || (track.isPlayable && (track.phoneSize ?? 0) > 0)
    }

    /// Plays `tracks` from `start`. Songs neither on the phone nor ready on the server are skipped.
    func play(_ tracks: [Track], startAt start: Track? = nil, shuffled: Bool = false) {
        let playable = tracks.filter { canPlay($0) }
        guard !playable.isEmpty else {
            errorMessage = "These songs aren't on your phone yet. They download automatically when the server has them."
            return
        }
        leave(skipped: isPlaying)       // another song picked while this one plays: skipped
        original = playable
        shuffle = shuffled
        if shuffled {
            queue = QueueOrder.shuffled(playable, first: start)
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
        leave(skipped: true)
        guard let after = QueueOrder.next(after: index, count: queue.count, wrap: repeatMode != .off) else { stopAtEnd(); return }
        index = after
        // the song after this one is usually queued already (and, from the server, maybe loaded):
        // go on to that item rather than asking for the song again
        let items = player.items()
        if repeatMode != .one, items.count > 1, itemTrack[ObjectIdentifier(items[1])] == current?.id,
           items[1].status != .failed {
            shownItem = ObjectIdentifier(items[1])
            forget(items[0])
            player.advanceToNextItem()
            begin()
            return
        }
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
        leave(skipped: i != index)
        index = i
        startCurrent()
    }

    func playNext(_ track: Track) {
        guard canPlay(track) else { return }
        if queue.isEmpty { play([track]); return }
        queue.insert(track, at: index + 1)
        original.append(track)
        refillNext()
    }

    func addToQueue(_ track: Track) {
        guard canPlay(track) else { return }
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
            return fresh.id == playingId || self.canPlay(fresh) ? fresh : nil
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
        guard let item = makeItem(for: track) else { return nil }
        itemTrack[ObjectIdentifier(item)] = track.id
        // a song that can't be loaded (the server couldn't make it, the file went away) posts no
        // "ended" or "failed" notice: watch for it
        statusWatch[ObjectIdentifier(item)] = item.observe(\.status, options: [.new]) { [weak self] item, _ in
            guard item.status == .failed else { return }
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.itemFailed(item) } }
        }
        level(item, for: track)
        return item
    }

    /// Every song at about the same loudness (Settings > Even Out Volume; see Leveling).
    private func level(_ item: AVPlayerItem, for track: Track) {
        let volume = Leveling.volume(for: track.loudness)
        Task { await Leveling.apply(volume, to: item) }
        if track.isStream, track.loudness == nil, let source = track.source, let sid = track.sourceId {
            Task { await Leveling.follow(stream: source, sid, item: item) }
        }
    }

    /// Even Out Volume was switched: the songs already lined up follow at once.
    func levelingChanged() {
        for item in player.items() {
            guard let id = itemTrack[ObjectIdentifier(item)], let track = queue.first(where: { $0.id == id }) else { continue }
            level(item, for: track)
        }
    }

    private func makeItem(for track: Track) -> AVPlayerItem? {
        if let url = downloads.localURL(for: track) { return AVPlayerItem(url: url) }
        // from the server: a For You / Search song (made on the first request: a few seconds; the
        // next song is asked for while this one plays, so it's ready in time), or a library song
        // the phone hasn't downloaded yet
        let path = track.streamPath ?? (canPlay(track) ? "v1/tracks/\(track.id)/audio" : nil)
        guard let path, let api = try? API(), let req = try? api.request(path), let url = req.url else { return nil }
        let asset = AVURLAsset(url: url, options: ["AVURLAssetHTTPHeaderFieldsKey": req.allHTTPHeaderFields ?? [:]])
        let item = AVPlayerItem(asset: asset)
        item.preferredForwardBufferDuration = 30
        return item
    }

    private func startCurrent(skipped: Int = 0) {
        player.removeAllItems()
        itemTrack = [:]
        statusWatch = [:]
        shownItem = nil
        guard let track = current, let item = item(for: track) else {
            // not on the phone (any more): the next one, but don't go round a queue of missing files
            guard skipped < queue.count,
                  let after = QueueOrder.next(after: index, count: queue.count, wrap: repeatMode != .off)
            else { stopAtEnd(); return }
            index = after
            startCurrent(skipped: skipped + 1)
            return
        }
        activateSession()
        shownItem = ObjectIdentifier(item)
        player.insert(item, after: nil)
        begin()
    }

    /// The current song's item is now first in the player: queue the next one and play.
    private func begin() {
        refillNext()
        elapsed = 0
        duration = current?.duration ?? 0
        activateSession()
        player.play()
        isPlaying = true
        updateNowPlaying()
    }

    /// Keeps exactly one item queued after the current one (gapless).
    private func refillNext() {
        let items = player.items()
        for extra in items.dropFirst() { forget(extra); player.remove(extra) }
        let nextIndex = repeatMode == .one ? index
            : QueueOrder.next(after: index, count: queue.count, wrap: repeatMode == .all)
        if let nextIndex, queue.indices.contains(nextIndex), let item = item(for: queue[nextIndex]) {
            player.insert(item, after: player.items().first)
        }
    }

    private func forget(_ item: AVPlayerItem) {
        itemTrack[ObjectIdentifier(item)] = nil
        statusWatch[ObjectIdentifier(item)] = nil
    }

    private func itemEnded(_ item: AVPlayerItem?) {
        guard let item, itemTrack[ObjectIdentifier(item)] != nil else { return }
        forget(item)
        leave(skipped: false)           // heard to the end (repeat one: heard again from the start)
        // AVQueuePlayer goes on to the queued item by itself (followPlayer matches it up). With
        // nothing queued (the queue changed meanwhile, or the next song couldn't be loaded), the
        // next song is started here.
        if player.items().contains(where: { itemTrack[ObjectIdentifier($0)] != nil }) { return }
        if repeatMode != .one {
            guard let after = QueueOrder.next(after: index, count: queue.count, wrap: repeatMode == .all)
            else { stopAtEnd(); return }
            index = after
        }
        startCurrent()
    }

    /// The player's current item changed. If it isn't the one `index` points at, AVQueuePlayer
    /// went on by itself: move `index` to the song it's playing.
    private func followPlayer() {
        guard let item = player.currentItem, let id = itemTrack[ObjectIdentifier(item)] else { return }
        let key = ObjectIdentifier(item)
        guard key != shownItem else { return }
        shownItem = key
        if current?.id != id {
            // the queued song is the one after `index` (or the first, going round)
            let after = QueueOrder.next(after: index, count: queue.count, wrap: repeatMode == .all)
            if let after, queue[after].id == id { index = after }
            else if let i = queue.firstIndex(where: { $0.id == id }) { index = i }
        }
        refillNext()
        elapsed = 0
        duration = current?.duration ?? 0
        updateNowPlaying()
    }

    /// A song that can't be played (couldn't be loaded, or broke off): go on with the next one.
    private func itemFailed(_ item: AVPlayerItem?) {
        guard let item, itemTrack[ObjectIdentifier(item)] != nil else { return }
        let wasCurrent = player.currentItem === item
        let failedId = itemTrack[ObjectIdentifier(item)]
        forget(item)
        if wasCurrent { hearing = nil }      // not the song's fault: neither played nor skipped
        player.remove(item)
        if let now = player.currentItem, itemTrack[ObjectIdentifier(now)] != nil {
            if wasCurrent { followPlayer() }     // it went on to the queued song: show that one
        } else if wasCurrent || failedId == current?.id {
            next()                               // nothing left to go on to: start the next song
        }
        // a queued song that failed is left out: when this one ends, itemEnded asks for it again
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
            queue = QueueOrder.shuffled(original, first: now)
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
        followLyrics()
        followListening()
    }

    // MARK: - Played or skipped

    /// Adds up the time the current song is actually heard (not seeking); at 15 s it counts as played.
    private func followListening() {
        let now = Date()
        defer { lastTick = now }
        guard let track = current else { return }
        if hearing?.track.id != track.id {
            leave(skipped: false)       // moved on by itself (or back): neither
            hearing = (track, 0, false)
            return
        }
        guard isPlaying, player.rate > 0, let last = lastTick, var h = hearing else { return }
        h.heard += min(now.timeIntervalSince(last), 1)
        if !h.counted, h.heard >= Listening.threshold {
            h.counted = true
            listening.record(h.track, kind: "play", heard: h.heard)
        }
        hearing = h
    }

    /// The song being heard is left: skipped, when the user moved on before 15 s.
    private func leave(skipped: Bool) {
        if skipped, let h = hearing, !h.counted, h.track.id == current?.id {
            listening.record(h.track, kind: "skip", heard: h.heard)
        }
        hearing = nil
    }

    // MARK: - The line being sung, on CarPlay

    /// Settings changed: show or take away the line.
    func carLyricsChanged() {
        carLine = nil
        updateNowPlaying()
    }

    private func followLyrics() {
        guard Self.carLyricsOn, let track = current, !track.isStream else { return }
        let key = "\(track.id)|\(track.updatedAt)"        // new lyrics on the server change updatedAt
        if carLinesFor != key {
            carLinesFor = key
            carLines = []
            carLine = nil
            Task { [weak self] in
                let text = await Lyrics.load(track: track)
                guard let self, self.carLinesFor == key else { return }
                let lines = text.map(Lyrics.parse) ?? []
                self.carLines = Lyrics.isTimed(lines) ? lines : []      // plain lyrics can't follow the song
            }
            return
        }
        guard !carLines.isEmpty else { return }
        let now = Lyrics.current(in: carLines, at: elapsed)
        if now != carLine {
            carLine = now
            updateNowPlaying()
        }
    }

    /// The album line: the line being sung when there is one (and it's wanted), else the album.
    private func albumLine(_ track: Track) -> String {
        guard Self.carLyricsOn, carLinesFor?.hasPrefix(track.id + "|") == true, let i = carLine,
              carLines.indices.contains(i) else { return track.album }
        let words = carLines[i].text.trimmingCharacters(in: .whitespaces)
        return words.isEmpty ? track.album : "♪ " + words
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
            MPMediaItemPropertyAlbumTitle: albumLine(track),
            MPMediaItemPropertyPlaybackDuration: duration > 0 ? duration : (track.duration ?? 0),
            MPNowPlayingInfoPropertyElapsedPlaybackTime: elapsed,
            MPNowPlayingInfoPropertyPlaybackRate: isPlaying ? 1.0 : 0.0,
            MPNowPlayingInfoPropertyDefaultPlaybackRate: 1.0,
            MPNowPlayingInfoPropertyMediaType: MPNowPlayingInfoMediaType.audio.rawValue,
            // no queue index and count: CarPlay writes them in its corner ("MusicHub 1 of 231"),
            // where they're cut off at the edge of the screen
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
