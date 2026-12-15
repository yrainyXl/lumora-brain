import Foundation
import UIKit
import UserNotifications

@MainActor
final class AppModel: ObservableObject {
    enum CaptureState: Equatable {
        case idle
        case sending
        case saved
        case failed(String)
    }

    @Published var records: [RecordItem] = []
    @Published var goals: [Goal] = []
    @Published var reminders: [Reminder] = []
    @Published var resolvedReminders: [Reminder] = []

    @Published var isLoading = false
    @Published var errorMessage: String?
    @Published var sessionExpired = false

    @Published var captureText = DraftStore.text
    @Published var captureState: CaptureState = .idle

    @Published var serverURL = AppSettings.serverURL
    @Published var token = KeychainStore.loadToken() ?? ""
    @Published var connectionMessage: String?

    @Published var notificationStatus: UNAuthorizationStatus = .notDetermined
    @Published var deviceToken: String?

    /// Set when a push notification is tapped; the UI opens this reminder.
    @Published var deepLinkReminder: Reminder?

    let notifications = NotificationManager.shared

    init() {
        #if DEBUG
        importLocalSetup()
        #endif
        NotificationCenter.default.addObserver(
            forName: .lumoraAPNSToken, object: nil, queue: .main
        ) { [weak self] note in
            guard let hex = note.object as? String else { return }
            Task { await self?.handleDeviceToken(hex) }
        }
        NotificationCenter.default.addObserver(
            forName: .lumoraAPNSError, object: nil, queue: .main
        ) { [weak self] note in
            guard let message = note.object as? String else { return }
            Task { @MainActor in self?.errorMessage = "推送注册失败：\(message)" }
        }
        NotificationCenter.default.addObserver(
            forName: .lumoraOpenReminder, object: nil, queue: .main
        ) { [weak self] note in
            guard let id = note.object as? String else { return }
            Task { await self?.openReminder(id: id) }
        }
    }

    #if DEBUG
    private func importLocalSetup() {
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("lumora-once")
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        do {
            let value = try String(contentsOf: file, encoding: .utf8)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            try FileManager.default.removeItem(at: file)
            guard value.count >= 20, !value.contains("\n"),
                  saveSettings(url: "https://brain.example.com", token: value) else {
                errorMessage = "连接配置未保存，请解锁手机后重试。"
                return
            }
        } catch {
            errorMessage = "未能完成本机配置导入。"
        }
    }
    #endif

    var isConfigured: Bool {
        AppSettings.normalizedURL(serverURL) != nil && !token.isEmpty
    }

    var notificationStatusLabel: String {
        notifications.statusLabel
    }

    private func makeClient() throws -> APIClient {
        guard let url = AppSettings.normalizedURL(serverURL), !token.isEmpty else {
            throw APIError.notConfigured
        }
        return APIClient(baseURL: url, token: token)
    }

    // MARK: - Sync

    private var loadedDay = ""
    var todayItems: [Reminder] {
        guard loadedDay == Dates.day(Date()) else { return [] }
        return reminders
    }
    var dueItems: [Reminder] { todayItems.filter { !$0.isComplete } }

    @Published var syncIssue: String?
    @Published var checkingReminders = false
    private var refreshID = UUID()

    func refreshPending() async {
        guard isConfigured else { return }
        let id = UUID()
        refreshID = id
        checkingReminders = true
        defer { if refreshID == id { checkingReminders = false } }
        do {
            let items = try await makeClient().listReminders(status: "pending")
            guard refreshID == id, isConfigured else { return }
            loadedDay = Dates.day(Date())
            reminders = items
            syncIssue = nil
        } catch {
            if refreshID == id && !Task.isCancelled {
                syncIssue = "提醒未更新，请下拉重试。"
                if case APIError.unauthorized = error { handle(error) }
            }
        }
    }

    func bootstrap() async {
        #if DEBUG
        UserDefaults.standard.set(isConfigured ? "configured" : "missing", forKey: "lumora.syncStage")
        #endif
        await notifications.refreshStatus()
        notificationStatus = notifications.authorizationStatus
        guard isConfigured else { return }
        await refreshAll()

        if let pending = NotificationRouter.consumePending() {
            await openReminder(id: pending)
        }
    }

    /// Opens the reminder referenced by a tapped notification (cold or warm start).
    func openReminder(id: String) async {
        guard isConfigured else { return }
        do {
            let reminder = try await makeClient().reminder(id: id)
            deepLinkReminder = reminder
            NotificationRouter.clearPending()
        } catch {
            handle(error)
        }
    }

