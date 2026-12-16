import SwiftUI

/// 读书：在读、本周阅读、书架；点一本书看划线和想法。数据由服务器从微信读书 MCP 同步。
struct ReadingView: View {
    @EnvironmentObject private var reading: ReadingStore
    @Binding var bookOpen: Bool
    @State private var path: [Book] = []

    var body: some View {
        NavigationStack(path: $path) {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(syncLine).font(.subheadline.weight(.medium)).foregroundStyle(.secondary)
                        Text("读书").font(.largeTitle.bold())
                    }
                    .padding(.top, 8)
                    .padding(.horizontal, 4)

                    if let summary = reading.summary, !summary.books.isEmpty {
                        if let book = reading.current {
                            NavigationLink(value: book) { NowReadingCard(book: book) }
                                .buttonStyle(.plain)
                        }
                        WeekReadingCard(summary: summary)
                        shelf(summary.books)
                    } else {
                        emptyState
                    }

                    if let issue = reading.issue {
                        Text(issue).font(.footnote).foregroundStyle(.secondary).frame(maxWidth: .infinity)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 24)
            }
            .background(Palette.page)
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await reading.refresh() }
            .navigationDestination(for: Book.self) { book in
                BookNotesView(book: book)
            }
        }
        .onChange(of: path.isEmpty) { _, empty in bookOpen = !empty }
        .task { await reading.refresh() }
    }

    private var syncLine: String {
        guard let synced = Dates.parse(reading.summary?.syncedAt) else { return "来自微信读书" }
        let calendar = Clock.calendar
        let day = calendar.isDateInToday(synced) ? "" : Clock.format(synced, "M月d日 ")
        return "来自微信读书 · \(day)\(Clock.hm(synced)) 同步"
    }

    private func shelf(_ books: [Book]) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text("书架 · 按最近阅读").font(.subheadline.weight(.semibold))
                Spacer()
                Text("\(books.count) 本").font(.caption).foregroundStyle(.secondary)
            }
            .padding(.bottom, 6)
            ForEach(books) { book in
                NavigationLink(value: book) { BookRow(book: book) }
                    .buttonStyle(.plain)
                if book.id != books.last?.id { Divider().padding(.leading, 56) }
            }
        }
        .lumoraCard()
    }

    @ViewBuilder
    private var emptyState: some View {
        VStack(spacing: 10) {
            Image(systemName: "books.vertical").font(.largeTitle).foregroundStyle(Palette.accent)
            Text(emptyTitle).font(.headline)
            Text(emptySubtitle)
                .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            if reading.loading { ProgressView().padding(.top, 4) }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 40)
        .lumoraCard()
    }

    private var emptyTitle: String {
        switch reading.availability {
        case .notConfigured: return "还没有连接服务器"
        case .notOnServer: return "服务器还没有接入微信读书"
        default: return "还没有读书记录"
        }
    }

    private var emptySubtitle: String {
        switch reading.availability {
        case .notConfigured: return "在设置里填写服务器地址和令牌。"
        case .notOnServer: return "服务器通过微信读书 MCP 同步书架、进度和笔记后，会显示在这里。"
        default: return "在微信读书里读书、划线后，下拉刷新。"
        }
    }
}

// MARK: - Pieces

struct BookCover: View {
    let book: Book
    var width: CGFloat = 40

    private static let palettes: [[UInt32]] = [
        [0x5856D6, 0x8E6CFF], [0xFF9F45, 0xFF6B3D], [0x2FA58F, 0x58C7A8], [0x3D7BD9, 0x6FA8FF], [0xC05A8A, 0xE58BB5],
    ]

    var body: some View {
        let seed = book.id.unicodeScalars.reduce(0) { $0 &+ Int($1.value) }
        let colors = Self.palettes[seed % Self.palettes.count]
        RoundedRectangle(cornerRadius: width * 0.1, style: .continuous)
            .fill(LinearGradient(colors: colors.map { Color(UIColor(hex: $0)) }, startPoint: .topLeading, endPoint: .bottomTrailing))
            .overlay(alignment: .bottomLeading) {
                Text(book.title)
                    .font(.system(size: max(7, width * 0.15), weight: .semibold))
                    .foregroundStyle(.white)
                    .lineLimit(3)
                    .padding(width * 0.1)
            }
            .frame(width: width, height: width * 1.4)
            .shadow(color: .black.opacity(0.12), radius: 3, y: 2)
            .accessibilityHidden(true)
    }
}

private struct NowReadingCard: View {
    let book: Book

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            BookCover(book: book, width: 72)
            VStack(alignment: .leading, spacing: 6) {
                Text("在读").font(.caption).foregroundStyle(.secondary)
                Text(book.title).font(.title3.bold()).foregroundStyle(.primary)
                Text([book.author, book.chapter].compactMap { $0 }.joined(separator: " · "))
                    .font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                HStack(spacing: 8) {
                    ProgressView(value: Double(book.progress), total: 100).tint(Palette.accent)
                    Text("\(book.progress)%").font(.caption).monospacedDigit().foregroundStyle(.secondary)
                }
                Text(todayLine).font(.caption).foregroundStyle(.secondary)
            }
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary).padding(.top, 2)
        }
        .lumoraCard()
    }

    private var todayLine: String {
        var parts: [String] = []
        if let minutes = book.todayMinutes, minutes > 0 { parts.append("今天读了 \(minutes) 分钟") }
        parts.append("\(book.noteCount) 条笔记")
        return parts.joined(separator: " · ")
    }
}

