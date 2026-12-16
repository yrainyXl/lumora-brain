import Foundation

// MARK: - Model (docs/SLEEP.md §1, §4)

struct SleepSession: Codable, Identifiable, Hashable {
    var id: String
    var sleepAt: String
    var wakeAt: String?
    var nightDate: String
    var durationMin: Int?
    var status: String          // sleeping | completed | incomplete
    var sleepSource: String
    var wakeSource: String?
    var revision: Int
    var createdAt: String
    var updatedAt: String

    var sleepDate: Date? { Dates.parse(sleepAt) }
    var wakeDate: Date? { Dates.parse(wakeAt) }
    var isSleeping: Bool { status == "sleeping" }
    var isLocalOnly: Bool { id.hasPrefix("local_") }

    /// §3.1: night_date = Shanghai date of (sleep_at − 12h).
    static func nightDate(for sleep: Date) -> String {
        Clock.dayKey(sleep.addingTimeInterval(-12 * 3600))
    }

    static func minutes(from start: Date, to end: Date) -> Int {
        max(0, Int(end.timeIntervalSince(start) / 60))
    }
}

struct SleepCurrent: Decodable {
    var session: SleepSession?
    var stale: Bool
}

private struct SleepStartBody: Encodable {
    var at: String
    var closePrevious: String?
}

private struct SleepEndBody: Encodable {
    var at: String
    var sessionId: String?
}

private struct SleepPatchBody: Encodable {
    var status: String
    var revision: Int
}

extension APIClient {
    func sleepStart(at: Date, key: UUID, closePrevious: String? = nil) async throws -> SleepSession {
        try await post("/api/v1/sleep/start",
                       body: SleepStartBody(at: Clock.iso(at), closePrevious: closePrevious),
                       idempotencyKey: key.uuidString)
    }

    func sleepEnd(at: Date, key: UUID, sessionID: String?) async throws -> SleepSession {
        try await post("/api/v1/sleep/end",
                       body: SleepEndBody(at: Clock.iso(at), sessionId: sessionID),
                       idempotencyKey: key.uuidString)
    }

    func sleepSessions(from: String, to: String, limit: Int = 62) async throws -> [SleepSession] {
        try await get("/api/v1/sleep/sessions", query: [
            URLQueryItem(name: "from", value: from),
            URLQueryItem(name: "to", value: to),
            URLQueryItem(name: "limit", value: "\(limit)"),
        ])
    }

    func sleepMarkIncomplete(id: String, revision: Int) async throws -> SleepSession {
        var request = try request(path: "/api/v1/sleep/sessions/\(id)", method: "PATCH")
        request.httpBody = try JSONEncoder.lumora.encode(SleepPatchBody(status: "incomplete", revision: revision))
        return try decode(try await send(request))
    }
}

// MARK: - Local-first store (docs/SLEEP.md §3.6)

/// Check-ins are written locally first and replayed to the server in order.
/// If the server has no sleep routes yet (404), everything stays on this device.
@MainActor
final class SleepStore: ObservableObject {
    struct PendingAction: Codable, Hashable {
        enum Kind: String, Codable { case start, end, incomplete }
        var kind: Kind
        var at: Date
        var key: UUID
        var localID: String
    }

    private struct Snapshot: Codable {
        var sessions: [SleepSession]
        var queue: [PendingAction]
    }

    @Published private(set) var sessions: [SleepSession] = []
    @Published private(set) var queue: [PendingAction] = []
    @Published private(set) var serverSupported: Bool?
    @Published var issue: String?

    var clientProvider: @MainActor () -> APIClient? = { nil }
    private var syncing = false
    private let fileURL: URL

    init(fileName: String = "sleep-local.json") {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        fileURL = base.appendingPathComponent(fileName)
        load()
    }

    // MARK: State

    var current: SleepSession? {
        sessions.filter(\.isSleeping).max { $0.sleepAt < $1.sleepAt }
    }

    /// §3.4: a "sleeping" session older than 16 hours needs a decision.
    var staleCurrent: SleepSession? {
        guard let current, let start = current.sleepDate,
              Date().timeIntervalSince(start) > 16 * 3600 else { return nil }
        return current
    }

    var lastCompleted: SleepSession? {
        sessions.filter { $0.status == "completed" }.max { $0.sleepAt < $1.sleepAt }
    }

    var isUnsynced: Bool { !queue.isEmpty && serverSupported != false }

    // MARK: Actions