    func clearDeepLink() {
        deepLinkReminder = nil
    }

    func refreshAll() async {
        guard isConfigured else { return }
        #if DEBUG
        UserDefaults.standard.set("requesting", forKey: "lumora.syncStage")
        #endif
        isLoading = true
        errorMessage = nil
        do {
            let client = try makeClient()
            async let pending: Void = refreshPending()
            goals = try await client.listGoals()
            await pending
            #if DEBUG
            UserDefaults.standard.set("success", forKey: "lumora.syncStage")
            #endif
            sessionExpired = false
        } catch {
            #if DEBUG
            UserDefaults.standard.set("failed", forKey: "lumora.syncStage")
            #endif
            handle(error)
        }
        isLoading = false
    }

    func refreshRecords() async {
        guard isConfigured else { return }
        do {
            records = try await makeClient().listRecords()
        } catch {
            handle(error)
        }
    }

    func search(_ query: String) async {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            await refreshRecords()
            return
        }
        do {
            let hits = try await makeClient().searchRecords(text)
            records = hits.map(\.record)
        } catch {
            handle(error)
        }
    }

    func delete(_ record: RecordItem) async {
        do {
            try await makeClient().deleteRecord(id: record.id)
            records.removeAll { $0.id == record.id }
        } catch {
            handle(error)
        }
    }

    func loadResolvedReminders() async {
        guard isConfigured else { return }
        do {
            resolvedReminders = try await makeClient().listReminders(status: "resolved")
        } catch {
            handle(error)
        }
    }

    // MARK: - Capture

    func sendCapture() async {
        guard captureState != .sending else { return }
        let text = captureText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        guard isConfigured else {
            captureState = .failed("请先在设置中配置服务器与令牌")
            DraftStore.save(text: captureText, requestID: DraftStore.requestID)
            return
        }
        captureState = .sending
        do {
            let record = try await makeClient().createRecord(
                content: text, requestID: DraftStore.requestID
            )
            records.insert(record, at: 0)
            captureText = ""
            DraftStore.clear()
            captureState = .saved
            Task {
                await refreshPending()
                // A background classification may finish after the save response.
                try? await Task.sleep(for: .seconds(4))
                guard isConfigured else { return }
                await refreshPending()
            }
        } catch {
            DraftStore.save(text: captureText, requestID: DraftStore.requestID)
            captureState = .failed(message(for: error))
            handle(error)
        }
    }

    func retryCapture() async {
        await sendCapture()
    }

    func updateDraft(_ text: String) {
        captureState = .idle
        captureText = text
        DraftStore.save(text: text, requestID: DraftStore.requestID)
    }

    /// Client for the feature stores (sleep, reading); nil when not configured.
    func featureClient() -> APIClient? {
        try? makeClient()
    }

    /// Saves a voice transcript as a normal record through the existing POST /api/v1/records.
    /// If it cannot be sent, the text is kept in the capture draft so nothing is lost.
    @discardableResult
    func saveVoiceRecord(_ transcript: String) async -> Bool {
        let text = transcript.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return false }
        do {
            let record = try await makeClient().createRecord(content: text, requestID: UUID())
            records.insert(record, at: 0)
            Task {
                await refreshPending()
                try? await Task.sleep(for: .seconds(4))
                guard isConfigured else { return }
                await refreshPending()
            }
            return true
        } catch {
            let joined = captureText.isEmpty ? text : captureText + "\n" + text
            updateDraft(joined)
            captureState = .failed(isConfigured ? "语音未发送，已放进草稿" : "未连接服务器，语音已放进草稿")
            return false
        }
    }

    /// Full-text search used by the chat page until a chat endpoint exists.
    func searchHits(_ query: String) async -> [SearchHit] {
        do {
            return try await makeClient().searchRecords(query, limit: 5)
        } catch {
            return []
        }
    }

    // MARK: - Goals

    func createGoal(
        type: String, title: String, background: String, nextAction: String, reviewCycleDays: Int?
    ) async -> Bool {
        do {
            _ = try await makeClient().createGoal(
                type: type, title: title, background: background,
                nextAction: nextAction, reviewCycleDays: reviewCycleDays
            )
            goals = try await makeClient().listGoals()
            return true
        } catch {
            handle(error)
            return false
        }
    }

    func addProgress(goalID: String, note: String) async -> Bool {
        do {
            _ = try await makeClient().addGoalProgress(id: goalID, note: note)
            goals = try await makeClient().listGoals()
            return true
        } catch {
            handle(error)
            return false
        }
    }

    func markReviewed(goalID: String) async {
        do {
            _ = try await makeClient().markGoalReviewed(id: goalID)
            goals = try await makeClient().listGoals()
        } catch {
            handle(error)
        }
    }

    func setGoalStatus(goalID: String, status: String) async {
        do {
            _ = try await makeClient().updateGoalStatus(id: goalID, status: status)
            goals = try await makeClient().listGoals()
        } catch {
            handle(error)
        }
    }

    func goalDetail(_ goalID: String) async -> Goal? {
        do {
            return try await makeClient().goal(id: goalID)
        } catch {
            handle(error)
            return nil
        }
    }

    // MARK: - Reminders

    func createReminder(
        title: String, body: String, dueAt: Date?, recurrence: Recurrence?
    ) async -> Bool {
        do {
            _ = try await makeClient().createReminder(
                title: title, body: body, dueAt: dueAt, recurrence: recurrence
            )
            await refreshPending()
            return true
        } catch {
            handle(error)
            return false
        }
    }

    func act(_ reminder: Reminder, action: String, snoozeUntil: Date? = nil) async {
        do {
            _ = try await makeClient().act(
                on: reminder.id, action: action, snoozeUntil: snoozeUntil
            )
            await refreshPending()
        } catch {
            handle(error)
        }
    }

    func loadRecords(ids: [String]) async -> [RecordItem] {
        guard !ids.isEmpty else { return [] }
        do {
            let client = try makeClient()
            var found: [RecordItem] = []
            for id in ids {
                if let record = try? await client.record(id: id) {
                    found.append(record)
                }
            }
            return found
        } catch {
            handle(error)
            return []
        }
    }

    // MARK: - Settings / auth

    func saveSettings(url: String, token newToken: String) -> Bool {
        guard let normalized = AppSettings.normalizedURL(url) else {
            connectionMessage = "请输入有效地址，例如 https://brain.example.com"
            return false
        }
        let trimmed = newToken.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, KeychainStore.saveToken(trimmed) else {
            connectionMessage = "无法写入钥匙串，请解锁手机后重试。"
            return false
        }
        AppSettings.serverURL = normalized.absoluteString
        serverURL = normalized.absoluteString
        token = trimmed
        return true
    }

    func testConnection() async -> String {
        guard let url = AppSettings.normalizedURL(serverURL) else {
            return "地址格式不正确"
        }
        let client = APIClient(baseURL: url, token: token.isEmpty ? nil : token)
        do {
            guard try await client.health() else { return "服务未就绪" }
            let meta = try await client.meta()
            let me = try await client.whoAmI()
            return "连接成功：\(meta.name) v\(meta.version)，\(me.label) 权限"
        } catch {
            return message(for: error)
        }
    }

    func logout() async {
        if let deviceToken, !deviceToken.isEmpty, isConfigured {
            try? await makeClient().revokeDevice(token: deviceToken)
        }
        KeychainStore.deleteToken()
        token = ""
        records = []
        goals = []
        refreshID = UUID()
        checkingReminders = false
        syncIssue = nil
        reminders = []
        resolvedReminders = []
        sessionExpired = false
    }

    // MARK: - Notifications

    func requestNotifications() async {
        let status = await notifications.requestAuthorization()
        notificationStatus = status
    }

    func registerDeviceIfPossible() async {
        guard let deviceToken, !deviceToken.isEmpty, isConfigured else { return }
        do {
            try await makeClient().registerDevice(token: deviceToken, environment: environment)
        } catch {
            // Non-fatal: in-app reminders still work without push.
        }
    }

    private func handleDeviceToken(_ hex: String) async {
        deviceToken = hex

    }

    private var environment: String {
        #if DEBUG
        return "sandbox"
        #else
        return "production"
        #endif
    }

    // MARK: - Errors

    private func handle(_ error: Error) {
        if case APIError.unauthorized = error {
            sessionExpired = true
        }
        errorMessage = message(for: error)
    }

    private func message(for error: Error) -> String {
        if let localized = error as? LocalizedError, let description = localized.errorDescription {
            return description
        }
        return error.localizedDescription
    }
}
