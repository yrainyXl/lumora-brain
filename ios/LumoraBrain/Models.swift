import Foundation

// MARK: - Read models (server uses snake_case; decoder converts)

struct RecordItem: Codable, Identifiable, Hashable {
    let id: String
    var title: String
    var content: String
    var createdAt: String
    var updatedAt: String
    var occurredAt: String?
    var source: String
    var tags: [String]
    var goalId: String?
    var revision: Int
    var aiSummary: String?

    var displayDate: String { Dates.relative(occurredAt ?? createdAt) }
    var preview: String { content.replacingOccurrences(of: "\n", with: " ") }
}

struct Goal: Codable, Identifiable, Hashable {
    let id: String
    var type: String
    var title: String
    var background: String
    var status: String
    var nextAction: String
    var reviewCycleDays: Int?
    var lastReviewedAt: String?
    var lastProgressAt: String?
    var targetDate: String?
    var createdAt: String
    var updatedAt: String
    var daysSinceProgress: Int?
    var recordCount: Int
    var pendingReminders: Int
    var records: [RecordItem]?
    var updates: [GoalUpdate]?

    var typeLabel: String {
        switch type {
        case "long": return "长期目标"
        case "short": return "短期目标"
        default: return "实践项目"
        }
    }

    var statusLabel: String {
        switch status {
        case "active": return "进行中"
        case "paused": return "已暂停"
        case "completed": return "已完成"
        case "abandoned": return "已放弃"
        default: return status
        }
    }

    var progressLine: String {
        if let days = daysSinceProgress {
            return days == 0 ? "今天有进展" : "\(days) 天没有进展"
        }
        return ""
    }
}

struct GoalUpdate: Codable, Identifiable, Hashable {
    let id: Int
    var goalId: String
    var kind: String
    var note: String
    var recordId: String?
    var createdAt: String
}

struct Recurrence: Codable, Hashable {
    var freq: String
    var interval: Int
    var weekdays: [Int]
    var time: String

    static let none: Recurrence? = nil
}

struct Reminder: Codable, Identifiable, Hashable {
    let id: String
    var kind: String
    var title: String
    var body: String
    var reason: String
    var sourceIds: [String]
    var priority: String
    var status: String
    var dueAt: String?
    var recurrence: Recurrence?
    var snoozeUntil: String?
    var goalId: String?
    var requiresConfirmation: Bool
    var feedback: String?
    var pushState: String
    var createdAt: String
    var updatedAt: String
    var resolvedAt: String?
    var isDue: Bool?

    var isComplete: Bool { status == "done" }

    var kindLabel: String {
        switch kind {
        case "ai": return "AI 推荐"
        case "rule": return "系统提醒"
        case "review": return "复盘"
        default: return "提醒"
        }
    }

    var dueLabel: String {
        guard let dueAt else { return "随时" }
        return Dates.relative(dueAt)
    }
}

struct SearchHit: Decodable, Hashable {
    var record: RecordItem
    var snippet: String
}

struct SearchResponse: Decodable {
    var query: String
    var count: Int
    var items: [SearchHit]
}

struct ServerMeta: Decodable {
    struct AIMeta: Decodable {
        var enabled: Bool
        var model: String?
    }

    struct MCPMeta: Decodable {
        var readWrite: String
        var readOnly: String
    }

    var name: String
    var version: String
    var timezone: String
    var apnsEnabled: Bool
    var ai: AIMeta
    var mcp: MCPMeta
}

struct WhoAmI: Decodable {
    var label: String
    var scopes: [String]
}

// MARK: - Write bodies (encoder converts to snake_case)

struct RecordCreateBody: Encodable {
    var content: String
    var title: String?
    var tags: [String]
    var goalId: String?
}

struct RecordUpdateBody: Encodable {
    var content: String
}

struct GoalCreateBody: Encodable {
    var type: String
    var title: String
    var background: String
    var nextAction: String
    var reviewCycleDays: Int?
}

struct GoalProgressBody: Encodable {
    var note: String
}

struct ReminderCreateBody: Encodable {
    var title: String
    var body: String
    var dueAt: String?
    var priority: String
    var recurrence: Recurrence?
}

struct ReminderActionBody: Encodable {
    var action: String
    var snoozeUntil: String?
}

struct DeviceBody: Encodable {
    var token: String
    var environment: String
    var platform: String
}

struct EmptyBody: Encodable {}
