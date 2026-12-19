import Foundation

/// Tells the server which songs are listened to (15 s or more) and which are skipped before that.
/// For You draws its "Sounds like" songs from the ones played most and leaves out the skipped ones.
/// Kept on the phone (UserDefaults) until the server has them, so nothing is lost offline.
@MainActor
final class Listening {
    static let threshold: Double = 15
    private let key = "pendingPlays"
    private var sending = false

    func record(_ track: Track, kind: String, heard: Double) {
        var event: [String: Any] = ["kind": kind, "at": Date().timeIntervalSince1970,
                                    "heard": (heard * 10).rounded() / 10,
                                    "title": track.title, "artist": track.artist]
        if !track.isStream { event["track_id"] = track.id }
        if let source = track.source { event["source"] = source }
        if let sid = track.sourceId { event["source_id"] = sid }
        var pending = load()
        pending.append(event)
        if pending.count > 1000 { pending.removeFirst(pending.count - 1000) }
        save(pending)
        flush()
    }

    /// Sends what's waiting (also at start, for what couldn't be sent before).
    func flush() {
        let pending = load()
        guard !sending, !pending.isEmpty, let api = try? API() else { return }
        sending = true
        Task {
            defer { sending = false }
            do {
                let _: Added = try await api.call("POST", "v1/plays", json: ["plays": pending])
                var now = load()
                now.removeFirst(min(pending.count, now.count))
                save(now)
            } catch {
                // the server isn't reachable: sent with the next one
            }
        }
    }

    private struct Added: Decodable { let added: Int }

    private func load() -> [[String: Any]] {
        UserDefaults.standard.array(forKey: key) as? [[String: Any]] ?? []
    }

    private func save(_ events: [[String: Any]]) {
        UserDefaults.standard.set(events, forKey: key)
    }
}
