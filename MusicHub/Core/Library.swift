import Foundation
import Observation

/// The library as the server last described it, kept on disk so the app opens offline.
/// `sync()` asks only for what changed since the last revision.
@MainActor
@Observable
final class Library {
    private(set) var tracks: [String: Track] = [:]
    private(set) var playlists: [String: Playlist] = [:]
    private(set) var rev = 0
    /// An edit the server didn't take (RootView shows it).
    var editError: String?
    var isSyncing = false

    /// Called after every sync with the full set of tracks (Downloads fetches the new ones).
    var onChange: (() -> Void)?

    private struct Saved: Codable {
        var rev: Int
        var tracks: [Track]
        var playlists: [Playlist]
    }

    private static var file: URL {
        let dir = URL.applicationSupportDirectory
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appending(path: "library.json")
    }

    init() {
        if let data = try? Data(contentsOf: Self.file),
           let saved = try? JSONDecoder().decode(Saved.self, from: data) {
            rev = saved.rev
            tracks = Dictionary(uniqueKeysWithValues: saved.tracks.map { ($0.id, $0) })
            playlists = Dictionary(uniqueKeysWithValues: saved.playlists.map { ($0.id, $0) })
        }
    }

    private func save() {
        let saved = Saved(rev: rev, tracks: Array(tracks.values), playlists: Array(playlists.values))
        if let data = try? JSONEncoder().encode(saved) {
            try? data.write(to: Self.file, options: .atomic)
        }
    }

    // MARK: - Views of the library

    var songs: [Track] {
        tracks.values.filter(\.isPlayable).sorted { $0.addedAt > $1.addedAt }
    }

    var inProgress: [Track] {
        tracks.values.filter { $0.isWorking }.sorted { $0.addedAt > $1.addedAt }
    }

    var needsAttention: [Track] {
        tracks.values.filter { $0.status == "failed" || $0.status == "review" }.sorted { $0.addedAt > $1.addedAt }
    }

    var sortedPlaylists: [Playlist] {
        playlists.values.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    struct Album: Identifiable, Hashable {
        var id: String { "\(artist)\u{1}\(name)" }
        let name: String
        let artist: String
        let artwork: String?
        let tracks: [Track]
    }

    var albums: [Album] {
        Dictionary(grouping: songs) { "\($0.mainArtist)\u{1}\($0.displayAlbum)" }
            .map { _, items in
                let sorted = items.sorted { ($0.trackNo ?? 999, $0.title) < ($1.trackNo ?? 999, $1.title) }
                return Album(name: sorted[0].displayAlbum,
                             artist: sorted[0].mainArtist,
                             artwork: sorted.first(where: { $0.artwork != nil })?.artwork, tracks: sorted)
            }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    func tracks(in playlist: Playlist) -> [Track] {
        playlist.trackIds.compactMap { tracks[$0] }
    }

    // MARK: - Sync

    func sync(full: Bool = false) async {
        guard !isSyncing, let api = try? API() else { return }
        isSyncing = true
        defer { isSyncing = false }
        do {
            let delta: LibraryDelta = try await api.get("v1/library",
                                                         query: [URLQueryItem(name: "since", value: String(full ? 0 : rev))])
            if full { tracks = [:]; playlists = [:] }
            apply(delta)
        } catch {
            // the server can't be reached: the library stays as it was
        }
    }

    func apply(_ delta: LibraryDelta) {
        for t in delta.tracks { tracks[t.id] = t }
        for id in delta.deletedTracks { tracks[id] = nil }
        for p in delta.playlists { playlists[p.id] = p }
        for id in delta.deletedPlaylists { playlists[id] = nil }
        rev = delta.rev
        save()
        onChange?()
    }

    /// After signing in to a different server.
    func reset() {
        tracks = [:]
        playlists = [:]
        rev = 0
        save()
        onChange?()
    }

    // MARK: - Edits (server first, then sync)

    /// Runs an edit from a menu or a swipe, and says so when it fails (offline, say).
    func attempt(_ edit: @escaping () async throws -> Void) {
        Task { do { try await edit() } catch { editError = error.localizedDescription } }
    }

    func edit(_ track: Track, title: String, artist: String, album: String) async throws {
        let api = try API()
        let _: Track = try await api.call("PATCH", "v1/tracks/\(track.id)",
                                          json: ["title": title, "artist": artist, "album": album])
        await sync()
    }

    func accept(_ track: Track) async throws {
        let _: Track = try await API().call("PATCH", "v1/tracks/\(track.id)", json: ["accept": true])
        await sync()
    }

    func retry(_ track: Track) async throws {
        let _: Track = try await API().call("POST", "v1/tracks/\(track.id)/retry")
        await sync()
    }

    func replace(_ track: Track, with candidate: Candidate) async throws {
        let _: Track = try await API().call("POST", "v1/tracks/\(track.id)/replace",
                                            json: ["source": candidate.source, "source_id": candidate.sourceId])
        await sync()
    }

    func delete(_ track: Track) async throws {
        let _: OKResponse = try await API().call("DELETE", "v1/tracks/\(track.id)")
        await sync()
    }

    func add(_ candidate: Candidate, to playlist: Playlist? = nil) async throws {
        let _: Track = try await API().call("POST", "v1/add", json: ["source": candidate.source,
                                                                     "source_id": candidate.sourceId,
                                                                     "playlist_id": playlist?.id])
        await sync()
    }

    @discardableResult
    func createPlaylist(name: String, trackIds: [String] = []) async throws -> String {
        struct Created: Decodable { let id: String }
        let made: Created = try await API().call("POST", "v1/playlists", json: ["name": name, "track_ids": trackIds])
        await sync()
        return made.id
    }

    func setTracks(_ ids: [String], of playlist: Playlist) async throws {
        playlists[playlist.id]?.trackIds = ids        // show it at once; the server's answer follows
        do {
            // `before`: what this edit started from, so songs a share added meanwhile are kept
            let _: OKResponse = try await API().call("PATCH", "v1/playlists/\(playlist.id)",
                                                     json: ["track_ids": ids, "before": playlist.trackIds])
        } catch {
            if playlists[playlist.id]?.trackIds == ids { playlists[playlist.id]?.trackIds = playlist.trackIds }
            throw error
        }
        await sync()
    }

    func rename(_ playlist: Playlist, to name: String) async throws {
        let _: OKResponse = try await API().call("PATCH", "v1/playlists/\(playlist.id)", json: ["name": name])
        await sync()
    }

    func delete(_ playlist: Playlist) async throws {
        let _: OKResponse = try await API().call("DELETE", "v1/playlists/\(playlist.id)")
        await sync()
    }

    func add(_ track: Track, to playlist: Playlist) async throws {
        guard !playlist.trackIds.contains(track.id) else { return }
        try await setTracks(playlist.trackIds + [track.id], of: playlist)
    }
}

struct OKResponse: Decodable { var ok: Bool? }