    func startSleep(at date: Date = Date()) {
        if let current, let start = current.sleepDate {
            // §3.3: a second tap within 10 minutes is the same check-in.
            if date.timeIntervalSince(start) < 600 { return }
            markIncomplete(current)
        }
        let now = Clock.iso(Date())
        let id = "local_" + UUID().uuidString.lowercased()
        sessions.append(SleepSession(
            id: id, sleepAt: Clock.iso(date), wakeAt: nil,
            nightDate: SleepSession.nightDate(for: date), durationMin: nil,
            status: "sleeping", sleepSource: "tap", wakeSource: nil,
            revision: 1, createdAt: now, updatedAt: now
        ))
        enqueue(.init(kind: .start, at: date, key: UUID(), localID: id))
    }

    func endSleep(at date: Date = Date(), source: String = "tap") {
        guard let index = sessions.firstIndex(where: { $0.id == current?.id }),
              let start = sessions[index].sleepDate else { return }
        let wake = max(date, start.addingTimeInterval(60))
        sessions[index].wakeAt = Clock.iso(wake)
        sessions[index].durationMin = SleepSession.minutes(from: start, to: wake)
        sessions[index].status = "completed"
        sessions[index].wakeSource = source
        sessions[index].updatedAt = Clock.iso(Date())
        enqueue(.init(kind: .end, at: wake, key: UUID(), localID: sessions[index].id))
    }

    func markIncomplete(_ session: SleepSession) {
        guard let index = sessions.firstIndex(where: { $0.id == session.id }) else { return }
        sessions[index].status = "incomplete"
        sessions[index].durationMin = nil
        sessions[index].updatedAt = Clock.iso(Date())
        enqueue(.init(kind: .incomplete, at: Date(), key: UUID(), localID: session.id))
    }

    private func enqueue(_ action: PendingAction) {
        queue.append(action)
        save()
        Task { await sync() }
    }

    // MARK: Sync

    func sync() async {
        guard !syncing, let client = clientProvider() else { return }
        syncing = true
        defer { syncing = false }
        do {
            try await flush(client)
            try await pull(client)
            serverSupported = true
            issue = nil
        } catch APIError.http(404, _) {
            // Older server without sleep routes: keep the local copy as the only copy.
            serverSupported = false
        } catch {
            if serverSupported != false { issue = "睡眠打卡未同步，联网后会自动补发。" }
        }
        save()
    }

    private func flush(_ client: APIClient) async throws {
        while let action = queue.first {
            switch action.kind {
            case .start:
                do {
                    let remote = try await client.sleepStart(at: action.at, key: action.key)
                    replace(localID: action.localID, with: remote)
                } catch APIError.http(409, _) {
                    // An older session is still open on the server: close it as incomplete and retry once.
                    let remote = try await client.sleepStart(at: action.at, key: action.key, closePrevious: "incomplete")
                    replace(localID: action.localID, with: remote)
                } catch APIError.http(422, let message) {
                    issue = "有一次睡觉打卡被服务器拒绝：\(message)"
                }
            case .end:
                let serverID = sessions.first { $0.id == action.localID }.flatMap { $0.isLocalOnly ? nil : $0.id }
                do {
                    let remote = try await client.sleepEnd(at: action.at, key: action.key, sessionID: serverID)
                    replace(localID: action.localID, with: remote)
                } catch APIError.http(409, _) {
                    issue = "服务器上没有进行中的睡眠，这次起床打卡只保存在本机。"
                } catch APIError.http(422, let message) {
                    issue = "有一次起床打卡被服务器拒绝：\(message)"
                }
            case .incomplete:
                if let session = sessions.first(where: { $0.id == action.localID }), !session.isLocalOnly {
                    do {
                        let remote = try await client.sleepMarkIncomplete(id: session.id, revision: session.revision)
                        replace(localID: action.localID, with: remote)
                    } catch APIError.http(409, _) {
                        // Changed on another device; the pull below brings the current version.
                    }
                }
            }
            queue.removeFirst()
            save()
        }
    }

    private func pull(_ client: APIClient) async throws {
        let calendar = Clock.calendar
        let today = Date()
        let from = calendar.date(byAdding: .day, value: -62, to: today) ?? today
        let remote = try await client.sleepSessions(from: Clock.dayKey(from), to: Clock.dayKey(today))
        guard queue.isEmpty else { return }
        let fromKey = Clock.dayKey(from)
        // Keep local-only history older than the pulled window (e.g. kept from before the server had sleep).
        let kept = sessions.filter { $0.nightDate < fromKey }
        sessions = kept + remote
    }

    private func replace(localID: String, with remote: SleepSession) {
        if let index = sessions.firstIndex(where: { $0.id == localID }) {
            sessions[index] = remote
        } else if !sessions.contains(where: { $0.id == remote.id }) {
            sessions.append(remote)
        }
        // Later queued actions still reference the local id; point them at the server id.
        for index in queue.indices where queue[index].localID == localID {
            queue[index].localID = remote.id
        }
    }

