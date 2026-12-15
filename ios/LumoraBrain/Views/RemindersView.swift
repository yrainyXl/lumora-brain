import SwiftUI

struct RemindersView: View {
    @EnvironmentObject private var model: AppModel
    var write: () -> Void
    @State private var detail: Reminder?
    @State private var create = false

    var body: some View {
        NavigationStack {
            List {
                if !model.isConfigured {
                    Text("在记录页的设置中连接服务器。")
                } else if model.syncIssue != nil && model.todayItems.isEmpty {
                    Text("暂时无法确认今天的提醒").foregroundStyle(.secondary)
                } else if model.todayItems.isEmpty {
                    if model.isLoading || model.checkingReminders {
                        ProgressView("正在更新提醒")
                    } else {
                        ContentUnavailableView("今天暂无安排", systemImage: "calendar")
                            .listRowBackground(Color.clear)
                    }
                } else {
                    DaySummary(total: model.todayItems.count, done: model.todayItems.filter(\.isComplete).count)
                        .listRowBackground(Color.clear)
                        .listRowInsets(EdgeInsets(top: 0, leading: 0, bottom: 14, trailing: 0))
                    ForEach(model.todayItems) { reminder in
                        Button { detail = reminder } label: {
                            ReminderRow(reminder: reminder)
                        }
                        .buttonStyle(.plain)
                    }
                    Button(action: write) {
                        Label("去记录", systemImage: "square.and.pencil")
                    }
                }
                if model.syncIssue != nil {
                    Text(model.syncIssue ?? "").font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("提醒")
            .refreshable { await model.refreshPending() }
            .task {
                if let item = model.deepLinkReminder {
                    detail = item
                    model.clearDeepLink()
                }
                await model.refreshPending()
            }
            .toolbar {
                if model.isConfigured {
                    Button { create = true } label: { Image(systemName: "plus") }
                        .accessibilityLabel("新建提醒")
                }
            }
            .sheet(item: $detail) { item in
                ReminderDetailView(reminder: model.todayItems.first { $0.id == item.id } ?? item, write: write)
            }
            .sheet(isPresented: $create) { ReminderEditorView() }
        }
    }
}

private struct DaySummary: View {
    let total: Int
    let done: Int
    private var full: Bool { total > 0 && done == total }

    var body: some View {
        HStack(spacing: 18) {
            ZStack {
                Circle().stroke(Color.secondary.opacity(0.15), lineWidth: 6)
                Circle()
                    .trim(from: 0, to: CGFloat(done) / CGFloat(max(1, total)))
                    .stroke(.teal, style: StrokeStyle(lineWidth: 6, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(.easeInOut, value: done)
                if full {
                    Image(systemName: "checkmark").font(.title2.bold()).foregroundStyle(.teal)
                } else {
                    Text("\(done)/\(total)").font(.subheadline.bold()).monospacedDigit()
                        .minimumScaleFactor(0.6).padding(4)
                }
            }
            .frame(width: 58, height: 58)
            .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 5) {
                Text(full ? "今天的安排已完成" : "今天还剩 \(total - done) 项")
                    .font(.title3.bold())
                Text("已完成 \(done) 项，共 \(total) 项")
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(.horizontal, 5)
        .padding(.vertical, 6)
        .accessibilityElement(children: .combine)
    }
}

struct ReminderRow: View {
    let reminder: Reminder

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: reminder.isComplete ? "checkmark.circle.fill" : "circle")
                .font(.title3)
                .foregroundStyle(reminder.isComplete ? Color.teal : Color.secondary.opacity(0.5))
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 6) {
                Text(reminder.title).font(.headline).multilineTextAlignment(.leading)
                    .foregroundStyle(reminder.isComplete ? Color.secondary : Color.primary)
                if reminder.isComplete {
                    Text(completionText).font(.caption.weight(.medium)).foregroundStyle(.teal)
                } else if reminder.kind == "manual" {
                    Text(reminder.dueLabel).font(.caption).foregroundStyle(.secondary)
                } else if !reminder.body.isEmpty && reminder.body != reminder.title {
                    Text(reminder.body).font(.subheadline).foregroundStyle(.secondary)
                        .multilineTextAlignment(.leading).lineLimit(3)
                }
            }
            Spacer(minLength: 0)
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
        }
        .padding(.vertical, 7)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }

    private var completionText: String {
        guard let date = Dates.parse(reminder.resolvedAt) else { return "已完成" }
        let formatter = DateFormatter()
        formatter.timeZone = TimeZone(identifier: "Asia/Shanghai")
        formatter.dateFormat = "HH:mm"
        return "已完成 · " + formatter.string(from: date)
    }
}

struct ReminderDetailView: View {
    let reminder: Reminder
    var write: () -> Void
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var sources: [RecordItem] = []

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text(reminder.title)
                        .font(.title3.weight(.semibold))
                    if !reminder.body.isEmpty {
                        Text(reminder.body)
                    }
                    if !reminder.reason.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("推荐原因").font(.caption).foregroundStyle(.secondary)
                            Text(reminder.reason)
                        }
                    }
                    HStack {
                        Text(reminder.isComplete ? "已完成" : reminder.kindLabel)
                        Spacer()
                        if reminder.isComplete { Text(Dates.short(reminder.resolvedAt)) }
                        else if reminder.kind == "manual" { Text(reminder.dueLabel) }
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }

                if !reminder.sourceIds.isEmpty {
                    Section("关联记录") {
                        if sources.isEmpty {
                            Text("加载中…").foregroundStyle(.secondary)
                        } else {
                            ForEach(sources) { record in
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(record.title).font(.subheadline.weight(.medium))
                                    Text(record.preview)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(3)
                                }
                            }
                        }
                    }
                }

                if !reminder.isComplete {
                  Section {
                    Button { dismiss(); write() } label: {
                        Label("去记录", systemImage: "square.and.pencil")
                    }
                    if reminder.goalId == nil && reminder.kind == "manual" {
                        Button("完成") { Task { await model.act(reminder, action: "done"); dismiss() } }
                        Button("稍后提醒") {
                            Task {
                                await model.act(reminder, action: "snooze", snoozeUntil: Date().addingTimeInterval(3600))
                                dismiss()
                            }
                        }
                    }
                }
            }
            }
            .navigationTitle("提醒详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("关闭") { dismiss() }
                }
            }
            .task(id: reminder.sourceIds) {
                sources = await model.loadRecords(ids: reminder.sourceIds)
            }
        }
    }
}

