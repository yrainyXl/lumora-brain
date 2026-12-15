import Charts
import SwiftUI

enum SleepRange: String, CaseIterable, Identifiable {
    case week = "周", month = "月"
    var id: String { rawValue }
}

/// 记录卡：默认本周。只有统计，不调用 AI。
struct SleepRecordCard: View {
    @EnvironmentObject private var sleep: SleepStore
    let open: Bool
    @Binding var range: SleepRange
    let toggle: () -> Void
    @State private var anchor = SleepStats.currentNightDate

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    controls
                    if range == .week {
                        SleepWeekBody(stats: SleepStats(sessions: sleep.sessions, days: SleepStats.week(containing: anchor)),
                                      previous: SleepStats(sessions: sleep.sessions, days: SleepStats.week(containing: shifted(-1))))
                    } else {
                        SleepMonthBody(stats: SleepStats(sessions: sleep.sessions, days: SleepStats.month(containing: anchor)),
                                       previous: SleepStats(sessions: sleep.sessions, days: SleepStats.month(containing: shifted(-1))),
                                       anchor: anchor)
                    }
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 40)
            }
            .scrollDisabled(!open)
            .opacity(open ? 1 : 0)
        }
        .background(Palette.card, in: UnevenRoundedRectangle(topLeadingRadius: 24, topTrailingRadius: 24, style: .continuous))
        .shadow(color: .black.opacity(0.12), radius: 16, y: -6)
        .onChange(of: range) { _, _ in anchor = SleepStats.currentNightDate }
    }

    private var header: some View {
        VStack(spacing: 8) {
            Capsule().fill(Color.secondary.opacity(0.35)).frame(width: 38, height: 5).padding(.top, 8)
            HStack {
                Text("睡眠记录").font(.headline)
                Spacer()
                if open {
                    Label("下拉收起", systemImage: "chevron.down").labelStyle(.titleAndIcon)
                        .font(.footnote).foregroundStyle(.secondary)
                } else {
                    let stats = SleepStats(sessions: sleep.sessions, days: SleepStats.week(containing: SleepStats.currentNightDate))
                    Text("本周平均 \(stats.averageMinutes.map(Clock.duration) ?? "--") · 上滑查看")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .padding(.horizontal, 18)
            .padding(.bottom, 10)
        }
        .contentShape(Rectangle())
        .onTapGesture(perform: toggle)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint(open ? "收起记录卡" : "展开睡眠记录")
    }

    private var controls: some View {
        VStack(spacing: 12) {
            Picker("范围", selection: $range) {
                ForEach(SleepRange.allCases) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)

            HStack {
                Button { anchor = shifted(-1) } label: { Image(systemName: "chevron.left") }
                Spacer()
                Text(rangeTitle).font(.subheadline.weight(.medium))
                Spacer()
                Button { anchor = shifted(1) } label: { Image(systemName: "chevron.right") }
                    .disabled(isCurrent)
            }
            .foregroundStyle(Palette.accent)
        }
    }

    private var isCurrent: Bool {
        let calendar = Clock.calendar
        let component: Calendar.Component = range == .week ? .weekOfYear : .month
        return calendar.isDate(anchor, equalTo: SleepStats.currentNightDate, toGranularity: component)
    }

    private func shifted(_ amount: Int) -> Date {
        Clock.calendar.date(byAdding: range == .week ? .weekOfYear : .month, value: amount, to: anchor) ?? anchor
    }

    private var rangeTitle: String {
        if range == .month { return Clock.format(anchor, "yyyy 年 M 月") }
        let days = SleepStats.week(containing: anchor)
        guard let first = days.first, let last = days.last else { return "" }
        return "\(Clock.format(first, "M月d日")) – \(Clock.format(last, "d日"))" + (isCurrent ? " · 本周" : "")
    }
}

// MARK: - Shared pieces

private struct StatTile: View {
    let title: String
    let value: String
    var note: String?
    var noteColor: Color = .secondary

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.title2.weight(.semibold)).monospacedDigit()
            if let note { Text(note).font(.caption2).foregroundStyle(noteColor) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Palette.page, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
}

private struct SectionTitle: View {
    let title: String
    var note: String?
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title).font(.subheadline.weight(.semibold))
            Spacer()
            if let note { Text(note).font(.caption).foregroundStyle(.secondary) }
        }
    }
}

