import SwiftUI

/// 睡眠：打卡页 + 可上拉的记录卡。松手只停在两层之一。
struct SleepView: View {
    @EnvironmentObject private var sleep: SleepStore
    @Binding var cardOpen: Bool
    @GestureState private var drag: CGFloat = 0
    @State private var range: SleepRange = .week
    @State private var fillWake = false
    @State private var wakeTime = Date()

    private let peek: CGFloat = 64
    private let openTop: CGFloat = 8

    var body: some View {
        GeometryReader { proxy in
            let closed = proxy.size.height - peek
            let base = cardOpen ? openTop : closed
            let y = min(closed, max(openTop, base + drag))
            let progress = 1 - (y - openTop) / max(1, closed - openTop)

            ZStack(alignment: .top) {
                checkPage
                    .scaleEffect(1 - 0.06 * progress, anchor: .top)
                    .opacity(1 - 0.5 * progress)
                    .allowsHitTesting(!cardOpen)

                Color.black.opacity(0.18 * progress).ignoresSafeArea().allowsHitTesting(false)

                SleepRecordCard(open: cardOpen, range: $range, toggle: { setOpen(!cardOpen) })
                    .frame(height: proxy.size.height - openTop)
                    .offset(y: y)
                    .gesture(cardGesture(closed: closed))
            }
        }
        .background(alignment: .top) {
            LinearGradient(colors: [Palette.sleepTop, Palette.page], startPoint: .top, endPoint: .center)
                .ignoresSafeArea()
        }
        .sheet(isPresented: $fillWake) { fillWakeSheet }
        .task { await sleep.sync() }
    }

    private func setOpen(_ value: Bool) {
        withAnimation(.spring(response: 0.38, dampingFraction: 0.86)) { cardOpen = value }
    }

    private func cardGesture(closed: CGFloat) -> some Gesture {
        DragGesture(minimumDistance: 8)
            .updating($drag) { value, state, _ in
                guard abs(value.translation.height) > abs(value.translation.width) else { return }
                state = value.translation.height
            }
            .onEnded { value in
                guard abs(value.translation.height) > abs(value.translation.width) else { return }
                let travel = closed - openTop
                let projected = value.predictedEndTranslation.height
                if cardOpen {
                    setOpen(!(value.translation.height > travel * 0.25 || projected > travel * 0.5))
                } else {
                    setOpen(-value.translation.height > travel * 0.25 || -projected > travel * 0.5)
                }
            }
    }

    // MARK: Check-in page

    private var checkPage: some View {
        let current = sleep.current
        let stale = sleep.staleCurrent
        return VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 2) {
                Text(Clock.format(Date(), "M月d日 EEEE"))
                    .font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
                Text(greeting(sleeping: current != nil && stale == nil))
                    .font(.largeTitle.bold())
            }
            .padding(.top, 8)

            if let stale, let start = stale.sleepDate {
                staleCard(start: start, session: stale)
            }

