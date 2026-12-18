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

    static func load(trackId: String) async -> String? {
        guard let api = try? API(), let req = try? api.request("v1/tracks/\(trackId)/lyrics"),
              let data = try? await api.send(req) else { return nil }
        let text = String(decoding: data, as: UTF8.self)
        return text.isEmpty ? nil : text
    }
}
