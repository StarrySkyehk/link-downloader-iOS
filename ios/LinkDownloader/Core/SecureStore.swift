import CryptoKit
import Foundation
import Security

/// 登录信息（B站登录、网站 cookies）的 AES-256-GCM 加解密，密钥安全存储在 iOS Keychain。
enum SecureStore {
    private static let service = "com.videodl.ios.keys"
    private static let loginAccount = "videodl_login_v1"
    private static let lock = NSLock()

    static func symmetricKey(account: String = loginAccount) throws -> SymmetricKey {
        lock.lock()
        defer { lock.unlock() }

        if let existing = try loadKeyData(account: account), existing.count == 32 {
            return SymmetricKey(data: existing)
        }
        var bytes = [UInt8](repeating: 0, count: 32)
        let status = SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes)
        if status != errSecSuccess {
            let key = SymmetricKey(size: .bits256)
            let raw = key.withUnsafeBytes { Data($0) }
            try saveKeyData(raw, account: account)
            return key
        }
        let data = Data(bytes)
        try saveKeyData(data, account: account)
        return SymmetricKey(data: data)
    }

    private static func loadKeyData(account: String) throws -> Data? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecItemNotFound {
            return nil
        }
        guard status == errSecSuccess, let data = item as? Data else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }
        return data
    }

    private static func saveKeyData(_ data: Data, account: String) throws {
        let delQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(delQuery as CFDictionary)

        let addQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let status = SecItemAdd(addQuery as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw NSError(domain: NSOSStatusErrorDomain, code: Int(status))
        }
    }

    /// 明文（base64）→ 随机 12 字节 nonce + 密文 + 16 字节 GCM tag（base64）
    static func encrypt(plainB64: String) -> String? {
        guard let plain = Data(base64Encoded: plainB64, options: .ignoreUnknownCharacters) else {
            return nil
        }
        do {
            let key = try symmetricKey(account: loginAccount)
            let sealed = try AES.GCM.seal(plain, using: key)
            guard let combined = sealed.combined else { return nil }
            return combined.base64EncodedString()
        } catch {
            return nil
        }
    }

    /// combined（base64）→ 明文（base64）
    static func decrypt(blobB64: String) -> String? {
        guard let blob = Data(base64Encoded: blobB64, options: .ignoreUnknownCharacters) else {
            return nil
        }
        do {
            let key = try symmetricKey(account: loginAccount)
            let box = try AES.GCM.SealedBox(combined: blob)
            let plain = try AES.GCM.open(box, using: key)
            return plain.base64EncodedString()
        } catch {
            return nil
        }
    }
}

/// 网盘引擎账号加密密钥（64 位十六进制），存在 iOS Keychain。
enum PanKey {
    private static let panAccount = "pan_engine_key_v1"

    static func getHex() -> String? {
        do {
            let key = try SecureStore.symmetricKey(account: panAccount)
            return key.withUnsafeBytes { ptr in
                ptr.map { String(format: "%02x", $0) }.joined()
            }
        } catch {
            return nil
        }
    }
}
