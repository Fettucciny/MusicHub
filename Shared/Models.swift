import Foundation

/// What the server sends (see server/README.md). Field names are snake_case on the wire.
struct Track: Codable, Identifiable, Hashable, Sendable {
    let id: String
    var title: String
    var artist: String
    var album: String
    var albumArtist: String?
    var trackNo: Int?
    var year: Int?
    var duration: Double?
    var source: String?
    var sourceId: String?
    var codec: String?
    var bitrate: Int?
    var sampleRate: Int?
    var phoneSize: Int?
    var phoneCodec: String?
    var artwork: String?
    var status: String
    var error: String?
    var matchScore: Double?
    var originUrl: String?
    var addedAt: Double
    var updatedAt: Double
    var hasLyrics: Bool?
    /// How loud the song is (LUFS, measured by the server), to play songs at one level.
    var loudness: Double?
    /// The source the song was shared from, when the server can play a clip of it (Check Song).
    var originSource: String?
    /// A song not in the library, played from the server (For You, Search): its server path.
    var streamPath: String? = nil

    /// Has a file to play: ready, to be checked, or being downloaded again on the server (then the
    /// phone keeps playing its copy until the new one arrives).
    var isPlayable: Bool { status == "ready" || status == "review" || (isWorking && (phoneSize ?? 0) > 0) }
    var isWorking: Bool { ["queued", "matching", "downloading"].contains(status) }
    var displayArtist: String { artist.isEmpty ? "Unknown Artist" : artist }
    /// Whose album it is: the album's artist, else (the server has none) the song's first artist.
    var mainArtist: String {
        if let albumArtist, !albumArtist.isEmpty { return albumArtist }
        return artist.components(separatedBy: " / ").first ?? ""
    }
    var displayAlbum: String { album.isEmpty ? "Singles" : album }
    /// File extension of the phone copy.
    var fileExtension: String { phoneCodec == "mp3" ? "mp3" : "m4a" }

    var qualityLabel: String {
        var parts: [String] = []
        if let codec { parts.append(codec == "flac" ? "Lossless" : codec.uppercased()) }
        if let sampleRate, codec == "flac" { parts.append(String(format: "%.1f kHz", Double(sampleRate) / 1000)) }
        else if let bitrate { parts.append("\(bitrate / 1000) kbps") }
        if let source { parts.append(Source.name(source)) }
        return parts.joined(separator: " · ")
    }
}

struct Playlist: Codable, Identifiable, Hashable, Sendable {
    let id: String
    var name: String
    var originUrl: String?
    var createdAt: Double
    var trackIds: [String]
}

struct LibraryDelta: Codable, Sendable {
    let rev: Int
    let tracks: [Track]
    let deletedTracks: [String]
    let playlists: [Playlist]
    let deletedPlaylists: [String]
}

struct Job: Codable, Identifiable, Hashable, Sendable {
    let id: String
    var url: String?
    var text: String?
    var playlistId: String?
    var status: String
    var message: String?
    var title: String?
    var total: Int
    var createdAt: Double
    var updatedAt: Double
    /// A shared Bilibili video with several episodes, while the user picks (status "choose").
    var choices: EpisodeChoices?
}

struct EpisodeChoices: Codable, Hashable, Sendable {
    var pages: [Episode]
    var linked: Int?            // the episode the shared link was on
    var artworkUrl: String?
}

struct Episode: Codable, Hashable, Sendable, Identifiable {
    var id: Int { page }
    let page: Int
    let part: String
    let duration: Double?
}

struct PlaylistSummary: Codable, Identifiable, Hashable, Sendable {
    let id: String
    var name: String
    var count: Int
}

struct Candidate: Codable, Identifiable, Hashable, Sendable {
    var id: String { "\(source):\(sourceId ?? "")" }
    let source: String
    let sourceId: String?
    let title: String
    let artist: String
    let album: String?
    let duration: Double?
    let artworkUrl: String?
    /// The library's song, when the library has it already (search results).
    var libraryId: String? = nil
    /// For You: made on the server already, so it starts at once.
    var ready: Bool? = nil

    /// The server path of a 30-second clip of it.
    var clipPath: String? { sourceId.map { "v1/clip/\(source)/\($0)" } }
}

extension Track {
    /// A song from For You or Search, to listen to before adding it (Apple Music's: the server
    /// plays the same song from another source).
    init?(listening c: Candidate) {
        guard let sid = c.sourceId, ["netease", "ytmusic", "youtube", "apple"].contains(c.source) else { return nil }
        self.init(id: "listen:\(c.source):\(sid)", title: c.title, artist: c.artist, album: c.album ?? "",
                  duration: c.duration, source: c.source, sourceId: sid, artwork: c.artworkUrl,
                  status: "ready", addedAt: 0, updatedAt: 0, streamPath: "v1/listen/\(c.source)/\(sid)")
    }

    var isStream: Bool { streamPath != nil }

    /// The search result it was made from (to add it).
    var asCandidate: Candidate? {
        guard isStream, let source, let sourceId else { return nil }
        return Candidate(source: source, sourceId: sourceId, title: title, artist: artist, album: album,
                         duration: duration, artworkUrl: artwork)
    }
}

/// A For You section: songs to discover.
struct DiscoverSection: Codable, Identifiable, Sendable {
    let id: String
    let title: String
    let subtitle: String?
    let songs: [Candidate]
}

struct ServerStatus: Codable, Sendable {
    struct NetEase: Codable, Sendable {
        var configured: Bool
        var loggedIn: Bool
        var nickname: String?
        var vip: Bool?
        var error: String?
    }
    struct YouTube: Codable, Sendable {
        var cookies: Bool
        var potProvider: Bool
    }
    var version: String
    var sourceOrder: [String]
    var tracks: [String: Int]
    var netease: NetEase
    var youtube: YouTube
}

struct QRLogin: Codable, Sendable {
    var key: String
    var qrImage: String?
    var qrUrl: String?
}

struct QRCheck: Codable, Sendable {
    var status: String
    var nickname: String?
}

enum Source {
    static let all = ["netease", "ytmusic", "youtube"]
    /// Searched by Search: the three plus Apple Music's catalog (found elsewhere when added).
    static let searchable = ["netease", "ytmusic", "apple", "youtube"]
    static func icon(_ id: String) -> String {
        switch id {
        case "netease": "cloud.fill"
        case "ytmusic": "music.note"
        case "youtube": "play.rectangle.fill"
        case "apple": "apple.logo"
        case "bilibili": "tv"
        default: "music.note"
        }
    }
    static func name(_ id: String) -> String {
        switch id {
        case "netease": "NetEase"
        case "ytmusic": "YouTube Music"
        case "youtube": "YouTube"
        case "apple": "Apple Music"
        case "bilibili": "Bilibili"
        default: id
        }
    }
}