            SleepRing(current: stale == nil ? current : nil, last: sleep.lastCompleted)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 4)

            HStack(spacing: 12) {
                smallStat("上次入睡", value: (current ?? sleep.lastCompleted)?.sleepDate.map(Clock.hm) ?? "--:--")
                smallStat("上次起床", value: sleep.lastCompleted?.wakeDate.map(Clock.hm) ?? "--:--")
            }

            Button {
                if current != nil && stale == nil { sleep.endSleep() } else { sleep.startSleep() }
            } label: {
                Label(current != nil && stale == nil ? "起床打卡" : "睡觉打卡",
                      systemImage: current != nil && stale == nil ? "sun.max.fill" : "moon.fill")
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 17)
                    .foregroundStyle(current != nil && stale == nil ? Color(UIColor(hex: 0x2A1A05)) : .white)
                    .background(current != nil && stale == nil ? AnyShapeStyle(Palette.wakeGradient) : AnyShapeStyle(Palette.accentGradient),
                                in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            }
            .buttonStyle(.plain)
            .sensoryFeedback(.success, trigger: current?.id)

            Text(hint(current: current, stale: stale))
                .font(.footnote).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)

            Spacer(minLength: peek)
        }
        .padding(.horizontal, 20)
    }

    private func greeting(sleeping: Bool) -> String {
        let hour = Clock.calendar.component(.hour, from: Date())
        if sleeping { return hour < 12 ? "早上好" : "睡眠中" }
        switch hour {
        case 5..<12: return "早上好"
        case 12..<18: return "下午好"
        default: return "晚上好"
        }
    }

    private func hint(current: SleepSession?, stale: SleepSession?) -> String {
        if sleep.isUnsynced { return "已保存在本机，联网后自动同步" }
        if let issue = sleep.issue { return issue }
        if current != nil && stale == nil { return "醒来后点“起床打卡”" }
        return "打卡后开始计时，醒来点“起床打卡”"
    }

    private func smallStat(_ title: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.title2.weight(.semibold)).monospacedDigit()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(14)
        .background(Palette.card, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    private func staleCard(start: Date, session: SleepSession) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("\(Clock.format(start, "M月d日 HH:mm")) 开始的睡眠没有起床时间")
                .font(.subheadline.weight(.medium))
            HStack {
                Button("补填起床时间") {
                    wakeTime = min(Date(), start.addingTimeInterval(8 * 3600))
                    fillWake = true
                }
                .buttonStyle(.borderedProminent)
                Button("不补了") { sleep.markIncomplete(session) }
                    .buttonStyle(.bordered)
            }
            .font(.subheadline)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Palette.warnBg, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
    }

    private var fillWakeSheet: some View {
        NavigationStack {
            Form {
                if let start = sleep.current?.sleepDate {
                    DatePicker("起床时间", selection: $wakeTime,
                               in: start.addingTimeInterval(60)...min(Date(), start.addingTimeInterval(20 * 3600)))
                }
            }
            .navigationTitle("补填起床时间")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { fillWake = false } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        sleep.endSleep(at: wakeTime, source: "manual")
                        fillWake = false
                    }
                }
            }
        }
        .presentationDetents([.medium])
    }
}

// MARK: - Ring

private struct SleepRing: View {
    let current: SleepSession?
    let last: SleepSession?

    var body: some View {
        TimelineView(.periodic(from: .now, by: 30)) { context in
            let content = ringContent(now: context.date)
            ZStack {
                Circle().stroke(Palette.track, lineWidth: 14)
                Circle()
                    .trim(from: 0, to: content.fraction)
                    .stroke(current != nil ? AnyShapeStyle(Palette.accentGradient) : AnyShapeStyle(Palette.accent.opacity(0.35)),
                            style: StrokeStyle(lineWidth: 14, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                VStack(spacing: 4) {
                    Text(content.label).font(.subheadline).foregroundStyle(Palette.sleepLabel)
                    Text(content.value)
                        .font(.system(size: 52, weight: .semibold, design: .rounded)).monospacedDigit()
                    Text(content.detail).font(.footnote).foregroundStyle(.secondary).monospacedDigit()
                }
            }
            .frame(width: 210, height: 210)
            .accessibilityElement(children: .combine)
        }
    }

    private func ringContent(now: Date) -> (label: String, value: String, detail: String, fraction: CGFloat) {
        if let current, let start = current.sleepDate {
            let minutes = SleepSession.minutes(from: start, to: now)
            return ("已睡", Clock.duration(minutes), "\(Clock.hm(start)) 入睡", CGFloat(min(1, Double(minutes) / 480)))
        }
        if let last, let start = last.sleepDate, let end = last.wakeDate, let minutes = last.durationMin {
            return ("上一晚", Clock.duration(minutes), "\(Clock.hm(start)) – \(Clock.hm(end))", CGFloat(min(1, Double(minutes) / 480)))
        }
        return ("还没有记录", "--:--", "今晚开始第一次打卡", 0)
    }
}