private func compare(_ now: Int?, _ before: Int?) -> (String, Color)? {
    guard let now, let before else { return nil }
    let diff = now - before
    if diff == 0 { return ("与上期持平", .secondary) }
    return (diff > 0 ? "比上期多 \(diff) 分" : "比上期少 \(-diff) 分", diff > 0 ? Palette.doneInk : Palette.warn)
}

private let weekdayLabels = ["一", "二", "三", "四", "五", "六", "日"]

// MARK: - Week

private struct SleepWeekBody: View {
    let stats: SleepStats
    let previous: SleepStats

    var body: some View {
        let delta = compare(stats.averageMinutes, previous.averageMinutes)
        VStack(alignment: .leading, spacing: 22) {
            HStack(spacing: 10) {
                StatTile(title: "平均时长", value: stats.averageMinutes.map(Clock.duration) ?? "--",
                         note: delta?.0, noteColor: delta?.1 ?? .secondary)
                StatTile(title: "平均入睡", value: SleepStats.mean(stats.bedtimeOffsets).map(SleepStats.clockLabel) ?? "--",
                         note: SleepStats.spread(stats.bedtimeOffsets).map { "±\($0) 分" })
                StatTile(title: "平均起床", value: SleepStats.mean(stats.wakeOffsets).map(SleepStats.clockLabel) ?? "--",
                         note: SleepStats.spread(stats.wakeOffsets).map { "±\($0) 分" })
            }

            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: "睡眠窗口", note: "22:00 – 10:00")
                windowChart
            }

            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: "每晚时长", note: "虚线为本周平均")
                durationChart
            }

            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: "入睡与起床时间", note: "竖线为平均，阴影为常见范围")
                timesChart
            }

            VStack(alignment: .leading, spacing: 4) {
                SectionTitle(title: "每晚明细")
                ForEach(stats.nights.reversed()) { night in
                    NightRow(night: night)
                    Divider()
                }
            }
        }
    }

    private func label(_ night: SleepNight) -> String {
        weekdayLabels[(Clock.calendar.component(.weekday, from: night.date) + 5) % 7]
    }

    /// Vertical bars from bedtime to wake time; 22:00 at the top.
    private var windowChart: some View {
        Chart {
            ForEach(stats.nights) { night in
                if let start = night.start {
                    let top = Double(SleepStats.offsetMinutes(start, night: night.date))
                    let bottom = night.end.map { Double(SleepStats.offsetMinutes($0, night: night.date)) }
                    BarMark(x: .value("日", label(night)),
                            yStart: .value("入睡", -max(240, top)),
                            yEnd: .value("起床", -min(960, bottom ?? top + 20)),
                            width: .ratio(0.55))
                        .foregroundStyle(bottom == nil ? AnyShapeStyle(Palette.warn) : AnyShapeStyle(Palette.accentGradient))
                        .clipShape(RoundedRectangle(cornerRadius: 5))
                } else {
                    BarMark(x: .value("日", label(night)), yStart: .value("入睡", -240), yEnd: .value("起床", -960), width: .ratio(0.55))
                        .foregroundStyle(Palette.track.opacity(0.6))
                        .clipShape(RoundedRectangle(cornerRadius: 5))
                }
            }
        }
        .chartYScale(domain: -960 ... -240)
        .chartYAxis {
            AxisMarks(position: .leading, values: [-240, -360, -480, -600, -720, -840, -960]) { value in
                AxisGridLine()
                AxisValueLabel {
                    if let v = value.as(Int.self) { Text(SleepStats.clockLabel(offset: -v).prefix(2)) }
                }
            }
        }
        .frame(height: 200)
    }

    private var durationChart: some View {
        Chart {
            ForEach(stats.nights) { night in
                if let minutes = night.minutes {
                    BarMark(x: .value("日", label(night)), y: .value("小时", Double(minutes) / 60), width: .ratio(0.55))
                        .foregroundStyle(Palette.accent)
                        .clipShape(RoundedRectangle(cornerRadius: 5))
                        .annotation(position: .top) {
                            Text(Clock.duration(minutes)).font(.caption2).foregroundStyle(.secondary)
                        }
                } else {
                    BarMark(x: .value("日", label(night)), y: .value("小时", 0))
                }
            }
            if let average = stats.averageMinutes {
                RuleMark(y: .value("平均", Double(average) / 60))
                    .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
                    .foregroundStyle(Palette.warn)
                    .annotation(position: .top, alignment: .trailing) {
                        Text("平均 \(Clock.duration(average))").font(.caption2).foregroundStyle(Palette.warn)
                    }
            }
        }
        .chartYScale(domain: 0...10)
        .chartYAxis(.hidden)
        .frame(height: 170)
    }

    /// Two rows of dots: bedtimes and wake times, with mean ± spread bands.
    private var timesChart: some View {
        let bed = stats.bedtimeOffsets
        let wake = stats.wakeOffsets
        return Chart {
            band(values: bed, row: "入睡")
            band(values: wake, row: "起床")
            ForEach(stats.nights) { night in
                if let start = night.start {
                    PointMark(x: .value("时间", SleepStats.offsetMinutes(start, night: night.date)), y: .value("类别", "入睡"))
                        .foregroundStyle(Palette.accent)
                }
                if let end = night.end {
                    PointMark(x: .value("时间", SleepStats.offsetMinutes(end, night: night.date)), y: .value("类别", "起床"))
                        .foregroundStyle(Palette.warn)
                }
            }
        }
        .chartXScale(domain: timesDomain(bed + wake))
        .chartXAxis {
            AxisMarks(values: .stride(by: 120)) { value in
                AxisGridLine()
                AxisValueLabel {
                    if let v = value.as(Int.self) { Text(SleepStats.clockLabel(offset: v)) }
                }
            }
        }
        .frame(height: 110)
    }

    @ChartContentBuilder
    private func band(values: [Int], row: String) -> some ChartContent {
        if let mean = SleepStats.mean(values) {
            let spread = SleepStats.spread(values) ?? 0
            RectangleMark(xStart: .value("起", mean - spread), xEnd: .value("止", mean + spread), y: .value("类别", row), height: 18)
                .foregroundStyle((row == "入睡" ? Palette.accent : Palette.warn).opacity(0.15))
            RectangleMark(x: .value("平均", mean), y: .value("类别", row), width: 2, height: 22)
                .foregroundStyle(.primary)
        }
    }

    private func timesDomain(_ values: [Int]) -> ClosedRange<Int> {
        guard let low = values.min(), let high = values.max() else { return 240...960 }
        let start = (low / 60 - 1) * 60
        let end = (high / 60 + 2) * 60
        return start...max(end, start + 240)
    }
}

