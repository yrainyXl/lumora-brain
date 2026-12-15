import Foundation

// MARK: - Model
//
// Proposed read-only routes (server side not built yet). The server pulls 微信读书 through MCP and keeps
// a read-only copy; the app only talks to Lumora's own backend and never sees the 微信读书 token.
//   GET /api/v1/reading/summary              → ReadingSummary
//   GET /api/v1/reading/books/{id}/notes     → [BookNote]
// A 404 means the server has no reading feature yet: the page shows an empty state.

struct Book: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var author: String
    var progress: Int               // 0–100
    var chapter: String?
    var noteCount: Int
    var highlightCount: Int?
    var thoughtCount: Int?
    var lastReadAt: String?
    var todayMinutes: Int?
    var totalMinutes: Int?
    var isReading: Bool?
}

struct BookNote: Codable, Identifiable, Hashable {
    var id: String
    var bookId: String
    var chapter: String
    var highlight: String
    var thought: String?
    var createdAt: String
}

struct ReadingSummary: Codable, Hashable {
    var syncedAt: String?
    var weekMinutes: [Int]          // Monday … Sunday of the current week
    var weekNewNotes: Int?
    var books: [Book]
}

extension APIClient {
    func readingSummary() async throws -> ReadingSummary {
        try await get("/api/v1/reading/summary")
    }

    func bookNotes(id: String) async throws -> [BookNote] {
        try await get("/api/v1/reading/books/\(id)/notes")
    }
}

@MainActor
final class ReadingStore: ObservableObject {
    enum Availability: Equatable { case unknown, available, notOnServer, notConfigured }

    @Published private(set) var summary: ReadingSummary?
    @Published private(set) var notes: [String: [BookNote]] = [:]
    @Published private(set) var availability: Availability = .unknown
    @Published private(set) var loading = false
    @Published var issue: String?

    var clientProvider: @MainActor () -> APIClient? = { nil }
    private let cacheURL: URL
    #if DEBUG
    private var demo = false
    #endif

    init() {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
        cacheURL = base.appendingPathComponent("reading-summary.json")
        if let data = try? Data(contentsOf: cacheURL) {
            summary = try? JSONDecoder().decode(ReadingSummary.self, from: data)
        }
    }

    var current: Book? {
        guard let books = summary?.books else { return nil }
        return books.first { $0.isReading == true } ?? books.first
    }

    func refresh() async {
        #if DEBUG
        if demo { return }
        #endif
        guard let client = clientProvider() else {
            availability = .notConfigured
            return
        }
        loading = true
        defer { loading = false }
        do {
            let fresh = try await client.readingSummary()
            summary = fresh
            availability = .available
            issue = nil
            if let data = try? JSONEncoder().encode(fresh) { try? data.write(to: cacheURL, options: .atomic) }
        } catch APIError.http(404, _) {
            availability = .notOnServer
        } catch {
            // Keep showing the cached copy.
            issue = summary == nil ? "读书记录暂时无法获取" : "显示的是上次同步的内容"
        }
    }

    func loadNotes(for book: Book) async {
        #if DEBUG
        if demo { return }
        #endif
        guard let client = clientProvider() else { return }
        do {
            notes[book.id] = try await client.bookNotes(id: book.id)
        } catch {
            if notes[book.id] == nil { issue = "笔记暂时无法获取" }
        }
    }

    #if DEBUG
    func loadDemo(summary: ReadingSummary, notes: [String: [BookNote]]) {
        demo = true
        self.summary = summary
        self.notes = notes
        availability = .available
    }
    #endif
}
