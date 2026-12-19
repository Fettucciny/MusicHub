import Foundation

/// LRC lyrics: "[mm:ss.xx]line". Lines without times (plain lyrics) get no time.
struct LyricLine: Identifiable, Hashable {
    let id: Int
    let time: Double?
    let text: String
}

enum Lyrics {
    private static let stamp = try! NSRegularExpression(pattern: #"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]"#)

    static func parse(_ text: String) -> [LyricLine] {
        var timed: [(Double, String)] = []
        var plain: [String] = []
        for raw in text.components(separatedBy: .newlines) {
            let ns = raw as NSString
            let matches = stamp.matches(in: raw, range: NSRange(location: 0, length: ns.length))
            if matches.isEmpty {
                let line = raw.trimmingCharacters(in: .whitespaces)
                // skip tags like [ar:...] [ti:...]
                if !line.isEmpty, !(line.hasPrefix("[") && line.hasSuffix("]")) { plain.append(line) }
                continue
            }
            let words = ns.substring(from: matches.last!.range.upperBound).trimmingCharacters(in: .whitespaces)
            for m in matches {
                let minutes = Double(ns.substring(with: m.range(at: 1))) ?? 0
                let seconds = Double(ns.substring(with: m.range(at: 2)).replacingOccurrences(of: ":", with: ".")) ?? 0
                timed.append((minutes * 60 + seconds, words))
            }
        }
        if !timed.isEmpty {
            return timed.sorted { $0.0 < $1.0 }.enumerated().map { LyricLine(id: $0.offset, time: $0.element.0, text: $0.element.1) }
        }
        return plain.enumerated().map { LyricLine(id: $0.offset, time: nil, text: $0.element) }
    }

    /// The line being sung at `time`.
    static func current(in lines: [LyricLine], at time: Double) -> Int? {
        lines.lastIndex { ($0.time ?? .infinity) <= time + 0.2 }
    }

    /// Whether lines carry times (then the view follows the song and a tap seeks).
    static func isTimed(_ lines: [LyricLine]) -> Bool { lines.contains { $0.time != nil } }

    /// The song's lyrics: from the phone if saved (they work offline), else from the server, then
    /// saved. `nil` when the song has none.
    static func load(track: Track) async -> String? {
        if let saved = try? String(contentsOf: file(track), encoding: .utf8) { return saved.isEmpty ? nil : saved }
        if track.isStream {
            // not in the library: looked up by the song itself (not kept on the phone)
            guard let api = try? API() else { return nil }
            var q = [URLQueryItem(name: "title", value: track.title), URLQueryItem(name: "artist", value: track.artist),
                     URLQueryItem(name: "album", value: track.album)]
            if let s = track.source { q.append(URLQueryItem(name: "source", value: s)) }
            if let id = track.sourceId { q.append(URLQueryItem(name: "source_id", value: id)) }
            if let d = track.duration { q.append(URLQueryItem(name: "duration", value: String(Int(d)))) }
            guard var req = try? api.request("v1/lyrics", query: q) else { return nil }
            req.timeoutInterval = 30
            guard let data = try? await api.send(req) else { return nil }
            let text = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            return text.isEmpty ? nil : text
        }
        guard track.hasLyrics != false, let api = try? API(), let req = try? api.request("v1/tracks/\(track.id)/lyrics"),
              let data = try? await api.send(req) else { return nil }
        return save(String(decoding: data, as: UTF8.self), for: track)
    }

    /// Ask the server to look again (it keeps timed lyrics over plain ones). `nil`: still none.
    static func search(track: Track) async throws -> String? {
        let api = try API()
        var req = try api.request("v1/tracks/\(track.id)/lyrics/search", method: "POST")
        req.timeoutInterval = 60
        return save(String(decoding: try await api.send(req), as: UTF8.self), for: track)
    }

    private static func save(_ text: String, for track: Track) -> String? {
        let text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? text.write(to: file(track), atomically: true, encoding: .utf8)
        return text
    }

    private static var dir: URL {
        var url = URL.applicationSupportDirectory.appending(path: "Lyrics")
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? url.setResourceValues(values)
        return url
    }

    /// One file per song version (a re-download or new lyrics on the server changes `updatedAt`).
    private static func file(_ track: Track) -> URL {
        dir.appending(path: "\(track.id)-\(Int(track.updatedAt)).lrc")
    }
}