private struct NightRow: View {
    let night: SleepNight

    var body: some View {
        HStack {
            Text(Clock.format(night.date, "M/d EEE")).font(.subheadline).frame(width: 82, alignment: .leading)
            if let start = night.start {
                Text("\(Clock.hm(start)) → \(night.end.map(Clock.hm) ?? "")")
                    .font(.subheadline).foregroundStyle(.secondary).monospacedDigit()
            }
            Spacer()
            if let minutes = night.minutes {
                Text(Clock.duration(minutes)).font(.subheadline.weight(.semibold)).monospacedDigit()
            } else if night.session?.isSleeping == true {
                Text("睡眠中").font(.caption).foregroundStyle(Palette.accent)
            } else if night.session != nil {
                Text("未记起床").font(.caption).foregroundStyle(Palette.warn)
            } else {
                Text("无记录").font(.caption).foregroundStyle(.tertiary)
            }
        }
        .padding(.vertical, 8)
    }
}

// MARK: - Month

private struct SleepMonthBody: View {
    let stats: SleepStats
    let previous: SleepStats
    let anchor: Date

    var body: some View {
        let delta = compare(stats.averageMinutes, previous.averageMinutes)
        let missing = stats.nights.filter { $0.session != nil && $0.minutes == nil && $0.session?.isSleeping == false }.count
        VStack(alignment: .leading, spacing: 22) {
            LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                StatTile(title: "平均时长", value: stats.averageMinutes.map(Clock.duration) ?? "--",
                         note: delta?.0, noteColor: delta?.1 ?? .secondary)
                StatTile(title: "记录", value: "\(stats.recorded) 晚", note: missing > 0 ? "\(missing) 晚未记起床" : nil)
                StatTile(title: "最早入睡", value: stats.bedtimeOffsets.min().map(SleepStats.clockLabel) ?? "--")
                StatTile(title: "最晚入睡", value: stats.bedtimeOffsets.max().map(SleepStats.clockLabel) ?? "--")
            }

            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: "每晚时长", note: "颜色越深睡得越久")
                heatmap
                legend
            }

            VStack(alignment: .leading, spacing: 10) {
                SectionTitle(title: "时长分布")
                histogram
            }
        }
    }

    private var heatmap: some View {
        let calendar = Clock.calendar
        let first = stats.nights.first?.date ?? anchor
        let lead = (calendar.component(.weekday, from: first) + 5) % 7
        let today = Clock.dayKey(SleepStats.currentNightDate)
        return LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 6), count: 7), spacing: 6) {
            ForEach(weekdayLabels, id: \.self) { Text($0).font(.caption2).foregroundStyle(.secondary) }
            ForEach(0..<lead, id: \.self) { _ in Color.clear.frame(height: 34) }
            ForEach(stats.nights) { night in
                let level = level(night.minutes)
                Text("\(calendar.component(.day, from: night.date))")
                    .font(.caption.weight(.medium))
                    .frame(maxWidth: .infinity, minHeight: 34)
                    .foregroundStyle(level >= 3 ? .white : (night.day > today ? Color.secondary.opacity(0.5) : .primary))
                    .background(fill(level: level, night: night), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                    .overlay {
                        if night.day == today {
                            RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(Palette.accent, lineWidth: 1.5)
                        } else if night.session != nil && night.minutes == nil {
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .strokeBorder(Palette.warn, style: StrokeStyle(lineWidth: 1, dash: [3, 2]))
                        }
                    }
            }
        }
    }

    private func level(_ minutes: Int?) -> Int {
        guard let minutes else { return 0 }
        switch minutes {
        case ..<390: return 1
        case ..<420: return 2
        case ..<450: return 3
        default: return 4
        }
    }

    private func fill(level: Int, night: SleepNight) -> Color {
        switch level {
        case 1: return Palette.accent.opacity(0.22)
        case 2: return Palette.accent.opacity(0.45)
        case 3: return Palette.accent.opacity(0.75)
        case 4: return Palette.accent
        default: return Palette.page
        }
    }

    private var legend: some View {
        HStack(spacing: 10) {
            ForEach(Array(["<6.5", "6.5–7", "7–7.5", "≥7.5"].enumerated()), id: \.offset) { index, text in
                HStack(spacing: 4) {
                    RoundedRectangle(cornerRadius: 3).fill(fill(level: index + 1, night: SleepNight(day: "", date: Date()))).frame(width: 10, height: 10)
                    Text(text)
                }
            }
            HStack(spacing: 4) {
                RoundedRectangle(cornerRadius: 3).strokeBorder(Palette.warn, style: StrokeStyle(lineWidth: 1, dash: [2, 1])).frame(width: 10, height: 10)
                Text("缺起床")
            }
        }
        .font(.caption2)
        .foregroundStyle(.secondary)
    }

    private var histogram: some View {
        let buckets = ["<6", "6–6.5", "6.5–7", "7–7.5", "7.5–8", "≥8"]
        let counts = stats.completed.compactMap(\.minutes).reduce(into: Array(repeating: 0, count: 6)) { result, minutes in
            let index: Int
            switch minutes {
            case ..<360: index = 0
            case ..<390: index = 1
            case ..<420: index = 2
            case ..<450: index = 3
            case ..<480: index = 4
            default: index = 5
            }
            result[index] += 1
        }
        return Chart {
            ForEach(Array(buckets.enumerated()), id: \.offset) { index, bucket in
                BarMark(x: .value("小时", bucket), y: .value("晚", counts[index]), width: .ratio(0.6))
                    .foregroundStyle(Palette.accent.opacity(0.8))
                    .clipShape(RoundedRectangle(cornerRadius: 4))
                    .annotation(position: .top) {
                        if counts[index] > 0 { Text("\(counts[index])").font(.caption2).foregroundStyle(.secondary) }
                    }
            }
        }
        .chartYAxis(.hidden)
        .frame(height: 140)
    }
}
