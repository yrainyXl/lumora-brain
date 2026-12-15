import SwiftUI

struct GoalsView: View {
    @EnvironmentObject private var model: AppModel
    @State private var showEditor = false

    var body: some View {
        NavigationStack {
            List {
                if model.goals.isEmpty {
                    EmptyStateView(
                        icon: "target",
                        title: "还没有目标",
                        subtitle: "从一个长期方向或一个短期实践开始。"
                    )
                }
                ForEach(["long", "short", "project"], id: \.self) { type in
                    let items = model.goals.filter { $0.type == type }
                    if !items.isEmpty {
                        Section(sectionTitle(type)) {
                            ForEach(items) { goal in
                                NavigationLink(value: goal.id) {
                                    GoalRow(goal: goal)
                                }
                            }
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("目标")
            .navigationDestination(for: String.self) { goalID in
                GoalDetailView(goalID: goalID)
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showEditor = true
                    } label: {
                        Image(systemName: "plus")
                    }
                    .accessibilityLabel("新建目标")
                }
            }
            .refreshable { await model.refreshAll() }
            .sheet(isPresented: $showEditor) {
                GoalEditorView()
            }
        }
    }

    private func sectionTitle(_ type: String) -> String {
        switch type {
        case "long": return "长期目标"
        case "short": return "短期目标"
        default: return "实践项目"
        }
    }
}

struct GoalRow: View {
    let goal: Goal

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(goal.title)
                    .font(.headline)
                Spacer()
                Text(goal.statusLabel)
                    .font(.caption2)
                    .foregroundStyle(goal.status == "active" ? .green : .secondary)
            }
            if !goal.nextAction.isEmpty {
                Text("下一步：\(goal.nextAction)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            HStack(spacing: 10) {
                if !goal.progressLine.isEmpty {
                    Text(goal.progressLine)
                        .font(.caption2)
                        .foregroundStyle((goal.daysSinceProgress ?? 0) >= 14 ? .orange : .secondary)
                }
                if goal.recordCount > 0 {
                    Text("\(goal.recordCount) 条关联记录")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 4)
    }
}

struct GoalDetailView: View {
    let goalID: String
    @EnvironmentObject private var model: AppModel
    @State private var goal: Goal?

    var body: some View {
        Group {
            if let goal {
                List {
                    Section {
                        Text(goal.title).font(.title3.weight(.semibold))
                        HStack {
                            Text(goal.typeLabel)
                            Spacer()
                            Menu {
                                ForEach(
                                    [("active", "进行中"), ("paused", "暂停"), ("completed", "完成"), ("abandoned", "放弃")],
                                    id: \.0
                                ) { item in
                                    Button(item.1) {
                                        Task {
                                            await model.setGoalStatus(goalID: goal.id, status: item.0)
                                            self.goal = await model.goalDetail(goal.id)
                                        }
                                    }
                                }
                            } label: {
                                Text(goal.statusLabel)
                                    .font(.caption)
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 4)
                                    .background(Color.accentColor.opacity(0.12))
                                    .clipShape(Capsule())
                            }
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        if let days = goal.daysSinceProgress {
                            Text(days == 0 ? "今天有进展" : "\(days) 天没有进展")
                                .font(.caption)
                                .foregroundStyle(days >= 14 ? .orange : .secondary)
                        }
                    }

                    if !goal.background.isEmpty {
                        Section("背景与目的") {
                            Text(goal.background)
                        }
                    }

                    if !goal.nextAction.isEmpty {
                        Section("下一步行动") {
                            Text(goal.nextAction)
                        }
                    }

                    if let records = goal.records, !records.isEmpty {
                        Section("关联记录") {
                            ForEach(records) { record in
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(record.title).font(.subheadline.weight(.medium))
                                    Text(record.preview)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(2)
                                }
                            }
                        }
                    }

                    if let updates = goal.updates, !updates.isEmpty {
                        Section("历史进展") {
                            ForEach(updates) { update in
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(update.note)
                                        .font(.subheadline)
                                    Text(Dates.short(update.createdAt))
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                    }

                    Section {
                        Button {
                            Task {
                                await model.markReviewed(goalID: goal.id)
                                self.goal = await model.goalDetail(goal.id)
                            }
                        } label: {
                            Label("标记为已回顾", systemImage: "checkmark.seal")
                        }
                    }
                }
                .listStyle(.insetGrouped)
                .navigationTitle("目标详情")
                .navigationBarTitleDisplayMode(.inline)
            } else {
                ProgressView()
            }
        }
        .task { goal = await model.goalDetail(goalID) }
    }

}

struct GoalEditorView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var type = "short"
    @State private var title = ""
    @State private var background = ""
    @State private var nextAction = ""
    @State private var hasReviewCycle = true
    @State private var reviewCycleDays = 7
    @State private var saving = false

    var body: some View {
        NavigationStack {
            Form {
                Section("类型") {
                    Picker("类型", selection: $type) {
                        Text("长期目标").tag("long")
                        Text("短期目标").tag("short")
                        Text("实践项目").tag("project")
                    }
                    .pickerStyle(.segmented)
                }
                Section("内容") {
                    TextField("目标标题", text: $title)
                    TextField("背景与目的", text: $background, axis: .vertical)
                        .lineLimit(2...5)
                    TextField("下一步行动", text: $nextAction)
                }
                Section("回顾") {
                    Toggle("设置回顾周期", isOn: $hasReviewCycle)
                    if hasReviewCycle {
                        Stepper("每 \(reviewCycleDays) 天", value: $reviewCycleDays, in: 1...90)
                    }
                }
            }
            .navigationTitle("新建目标")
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
        let ok = await model.createGoal(
            type: type,
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            background: background.trimmingCharacters(in: .whitespacesAndNewlines),
            nextAction: nextAction.trimmingCharacters(in: .whitespacesAndNewlines),
            reviewCycleDays: hasReviewCycle ? reviewCycleDays : nil
        )
        saving = false
        if ok { dismiss() }
    }
}
