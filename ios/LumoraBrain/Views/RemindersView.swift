import SwiftUI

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
