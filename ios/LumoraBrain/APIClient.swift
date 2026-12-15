import Foundation

enum APIError: LocalizedError, Equatable {
    case notConfigured
    case unauthorized
    case http(Int, String)
    case transport(String)
    case decoding(String)

    var errorDescription: String? {
        switch self {
        case .notConfigured:
            return "请先在设置中填写服务器地址和访问令牌"
        case .unauthorized:
            return "认证失败，请检查访问令牌"
        case let .http(code, message):
            return "服务器返回 \(code)\(message.isEmpty ? "" : "：\(message)")"
        case let .transport(message):
            return "网络错误：\(message)"
        case let .decoding(message):
            return "数据解析失败：\(message)"
        }
    }
}

struct APIClient {
    let baseURL: URL
    let token: String?
    private let session: URLSession

    init(baseURL: URL, token: String?) {
        self.baseURL = baseURL
        self.token = token
        let configuration = URLSessionConfiguration.default
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 30
        configuration.waitsForConnectivity = true
        self.session = URLSession(configuration: configuration)
    }

    // MARK: - Endpoints

    func health() async throws -> Bool {
        let data = try await send(request(path: "/healthz"))
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return false
        }
        return (object["status"] as? String) == "ok"
    }

    func meta() async throws -> ServerMeta {
        try await get("/api/v1/meta")
    }

    func whoAmI() async throws -> WhoAmI {
        try await get("/api/v1/auth/whoami")
    }

    func listRecords(limit: Int = 50) async throws -> [RecordItem] {
        try await get("/api/v1/records", query: [URLQueryItem(name: "limit", value: "\(limit)")])
    }

    func record(id: String) async throws -> RecordItem {
        try await get("/api/v1/records/\(id)")
    }

    func searchRecords(_ text: String, limit: Int = 30) async throws -> [SearchHit] {
        let response: SearchResponse = try await get(
            "/api/v1/records/search",
            query: [
                URLQueryItem(name: "q", value: text),
                URLQueryItem(name: "limit", value: "\(limit)"),
            ]
        )
        return response.items
    }

    func createRecord(content: String, requestID: UUID) async throws -> RecordItem {
        let body = RecordCreateBody(content: content, title: nil, tags: [], goalId: nil)
        return try await post(
            "/api/v1/records", body: body, idempotencyKey: requestID.uuidString.lowercased()
        )
    }

    func updateRecord(id: String, content: String) async throws -> RecordItem {
        try await patch("/api/v1/records/\(id)", body: RecordUpdateBody(content: content))
    }

    func deleteRecord(id: String) async throws {
        let request = try request(path: "/api/v1/records/\(id)", method: "DELETE")
        _ = try await send(request)
    }

    func listGoals() async throws -> [Goal] {
        try await get("/api/v1/goals")
    }

    func goal(id: String) async throws -> Goal {
        try await get("/api/v1/goals/\(id)")
    }

    func createGoal(
        type: String, title: String, background: String, nextAction: String, reviewCycleDays: Int?
    ) async throws -> Goal {
        let body = GoalCreateBody(
            type: type, title: title, background: background, nextAction: nextAction,
            reviewCycleDays: reviewCycleDays
        )
        return try await post("/api/v1/goals", body: body)
    }

    func addGoalProgress(id: String, note: String) async throws -> Goal {
        try await post("/api/v1/goals/\(id)/progress", body: GoalProgressBody(note: note))
    }

    func updateGoalStatus(id: String, status: String) async throws -> Goal {
        try await patch("/api/v1/goals/\(id)", body: GoalStatusBody(status: status))
    }

    func markGoalReviewed(id: String) async throws -> Goal {
        try await post("/api/v1/goals/\(id)/review", body: EmptyBody())
    }

    func listReminders(status: String = "pending") async throws -> [Reminder] {
        try await get(
            "/api/v1/reminders", query: [URLQueryItem(name: "status", value: status)]
                + (status == "pending" ? [URLQueryItem(name: "today", value: "true"), URLQueryItem(name: "include_done", value: "true")] : [])
        )
    }

    func reminder(id: String) async throws -> Reminder {
        try await get("/api/v1/reminders/\(id)")
    }

    func createReminder(
        title: String, body: String, dueAt: Date?, recurrence: Recurrence?
    ) async throws -> Reminder {
        let payload = ReminderCreateBody(
            title: title,
            body: body,
            dueAt: dueAt.map { Dates.day($0) },
            priority: "medium",
            recurrence: recurrence
        )
        return try await post("/api/v1/reminders", body: payload)
    }

    func act(on reminderID: String, action: String, snoozeUntil: Date?) async throws -> Reminder {
        let payload = ReminderActionBody(
            action: action, snoozeUntil: snoozeUntil.map { Dates.day($0) }
        )
        return try await post("/api/v1/reminders/\(reminderID)/action", body: payload)
    }

    func registerDevice(token: String, environment: String) async throws {
        let _: DeviceAck = try await post(
            "/api/v1/devices",
            body: DeviceBody(token: token, environment: environment, platform: "ios")
        )
    }

    func revokeDevice(token: String) async throws {
        var request = try request(path: "/api/v1/devices/\(token)")
        request.httpMethod = "DELETE"
        _ = try await send(request)
    }

    // MARK: - Transport

    private func request(
        path: String,
        method: String = "GET",
        query: [URLQueryItem] = [],
        idempotencyKey: String? = nil
    ) throws -> URLRequest {
        guard let endpoint = URL(string: path, relativeTo: baseURL), var components = URLComponents(url: endpoint, resolvingAgainstBaseURL: true) else {
            throw APIError.notConfigured
        }
        components.queryItems = query.isEmpty ? nil : query
        guard let url = components.url else { throw APIError.notConfigured }
        var request = URLRequest(url: url)
        request.httpMethod = method
        if method == "POST" || method == "PATCH" {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("LumoraBrain-iOS/0.1.0", forHTTPHeaderField: "X-Client")
        if let token, !token.isEmpty {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        if let idempotencyKey {
            request.setValue(idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        }
        return request
    }

    private func get<T: Decodable>(_ path: String, query: [URLQueryItem] = []) async throws -> T {
        let data = try await send(request(path: path, query: query))
        return try decode(data)
    }

    private func post<T: Decodable, B: Encodable>(
        _ path: String, body: B, idempotencyKey: String? = nil
    ) async throws -> T {
        var request = try request(path: path, method: "POST", idempotencyKey: idempotencyKey)
        request.httpBody = try JSONEncoder.lumora.encode(body)
        let data = try await send(request)
        return try decode(data)
    }

    private func patch<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T {
        var request = try request(path: path, method: "PATCH")
        request.httpBody = try JSONEncoder.lumora.encode(body)
        let data = try await send(request)
        return try decode(data)
    }

    private func send(_ request: URLRequest) async throws -> Data {
        do {
            let (data, response) = try await session.data(for: request)
            #if DEBUG
            UserDefaults.standard.set((response as? HTTPURLResponse)?.statusCode ?? 0, forKey: "lumora.netCode")
            #endif
            guard let http = response as? HTTPURLResponse else {
                throw APIError.transport("无效响应")
            }
            if http.statusCode == 401 { throw APIError.unauthorized }
            guard (200..<300).contains(http.statusCode) else {
                let message = (try? JSONDecoder().decode(ServerErrorBody.self, from: data))?.detail
                    ?? ""
                throw APIError.http(http.statusCode, message)
            }
            return data
        } catch let error as APIError {
            throw error
        } catch {
            #if DEBUG
            UserDefaults.standard.set((error as NSError).code, forKey: "lumora.netCode")
            #endif
            throw APIError.transport(error.localizedDescription)
        }
    }

    private func decode<T: Decodable>(_ data: Data) throws -> T {
        do {
            return try JSONDecoder.lumora.decode(T.self, from: data)
        } catch {
            throw APIError.decoding(error.localizedDescription)
        }
    }
}

private struct ServerErrorBody: Decodable {
    var error: String?
    var detail: String?
}

private struct GoalStatusBody: Encodable {
    var status: String
}

private struct DeviceAck: Decodable {
    var id: String
    var updated: Bool
}

extension JSONEncoder {
    static let lumora: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }()
}

extension JSONDecoder {
    static let lumora: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()
}