struct ReminderEditorView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var title = ""
    @State private var bodyText = ""
    @State private var hasDueDate = true
    @State private var dueDate = Date().addingTimeInterval(3600)
    @State private var frequency = "none"
    @State private var reminderTime = Date()
    @State private var saving = false

    private let frequencies = [("none", "不重复"), ("daily", "每天"), ("weekly", "每周"), ("monthly", "每月")]

    var body: some View {
        NavigationStack {
            Form {
                Section("内容") {
                    TextField("提醒标题", text: $title)
                    TextField("补充说明（可选）", text: $bodyText, axis: .vertical)
                        .lineLimit(2...4)
                }
                Section("时间") {
                    Toggle("指定日期", isOn: $hasDueDate)
                    if hasDueDate {
                        DatePicker("日期", selection: $dueDate)
                    }
                    Picker("重复", selection: $frequency) {
                        ForEach(frequencies, id: \.0) { item in
                            Text(item.1).tag(item.0)
                        }
                    }
                    if frequency != "none" {
                        DatePicker(
                            "提醒时间",
                            selection: $reminderTime,
                            displayedComponents: .hourAndMinute
                        )
                    }
                }
            }
            .navigationTitle("新建提醒")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "保存中…" : "保存") {
                        Task { await save() }
                    }
                    .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty || saving)
                }
            }
        }
    }

    private func save() async {
        saving = true
        let recurrence = frequency == "none" ? nil : Recurrence(
            freq: frequency,
            interval: 1,
            weekdays: [],
            time: Self.timeString(reminderTime)
        )
        let ok = await model.createReminder(
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            body: bodyText.trimmingCharacters(in: .whitespacesAndNewlines),
            dueAt: hasDueDate ? dueDate : nil,
            recurrence: recurrence
        )
        saving = false
        if ok { dismiss() }
    }

    private static func timeString(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }
}
