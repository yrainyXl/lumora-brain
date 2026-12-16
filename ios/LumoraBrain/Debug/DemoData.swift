#if DEBUG
import Foundation

/// Synthetic, invented data for screenshots and simulator checks only.
/// Used only in Debug builds launched with `-LumoraDemo YES`; never written to the server.
@MainActor
enum DemoData {
    static func applyIfRequested(sleep: SleepStore, reading: ReadingStore) {
        guard UserDefaults.standard.bool(forKey: "LumoraDemo") else { return }
        sleep.loadDemo(sleepSessions())
        reading.loadDemo(summary: readingSummary(), notes: bookNotes())
    }

    private static func sleepSessions(days: Int = 40) -> [SleepSession] {
        let calendar = Clock.calendar
        let tonight = SleepStats.currentNightDate
        // Bedtime offsets from 23:00 and durations in minutes; repeating, invented pattern.
        let bed = [16, 5, -12, 41, 25, 66, 3, 30, -8, 52]
        let length = [455, 434, 446, 0, 470, 408, 512, 428, 461, 395]
        var result: [SleepSession] = []
        for back in stride(from: days, through: 1, by: -1) {
            guard let night = calendar.date(byAdding: .day, value: -back, to: tonight),
                  let eleven = calendar.date(bySettingHour: 23, minute: 0, second: 0, of: night) else { continue }
            let index = back % bed.count
            if back % 13 == 5 { continue }                      // a night with no check-in
            let start = eleven.addingTimeInterval(TimeInterval(bed[index] * 60))
            let minutes = length[index]
            let wake = minutes > 0 ? start.addingTimeInterval(TimeInterval(minutes * 60)) : nil
            result.append(SleepSession(
                id: "demo_\(back)", sleepAt: Clock.iso(start), wakeAt: wake.map(Clock.iso),
                nightDate: SleepSession.nightDate(for: start), durationMin: minutes > 0 ? minutes : nil,
                status: minutes > 0 ? "completed" : "incomplete", sleepSource: "tap", wakeSource: wake == nil ? nil : "tap",
                revision: 1, createdAt: Clock.iso(start), updatedAt: Clock.iso(start)
            ))
        }
        return result
    }

    private static func readingSummary() -> ReadingSummary {
        let now = Date()
        let yesterday = now.addingTimeInterval(-86400)
        return ReadingSummary(
            syncedAt: Clock.iso(now.addingTimeInterval(-1800)),
            weekMinutes: [40, 0, 35, 50, 30, 45, 25],
            weekNewNotes: 9,
            books: [
                Book(id: "demo-slow", title: "慢下来的练习", author: "林间", progress: 62, chapter: "第 3 章",
                     noteCount: 12, highlightCount: 9, thoughtCount: 3, lastReadAt: Clock.iso(now),
                     todayMinutes: 25, totalMinutes: 400, isReading: true),
                Book(id: "demo-ear", title: "吉他手的耳朵", author: "K. 莫里斯", progress: 35, chapter: nil,
                     noteCount: 6, highlightCount: 6, thoughtCount: 1, lastReadAt: Clock.iso(yesterday),
                     todayMinutes: nil, totalMinutes: 180, isReading: false),
                Book(id: "demo-river", title: "城市与河流", author: "周遥", progress: 88, chapter: nil,
                     noteCount: 21, highlightCount: 18, thoughtCount: 5, lastReadAt: Clock.iso(now.addingTimeInterval(-5 * 86400)),
                     todayMinutes: nil, totalMinutes: 610, isReading: false),
                Book(id: "demo-log", title: "写给自己的工作日志", author: "唐一", progress: 100, chapter: nil,
                     noteCount: 4, highlightCount: 4, thoughtCount: 0, lastReadAt: Clock.iso(now.addingTimeInterval(-20 * 86400)),
                     todayMinutes: nil, totalMinutes: 240, isReading: false),
            ]
        )
    }

    private static func bookNotes() -> [String: [BookNote]] {
        let now = Date()
        func day(_ back: Double) -> String { Clock.iso(now.addingTimeInterval(-back * 86400)) }
        return [
            "demo-slow": [
                BookNote(id: "n1", bookId: "demo-slow", chapter: "第 3 章 · 小步开始",
                         highlight: "把一件事拆到小得不可能失败，再开始。",
                         thought: "吉他也可以这样，每天 10 分钟就算数。", createdAt: day(0)),
                BookNote(id: "n2", bookId: "demo-slow", chapter: "第 3 章 · 小步开始",
                         highlight: "注意力像肌肉，休息也是训练的一部分。", thought: nil, createdAt: day(1)),
                BookNote(id: "n3", bookId: "demo-slow", chapter: "第 2 章 · 记下来",
                         highlight: "记录不是为了回顾得多完整，而是让明天的自己少猜一次。",
                         thought: "这就是我写日志的原因。", createdAt: day(3)),
            ],
        ]
    }
}
#endif
