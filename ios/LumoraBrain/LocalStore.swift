import Foundation

enum AppSettings {
    private static let serverKey = "lumora.server.url"

    static var serverURL: String {
        get { UserDefaults.standard.string(forKey: serverKey) ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: serverKey) }
    }

    /// Accepts "host", "https://host", "http://127.0.0.1:8021" and trims trailing slashes.
    static func normalizedURL(_ raw: String) -> URL? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") {
            text = "https://" + text
        }
        while text.hasSuffix("/") { text.removeLast() }
        guard let url = URL(string: text), let host = url.host, !host.isEmpty else { return nil }
        return url
    }
}

enum DraftStore {
    private static let textKey = "lumora.capture.draft.text"
    private static let idKey = "lumora.capture.draft.requestId"

    static var text: String {
        get { UserDefaults.standard.string(forKey: textKey) ?? "" }
        set { UserDefaults.standard.set(newValue, forKey: textKey) }
    }

    /// Stable across retries so the server can de-duplicate the same save.
    static var requestID: UUID {
        if let stored = UserDefaults.standard.string(forKey: idKey),
           let id = UUID(uuidString: stored) {
            return id
        }
        let id = UUID()
        UserDefaults.standard.set(id.uuidString, forKey: idKey)
        return id
    }

    static func save(text: String, requestID: UUID) {
        UserDefaults.standard.set(text, forKey: textKey)
        UserDefaults.standard.set(requestID.uuidString, forKey: idKey)
    }

    static func clear() {
        UserDefaults.standard.removeObject(forKey: textKey)
        UserDefaults.standard.removeObject(forKey: idKey)
    }
}
