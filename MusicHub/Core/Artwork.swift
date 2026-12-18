import CryptoKit
import SwiftUI
import UIKit

/// Album covers from the server (`/v1/artwork/<name>`; names are content hashes, so a cached
/// file never goes stale). Kept on disk in Caches and in memory.
@MainActor
final class ArtworkStore {
    static let shared = ArtworkStore()
    private let memory = NSCache<NSString, UIImage>()
    private var loading: [String: Task<UIImage?, Never>] = [:]

    private static var dir: URL {
        let dir = URL.cachesDirectory.appending(path: "Artwork")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// The file for a cover: the server's names are content hashes already; a source's address
    /// (a song played from For You) gets one.
    private static func file(_ name: String) -> URL {
        guard name.hasPrefix("http") else { return dir.appending(path: name) }
        let hash = SHA256.hash(data: Data(name.utf8)).map { String(format: "%02x", $0) }.joined()
        return dir.appending(path: "url-" + hash.prefix(32))
    }

    func cachedImage(_ name: String) -> UIImage? {
        if let image = memory.object(forKey: name as NSString) { return image }
        let file = Self.file(name)
        guard let data = try? Data(contentsOf: file), let image = UIImage(data: data) else { return nil }
        let small = image.preparingThumbnail(of: CGSize(width: 800, height: 800)) ?? image
        memory.setObject(small, forKey: name as NSString)
        return small
    }

    /// The cover at full size (for the lock screen, CarPlay and AirPlay receivers), once it's on disk.
    func fullImage(_ name: String) -> UIImage? {
        UIImage(contentsOfFile: Self.file(name).path)
    }

    func image(_ name: String) async -> UIImage? {
        if let image = cachedImage(name) { return image }
        if let task = loading[name] { return await task.value }
        let task = Task<UIImage?, Never> {
            let data: Data?
            if name.hasPrefix("http"), let url = URL(string: name) {
                data = try? await URLSession.shared.data(from: url).0
            } else if let api = try? API(), let req = try? api.request("v1/artwork/\(name)") {
                data = try? await api.send(req)
            } else {
                data = nil
            }
            guard let data, UIImage(data: data) != nil else { return nil }
            try? data.write(to: Self.file(name), options: .atomic)
            return self.cachedImage(name)
        }
        loading[name] = task
        let image = await task.value
        loading[name] = nil
        return image
    }
}

struct ArtworkView: View {
    let name: String?
    var size: CGFloat = 48
    var corner: CGFloat = 6
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            if let image {
                Image(uiImage: image).resizable().scaledToFill()
            } else {
                LinearGradient(colors: [.accentColor.opacity(0.55), .accentColor.opacity(0.2)],
                               startPoint: .topLeading, endPoint: .bottomTrailing)
                Image(systemName: "music.note").font(.system(size: size * 0.4)).foregroundStyle(.white.opacity(0.85))
            }
        }
        .frame(width: size, height: size)
        .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
        .task(id: name) {
            guard let name else { image = nil; return }
            image = ArtworkStore.shared.cachedImage(name)
            if image == nil { image = await ArtworkStore.shared.image(name) }
        }
    }
}
