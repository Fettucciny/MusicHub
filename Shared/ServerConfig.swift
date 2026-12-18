import Foundation
import Security

/// The server address and token, in the Keychain (this device only, survives updates), in an
/// access group the share extension also has, so "Share → MusicHub" can send links.
struct ServerConfig: Codable, Equatable, Sendable {
    var url: String
    var token: String

    var baseURL: URL? {
        var text = url.trimmingCharacters(in: .whitespacesAndNewlines)
        if !text.contains("://") { text = "https://" + text }
        while text.hasSuffix("/") { text.removeLast() }
        return URL(string: text)
    }

    private static let service = "com.fettucciny.musichub"
    private static let account = "server"
    /// Team prefix + the group in both targets' `keychain-access-groups` entitlement.
    static let sharedGroup = "743LM73KKN.com.fettucciny.musichub.shared"

    static var saved: ServerConfig? {
        get {
            var query = baseQuery
            query[kSecReturnData as String] = true
            query[kSecMatchLimit as String] = kSecMatchLimitOne
            var result: AnyObject?
            guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
                  let data = result as? Data else { return nil }
            return try? JSONDecoder().decode(ServerConfig.self, from: data)
        }
        set {
            SecItemDelete(baseQuery as CFDictionary)
            guard let newValue, let data = try? JSONEncoder().encode(newValue) else { return }
            var add = baseQuery
            add[kSecValueData as String] = data
            // readable after the first unlock, so background downloads can use it
            add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            SecItemAdd(add as CFDictionary, nil)
        }
    }

    private static var baseQuery: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: account,
         kSecAttrAccessGroup as String: sharedGroup]
    }
}