private struct WeekReadingCard: View {
    let summary: ReadingSummary

    var body: some View {
        let minutes = Array((summary.weekMinutes + Array(repeating: 0, count: 7)).prefix(7))
        let total = minutes.reduce(0, +)
        let todayIndex = (Clock.calendar.component(.weekday, from: Date()) + 5) % 7
        let peak = max(1, minutes.max() ?? 1)
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text("本周阅读").font(.subheadline.weight(.semibold))
                Spacer()
                Text("\(minutes.filter { $0 > 0 }.count) 天在读" + (summary.weekNewNotes.map { " · 新增笔记 \($0) 条" } ?? ""))
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack(alignment: .firstTextBaseline, spacing: 4) {
                Text(Clock.duration(total)).font(.system(size: 34, weight: .semibold, design: .rounded)).monospacedDigit()
                Text("小时").font(.caption).foregroundStyle(.secondary)
            }
            HStack(alignment: .bottom, spacing: 10) {
                ForEach(0..<7, id: \.self) { index in
                    VStack(spacing: 6) {
                        RoundedRectangle(cornerRadius: 5, style: .continuous)
                            .fill(index == todayIndex ? Palette.warn : (index > todayIndex ? Palette.track : Palette.accent.opacity(0.75)))
                            .frame(height: max(4, 64 * CGFloat(minutes[index]) / CGFloat(peak)))
                        Text(index == todayIndex ? "今" : ["一", "二", "三", "四", "五", "六", "日"][index])
                            .font(.caption2)
                            .foregroundStyle(index == todayIndex ? Palette.warn : .secondary)
                    }
                    .frame(maxWidth: .infinity)
                }
            }
            .frame(height: 86, alignment: .bottom)
        }
        .lumoraCard()
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("本周阅读 \(total / 60) 小时 \(total % 60) 分钟")
    }
}

private struct BookRow: View {
    let book: Book

    var body: some View {
        HStack(spacing: 14) {
            BookCover(book: book, width: 42)
            VStack(alignment: .leading, spacing: 4) {
                Text(book.title).font(.body.weight(.medium)).foregroundStyle(.primary)
                Text(detail).font(.caption).foregroundStyle(.secondary).lineLimit(1)
            }
            Spacer()
            Text("\(book.noteCount) 条笔记").font(.caption).foregroundStyle(.secondary)
            Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
        }
        .padding(.vertical, 8)
        .contentShape(Rectangle())
    }

    private var detail: String {
        var parts = [book.author, "读到 \(book.progress)%"]
        if let last = Dates.parse(book.lastReadAt) {
            parts.append(Clock.calendar.isDateInToday(last) ? "今天" : Clock.format(last, "M/d"))
        }
        return parts.joined(separator: " · ")
    }
}

// MARK: - Notes

struct BookNotesView: View {
    @EnvironmentObject private var reading: ReadingStore
    let book: Book
    @State private var filter = 0

    var body: some View {
        let all = reading.notes[book.id] ?? []
        let shown = filter == 2 ? all.filter { !($0.thought ?? "").isEmpty } : all
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .top, spacing: 14) {
                    BookCover(book: book, width: 76)
                    VStack(alignment: .leading, spacing: 6) {
                        Text(book.title).font(.title2.bold())
                        Text(book.author).font(.subheadline).foregroundStyle(.secondary)
                        Text(statLine).font(.caption).foregroundStyle(.secondary)
                    }
                }
                .padding(.bottom, 4)

                Picker("筛选", selection: $filter) {
                    Text("全部 \(all.count)").tag(0)
                    Text("划线 \(all.count)").tag(1)
                    Text("想法 \(all.filter { !($0.thought ?? "").isEmpty }.count)").tag(2)
                }
                .pickerStyle(.segmented)

                if all.isEmpty {
                    Text("这本书还没有划线和想法").font(.subheadline).foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity).padding(.vertical, 30)
                }
                ForEach(shown) { note in NoteCard(note: note) }
            }
            .padding(16)
        }
        .background(Palette.page)
        .navigationTitle("")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .principal) { Text("读书").font(.subheadline.weight(.semibold)) }
        }
        .task { await reading.loadNotes(for: book) }
    }

    private var statLine: String {
        var parts = ["读到 \(book.progress)%", "共 \(book.noteCount) 条笔记"]
        if let total = book.totalMinutes { parts.append("共读 \(total / 60) 小时 \(total % 60) 分") }
        return parts.joined(separator: " · ")
    }
}

private struct NoteCard: View {
    let note: BookNote

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(note.chapter).font(.caption).foregroundStyle(.secondary)
                Spacer()
                if let date = Dates.parse(note.createdAt) {
                    Text(Clock.format(date, "M/d")).font(.caption).foregroundStyle(.secondary)
                }
            }
            Text(note.highlight)
                .font(.body)
                .padding(.leading, 12)
                .overlay(alignment: .leading) { Capsule().fill(Palette.warn).frame(width: 3) }
                .textSelection(.enabled)
            if let thought = note.thought, !thought.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("我的想法").font(.caption.weight(.semibold)).foregroundStyle(Palette.accent)
                    Text(thought).font(.subheadline)
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Palette.page, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }
        }
        .lumoraCard()
    }
}