    // MARK: Persistence

    private func load() {
        guard let data = try? Data(contentsOf: fileURL),
              let snapshot = try? JSONDecoder().decode(Snapshot.self, from: data) else { return }
        sessions = snapshot.sessions
        queue = snapshot.queue
    }

    private func save() {
        #if DEBUG
        if demo { return }   // synthetic demo data never touches the local file
        #endif
        let snapshot = Snapshot(sessions: sessions, queue: queue)
        if let data = try? JSONEncoder().encode(snapshot) {
            try? data.write(to: fileURL, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
    }

    #if DEBUG
    private var demo = false

    func loadDemo(_ sessions: [SleepSession]) {
        demo = true
        self.sessions = sessions
        queue = []
        serverSupported = false
        clientProvider = { nil }
    }
    #endif
}

// MARK: - Statistics for the record card (no AI, numbers only)

struct SleepNight: Identifiable, Hashable {
    var id: String { day }
    var day: String            // night_date
    var date: Date
    var session: SleepSession?

    var start: Date? { session?.sleepDate }
    var end: Date? { session?.wakeDate }
    var minutes: Int? { session?.durationMin }
}

struct SleepStats {
    let nights: [SleepNight]

    init(sessions: [SleepSession], days: [Date]) {
        let primary = Dictionary(grouping: sessions) { $0.nightDate }
            .mapValues { group in
                // Prefer the longest session of the night (a nap does not replace the night).
                group.max { ($0.durationMin ?? 0) < ($1.durationMin ?? 0) }
            }
        nights = days.map { day in
            let key = Clock.dayKey(day)
            return SleepNight(day: key, date: day, session: primary[key] ?? nil)
        }
    }

    var completed: [SleepNight] { nights.filter { $0.minutes != nil } }
    var recorded: Int { nights.filter { $0.session != nil }.count }

    var averageMinutes: Int? {
        let values = completed.compactMap(\.minutes)
        guard !values.isEmpty else { return nil }
        return values.reduce(0, +) / values.count
    }

    var longest: SleepNight? { completed.max { ($0.minutes ?? 0) < ($1.minutes ?? 0) } }
    var shortest: SleepNight? { completed.min { ($0.minutes ?? 0) < ($1.minutes ?? 0) } }

    /// Minutes after 18:00 of the night date (so 00:30 → 390), for averaging bedtimes across midnight.
    static func offsetMinutes(_ date: Date, night: Date) -> Int {
        let base = Clock.calendar.date(bySettingHour: 18, minute: 0, second: 0, of: night) ?? night
        return Int(date.timeIntervalSince(base) / 60)
    }

    var bedtimeOffsets: [Int] { nights.compactMap { night in night.start.map { Self.offsetMinutes($0, night: night.date) } } }
    var wakeOffsets: [Int] { completed.compactMap { night in night.end.map { Self.offsetMinutes($0, night: night.date) } } }

    static func mean(_ values: [Int]) -> Int? {
        values.isEmpty ? nil : values.reduce(0, +) / values.count
    }

    static func spread(_ values: [Int]) -> Int? {
        guard values.count > 1, let mean = mean(values) else { return nil }
        let variance = values.map { Double(($0 - mean) * ($0 - mean)) }.reduce(0, +) / Double(values.count)
        return Int(variance.squareRoot())
    }

    static func clockLabel(offset: Int) -> String {
        let total = ((offset + 18 * 60) % (24 * 60) + 24 * 60) % (24 * 60)
        return String(format: "%02d:%02d", total / 60, total % 60)
    }

    // MARK: Ranges

    static func week(containing date: Date) -> [Date] {
        let calendar = Clock.calendar
        let start = calendar.dateInterval(of: .weekOfYear, for: date)?.start ?? date
        return (0..<7).compactMap { calendar.date(byAdding: .day, value: $0, to: start) }
    }

    static func month(containing date: Date) -> [Date] {
        let calendar = Clock.calendar
        guard let interval = calendar.dateInterval(of: .month, for: date) else { return [] }
        let count = calendar.dateComponents([.day], from: interval.start, to: interval.end).day ?? 30
        return (0..<count).compactMap { calendar.date(byAdding: .day, value: $0, to: interval.start) }
    }

    /// The night that "today" belongs to (after midnight, it is still last night).
    static var currentNightDate: Date {
        Clock.date(fromDayKey: SleepSession.nightDate(for: Date())) ?? Date()
    }
}
