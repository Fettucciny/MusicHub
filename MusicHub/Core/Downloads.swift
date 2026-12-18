import Foundation
import Observation

/// Keeps a copy of every ready song on the phone. Uses a background URLSession, so downloads
/// continue after the app is closed; iOS relaunches the app in the background to finish them.
@MainActor
@Observable
final class Downloads: NSObject {
    nonisolated static let sessionID = "com.fettucciny.musichub.downloads"
    static let shared = Downloads()

    /// track id -> the server's phone_size when we downloaded it (a different size = a new version)
    private(set) var have: [String: Int] = [:]
    private(set) var active: [String: Double] = [:]     // track id -> progress 0...1
    private(set) var failures: [String: String] = [:]
    var wifiOnly: Bool = UserDefaults.standard.object(forKey: "wifiOnly") as? Bool ?? false {
        didSet { UserDefaults.standard.set(wifiOnly, forKey: "wifiOnly"); kick() }
    }

    weak var library: Library?
    @ObservationIgnored var backgroundCompletion: (() -> Void)?
    @ObservationIgnored private lazy var session: URLSession = {
        let cfg = URLSessionConfiguration.background(withIdentifier: Self.sessionID)
        cfg.sessionSendsLaunchEvents = true
        cfg.isDiscretionary = false
        cfg.httpMaximumConnectionsPerHost = 4
        return URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
    }()

    nonisolated static var audioDir: URL {
        let dir = URL.applicationSupportDirectory.appending(path: "Audio")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }
    private static var stateFile: URL { URL.applicationSupportDirectory.appending(path: "downloads.json") }

    override init() {
        super.init()
        if let data = try? Data(contentsOf: Self.stateFile),
           let saved = try? JSONDecoder().decode([String: Int].self, from: data) {
            have = saved
        }
        _ = session     // reconnect to downloads that ran while the app was closed
    }

    private func save() {
        if let data = try? JSONEncoder().encode(have) { try? data.write(to: Self.stateFile, options: .atomic) }
    }

    nonisolated static func fileURL(id: String, ext: String) -> URL { audioDir.appending(path: "\(id).\(ext)") }

    func localURL(for track: Track) -> URL? {
        let url = Self.fileURL(id: track.id, ext: track.fileExtension)
        return have[track.id] != nil && FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    func isDownloaded(_ track: Track) -> Bool { localURL(for: track) != nil }

    var usedBytes: Int64 {
        let files = (try? FileManager.default.contentsOfDirectory(at: Self.audioDir, includingPropertiesForKeys: [.fileSizeKey])) ?? []
        return files.reduce(0) { $0 + Int64((try? $1.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
    }

    // MARK: - Keeping the phone in step with the library

    /// Starts what's missing, deletes what's gone. Called after every sync.
    func kick() {
        guard let library, let api = try? API() else { return }
        let wanted = library.tracks.values.filter(\.isPlayable)
        let wantedIDs = Set(wanted.map(\.id))
        for id in have.keys where !wantedIDs.contains(id) {
            for ext in ["m4a", "mp3"] { try? FileManager.default.removeItem(at: Self.fileURL(id: id, ext: ext)) }
            have[id] = nil
        }
        save()
        session.getAllTasks { tasks in
            let running = Set(tasks.compactMap { $0.taskDescription?.components(separatedBy: "|").first })
            Task { @MainActor in
                for track in wanted.sorted(by: { $0.addedAt > $1.addedAt }) {
                    let current = self.have[track.id] == track.phoneSize && self.localURL(for: track) != nil
                    guard !current, !running.contains(track.id) else { continue }
                    guard var req = try? api.request("v1/tracks/\(track.id)/audio") else { continue }
                    req.allowsCellularAccess = !self.wifiOnly
                    let task = self.session.downloadTask(with: req)
                    task.taskDescription = "\(track.id)|\(track.phoneSize ?? 0)|\(track.fileExtension)"
                    self.active[track.id] = 0
                    task.resume()
                }
            }
        }
    }

    func removeAll() {
        session.getAllTasks { tasks in tasks.forEach { $0.cancel() } }
        try? FileManager.default.removeItem(at: Self.audioDir)
        have = [:]
        active = [:]
        save()
    }

    fileprivate func finished(id: String, size: Int, error: String?) {
        active[id] = nil
        if let error { failures[id] = error } else { failures[id] = nil; have[id] = size; save() }
    }

    fileprivate func progress(id: String, value: Double) { active[id] = value }
}

extension Downloads: URLSessionDownloadDelegate {
    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        let parts = (downloadTask.taskDescription ?? "").components(separatedBy: "|")
        guard parts.count == 3 else { return }
        let id = parts[0], size = Int(parts[1]) ?? 0, ext = parts[2]
        let code = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        guard code == 200 else {
            Task { @MainActor in self.finished(id: id, size: size, error: "HTTP \(code)") }
            return
        }
        // the temporary file is gone when this method returns: move it now
        let dest = Downloads.fileURL(id: id, ext: ext)
        try? FileManager.default.removeItem(at: dest)
        do {
            try FileManager.default.moveItem(at: location, to: dest)
            var values = URLResourceValues()
            values.isExcludedFromBackup = true      // the server has it; don't fill iCloud backups
            var url = dest
            try? url.setResourceValues(values)
            Task { @MainActor in self.finished(id: id, size: size, error: nil) }
        } catch {
            Task { @MainActor in self.finished(id: id, size: size, error: error.localizedDescription) }
        }
    }

    nonisolated func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData _: Int64,
                                totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        guard totalBytesExpectedToWrite > 0,
              let id = downloadTask.taskDescription?.components(separatedBy: "|").first else { return }
        let value = Double(totalBytesWritten) / Double(totalBytesExpectedToWrite)
        Task { @MainActor in self.progress(id: id, value: value) }
    }

    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error, let parts = task.taskDescription?.components(separatedBy: "|"), parts.count == 3 else { return }
        Task { @MainActor in self.finished(id: parts[0], size: Int(parts[1]) ?? 0, error: error.localizedDescription) }
    }

    nonisolated func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        Task { @MainActor in
            self.backgroundCompletion?()
            self.backgroundCompletion = nil
        }
    }
}
