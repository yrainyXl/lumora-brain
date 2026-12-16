import SwiftUI

/// 今天：记一笔 + 今日提醒。
struct TodayView: View {
    @EnvironmentObject private var model: AppModel
    var openSettings: () -> Void
    @State private var detail: Reminder?
    @State private var create = false
    @FocusState private var composerFocused: Bool

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(Clock.format(Date(), "M月d日 EEEE"))
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 4)
                        .padding(.top, -8)

                    CaptureComposer(minHeight: 96)
                        .lumoraCard()

                    reminderCard
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 24)
            }
            .background(Palette.page)
            .navigationTitle("今天")
            .refreshable { await model.refreshPending() }
            .toolbar {
                if model.isConfigured {
                    Button { create = true } label: { Image(systemName: "plus") }
                        .accessibilityLabel("新建提醒")
                }
            }
            .task {
                if let item = model.deepLinkReminder {
                    detail = item
                    model.clearDeepLink()
                }
                await model.refreshPending()
            }
            .onChange(of: model.deepLinkReminder?.id) { _, value in
                guard value != nil, let item = model.deepLinkReminder else { return }
                detail = item
                model.clearDeepLink()
            }
            .sheet(item: $detail) { item in
                ReminderDetailView(
                    reminder: model.todayItems.first { $0.id == item.id } ?? item,
                    write: { detail = nil }
                )
            }
            .sheet(isPresented: $create) { ReminderEditorView() }
        }
    }

    // MARK: Reminders

    @ViewBuilder
    private var reminderCard: some View {
        let items = model.todayItems
        let done = items.filter(\.isComplete).count
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("今日提醒").font(.headline)
                Spacer()
                if !items.isEmpty {
                    Text("\(done) / \(items.count)")
                        .font(.subheadline.weight(.semibold)).monospacedDigit()
                        .foregroundStyle(.secondary)
                }
            }

            if !items.isEmpty {
                HStack(spacing: 10) {
                    ProgressBar(value: Double(done) / Double(max(1, items.count)))
                    Text(done == items.count ? "全部完成" : "还剩 \(items.count - done) 项")
                        .font(.caption).foregroundStyle(done == items.count ? Palette.doneInk : .secondary)
                        .fixedSize()
                }
            }

            if !model.isConfigured {
                notice("还没有连接服务器", action: "去设置", perform: openSettings)
            } else if model.syncIssue != nil && items.isEmpty {
                notice("暂时无法确认今天的提醒，请下拉重试")
            } else if items.isEmpty {
                if model.isLoading || model.checkingReminders {
                    ProgressView("正在更新提醒").frame(maxWidth: .infinity).padding(.vertical, 12)
                } else {
                    notice("今天暂无安排")
                }
            } else {
                VStack(spacing: 8) {
                    ForEach(items) { reminder in
                        TodayReminderRow(
                            reminder: reminder,
                            canComplete: canComplete(reminder),
                            complete: { Task { await model.act(reminder, action: "done") } },
                            open: { detail = reminder }
                        )
                    }
                }
                if done == items.count {
                    Label("今天的安排都完成了", systemImage: "sparkles")
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Palette.doneInk)
                        .frame(maxWidth: .infinity)
                        .padding(.top, 2)
                }
            }

            if let issue = model.syncIssue, !items.isEmpty {
                Text(issue).font(.footnote).foregroundStyle(.secondary)
            }
        }
        .lumoraCard()
    }

    /// Same rule as the detail sheet: only plain manual reminders are completed by tapping;
    /// plan items are completed by the server from evidence in records.
    private func canComplete(_ reminder: Reminder) -> Bool {
        !reminder.isComplete && reminder.goalId == nil && reminder.kind == "manual"
    }

    private func notice(_ text: String, action: String? = nil, perform: (() -> Void)? = nil) -> some View {
        HStack {
            Text(text).font(.subheadline).foregroundStyle(.secondary)
            Spacer()
            if let action, let perform {
                Button(action, action: perform).font(.subheadline.weight(.medium))
            }
        }
        .padding(.vertical, 6)
    }
}

struct ProgressBar: View {
    var value: Double
    var body: some View {
        GeometryReader { proxy in
            ZStack(alignment: .leading) {
                Capsule().fill(Palette.track)
                Capsule().fill(Palette.done)
                    .frame(width: max(0, min(1, value)) * proxy.size.width)
                    .animation(.easeInOut(duration: 0.4), value: value)
            }
        }
        .frame(height: 6)
    }
}

/// A completed row turns green from left to right, gets a check, and its title turns green (no strikethrough).
struct TodayReminderRow: View {
    let reminder: Reminder
    let canComplete: Bool
    let complete: () -> Void
    let open: () -> Void
    @State private var sweep: CGFloat = 0

    private var done: Bool { reminder.isComplete }

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            Button(action: { if canComplete { complete() } else { open() } }) {
                ZStack {
                    Circle()
                        .strokeBorder(done ? Color.clear : Color.secondary.opacity(0.45), lineWidth: 1.6)
                    if done {
                        Circle().fill(Palette.done)
                        Image(systemName: "checkmark").font(.system(size: 12, weight: .bold)).foregroundStyle(.white)
                    }
                }
                .frame(width: 24, height: 24)
                .contentShape(Rectangle().inset(by: -10))
            }
            .buttonStyle(.plain)
            .accessibilityLabel(done ? "已完成" : (canComplete ? "标记完成" : "查看详情"))

            Button(action: open) {
                HStack {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(reminder.title)
                            .font(.body.weight(done ? .medium : .regular))
                            .foregroundStyle(done ? Palette.doneInk : Color.primary)
                            .multilineTextAlignment(.leading)
                        Text(subtitle)
                            .font(.caption)
                            .foregroundStyle(done ? Palette.doneInk.opacity(0.85) : .secondary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 8)
                    if isOverdue {
                        Text("已过时间")
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 8).padding(.vertical, 3)
                            .background(Palette.warnBg, in: Capsule())
                            .foregroundStyle(Palette.warn)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 11)
        .background(alignment: .leading) {
            GeometryReader { proxy in
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(Palette.doneBg)
                    .frame(width: proxy.size.width * sweep)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .onAppear { sweep = done ? 1 : 0 }
        .onChange(of: done) { _, value in
            withAnimation(.easeOut(duration: 0.45)) { sweep = value ? 1 : 0 }
        }
        .accessibilityElement(children: .combine)
    }

    private var subtitle: String {
        if done {
            guard let date = Dates.parse(reminder.resolvedAt) else { return "已完成" }
            return "已完成 · " + Clock.hm(date)
        }
        if let due = Dates.parse(reminder.dueAt) { return Clock.hm(due) }
        if !reminder.body.isEmpty && reminder.body != reminder.title { return reminder.body }
        return reminder.kindLabel
    }

    private var isOverdue: Bool {
        guard !done, let due = Dates.parse(reminder.dueAt) else { return false }
        return due < Date()
    }
}
