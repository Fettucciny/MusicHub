import Foundation

enum APIError: LocalizedError {
    case notSetUp
    case server(Int, String)
    case badAddress

    var errorDescription: String? {
        switch self {
        case .notSetUp: "Set up your server in MusicHub's Settings first."
        case .badAddress: "That server address doesn't look right."
        case let .server(code, message): code == 401 ? "The server refused the token." : message
        }
    }
}

/// The MusicHub server's API (server/musichub_server/main.py).
struct API: Sendable {
    let config: ServerConfig

    init(config: ServerConfig) { self.config = config }

    init() throws {
        guard let saved = ServerConfig.saved else { throw APIError.notSetUp }
        config = saved
    }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()
    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        return e
    }()

    func request(_ path: String, method: String = "GET", query: [URLQueryItem] = [], body: Data? = nil,
                 contentType: String = "application/json") throws -> URLRequest {
        guard let base = config.baseURL,
              var parts = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)
        else { throw APIError.badAddress }
        if !query.isEmpty { parts.queryItems = query }
        guard let url = parts.url else { throw APIError.badAddress }
        var req = URLRequest(url: url, timeoutInterval: 30)
        req.httpMethod = method
        req.setValue("Bearer \(config.token)", forHTTPHeaderField: "Authorization")
        req.setValue("MusicHub-iOS", forHTTPHeaderField: "User-Agent")   // Cloudflare rejects some defaults
        if let body {
            req.httpBody = body
            req.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        return req
    }

    func send(_ req: URLRequest) async throws -> Data {
        let (data, response) = try await URLSession.shared.data(for: req)
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"]
            throw APIError.server(code, (detail as? String) ?? "The server answered \(code).")
        }
        return data
    }

    func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        try Self.decoder.decode(T.self, from: await send(request(path, query: query)))
    }

    @discardableResult
    func call<T: Decodable>(_ method: String, _ path: String, json: [String: Any?] = [:],
                            query: [URLQueryItem] = []) async throws -> T {
        let clean = json.compactMapValues { $0 }
        let body = method == "GET" || method == "DELETE" ? nil : try JSONSerialization.data(withJSONObject: clean)
        return try Self.decoder.decode(T.self, from: await send(request(path, method: method, query: query, body: body)))
    }

    // MARK: - Calls

    func share(url: String?, text: String?, playlistId: String?, newPlaylist: Bool?) async throws -> Job {
        try await call("POST", "v1/share", json: ["url": url, "text": text, "playlist_id": playlistId,
                                                   "new_playlist": newPlaylist])
    }

    func playlists() async throws -> [PlaylistSummary] { try await get("v1/playlists") }

    func job(_ id: String) async throws -> Job { try await get("v1/jobs/\(id)") }

    /// The episodes of a shared Bilibili video to add.
    func choose(job id: String, pages: [Int]) async throws -> Job {
        try await call("POST", "v1/jobs/\(id)/choose", json: ["pages": pages])
    }

    func status() async throws -> ServerStatus { try await get("v1/status") }
}
