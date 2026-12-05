import Foundation
import Security

/// Stores Bearer token securely in iOS Keychain and frequent server URLs in UserDefaults.
final class KeychainStore {
    static let shared = KeychainStore()

    private let service = "com.avspider.ios.credentials"
    private let tokenAccount = "auth_token"
    private let serverKey = "avspider_server_url"
    private let savedServersKey = "avspider_saved_servers"
    private let usernameKey = "avspider_username"

    private init() {}

    var serverUrl: String {
        get { UserDefaults.standard.string(forKey: serverKey) ?? "" }
        set {
            let clean = newValue.trimmingCharacters(in: .whitespacesAndNewlines)
                .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            UserDefaults.standard.set(clean, forKey: serverKey)
            if !clean.isEmpty {
                addSavedServer(clean)
            }
        }
    }

    var username: String {
        get { UserDefaults.standard.string(forKey: usernameKey) ?? "" }
        set { UserDefaults.standard.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: usernameKey) }
    }

    var savedServers: [String] {
        UserDefaults.standard.stringArray(forKey: savedServersKey) ?? []
    }

    private func addSavedServer(_ url: String) {
        var list = savedServers.filter { $0 != url }
        list.insert(url, at: 0)
        UserDefaults.standard.set(Array(list.prefix(8)), forKey: savedServersKey)
    }

    var token: String {
        get { readKeychain(account: tokenAccount) ?? "" }
        set {
            if newValue.isEmpty {
                deleteKeychain(account: tokenAccount)
            } else {
                saveKeychain(account: tokenAccount, value: newValue)
            }
        }
    }

    func clearSession() {
        deleteKeychain(account: tokenAccount)
    }

    private func saveKeychain(account: String, value: String) {
        guard let data = value.data(using: .utf8) else { return }
        deleteKeychain(account: account)
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        SecItemAdd(query as CFDictionary, nil)
    }

    private func readKeychain(account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    private func deleteKeychain(account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
    }
}
