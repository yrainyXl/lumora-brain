import SwiftUI

struct ChatMessage: Identifiable, Hashable {
    enum Role { case user, assistant }
    let id = UUID()
    var role: Role
    var text: String
    var citations: [SearchHit] = []
}

/// 对话页：从上方落下，上滑收起。对话接口还没设计，回答先用现有全文检索列出相关记录（附原文出处）。
struct ChatView: View {
    @EnvironmentObject private var model: AppModel
    @Binding var messages: [ChatMessage]
    let close: () -> Void
    @State private var input = ""
    @State private var thinking = false
    @State private var lift: CGFloat = 0
    @FocusState private var focused: Bool

    private let suggestions = ["今日提醒", "这周我做了什么", "最近在纠结什么", "吉他"]

    var body: some View {
        VStack(spacing: 0) {
            header
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 14) {
                        if messages.isEmpty { intro }
                        ForEach(messages) { message in
                            bubble(message).id(message.id)
                        }
                        if thinking {
                            ProgressView().padding(.leading, 6).id("thinking")
                        }
                    }
                    .padding(16)
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: messages.count) { _, _ in
                    withAnimation { reader.scrollTo(messages.last?.id, anchor: .bottom) }
                }
            }
            if messages.isEmpty || !thinking { chips }
            inputBar
            grabber
        }
        .background(Palette.page)
        .offset(y: min(0, lift))
        .simultaneousGesture(
            DragGesture(minimumDistance: 20, coordinateSpace: .global)
                .onChanged { value in
                    // Only a drag that starts near the bottom edge or on the header closes the page.
                    if value.startLocation.y > UIScreen.main.bounds.height - 140 || value.startLocation.y < 130 {
                        lift = value.translation.height
                    }
                }
                .onEnded { value in
                    if lift < -120 || (lift < -40 && value.predictedEndTranslation.height < -260) {
                        close()
                    }
                    withAnimation(.spring) { lift = 0 }
                }
        )
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: "sparkle")
                .font(.headline)
                .foregroundStyle(.white)
                .frame(width: 34, height: 34)
                .background(Palette.accentGradient, in: RoundedRectangle(cornerRadius: 9, style: .continuous))
            VStack(alignment: .leading, spacing: 1) {
                Text("Lumora").font(.headline)
                Text("根据你的记录回答，附原文出处").font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            Button("新对话") { messages.removeAll() }
                .font(.subheadline)
                .disabled(messages.isEmpty)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
    }

    private var intro: some View {
        Text("问问你的记录。现在会先按关键词找出相关记录。")
            .font(.subheadline).foregroundStyle(.secondary)
            .padding(.top, 20)
    }

    @ViewBuilder
    private func bubble(_ message: ChatMessage) -> some View {
        if message.role == .user {
            HStack {
                Spacer(minLength: 48)
                Text(message.text)
                    .padding(.horizontal, 14).padding(.vertical, 10)
                    .foregroundStyle(.white)
                    .background(Palette.accent, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            }
        } else {
            VStack(alignment: .leading, spacing: 8) {
                Text(message.text).textSelection(.enabled)
                ForEach(message.citations, id: \.record.id) { hit in
                    VStack(alignment: .leading, spacing: 3) {
                        Label(Dates.short(hit.record.occurredAt ?? hit.record.createdAt) + " 记录", systemImage: "doc.text")
                            .font(.caption.weight(.medium)).foregroundStyle(Palette.accent)
                        Text(hit.snippet.isEmpty ? hit.record.preview : hit.snippet)
                            .font(.footnote).foregroundStyle(.secondary).lineLimit(3)
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Palette.page, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                }
            }
            .padding(14)
            .background(Palette.card, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
            .padding(.trailing, 24)
        }
    }

    private var chips: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(suggestions, id: \.self) { text in
                    Button(text) { Task { await ask(text) } }
                        .font(.footnote)
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background(Palette.card, in: Capsule())
                        .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 16)
        }
        .scrollIndicators(.hidden)
        .padding(.bottom, 8)
    }

    private var inputBar: some View {
        HStack(spacing: 10) {
            TextField("问问你的记录…", text: $input, axis: .vertical)
                .lineLimit(1...4)
                .focused($focused)
                .submitLabel(.send)
                .onSubmit { Task { await ask(input) } }
                .padding(.horizontal, 14).padding(.vertical, 10)
                .background(Palette.card, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
            Button {
                Task { await ask(input) }
            } label: {
                Image(systemName: "arrow.up")
                    .font(.headline)
                    .foregroundStyle(.white)
                    .frame(width: 38, height: 38)
                    .background(Palette.accentGradient, in: Circle())
            }
            .disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || thinking)
            .accessibilityLabel("发送")
        }
        .padding(.horizontal, 16)
        .padding(.bottom, 6)
    }

    private var grabber: some View {
        VStack(spacing: 4) {
            Capsule().fill(Color.secondary.opacity(0.4)).frame(width: 40, height: 5)
            Text("上滑回到主页").font(.caption2).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 8)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("回到主页")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction { close() }
    }

    private func ask(_ raw: String) async {
        let question = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !question.isEmpty, !thinking else { return }
        input = ""
        messages.append(ChatMessage(role: .user, text: question))
        guard model.isConfigured else {
            messages.append(ChatMessage(role: .assistant, text: "还没有连接服务器，先在设置里填写地址和令牌。"))
            return
        }
        thinking = true
        let hits = await model.searchHits(question)
        thinking = false
        if hits.isEmpty {
            messages.append(ChatMessage(role: .assistant, text: "没有找到和“\(question)”相关的记录。可以换个关键词试试。"))
        } else {
            messages.append(ChatMessage(
                role: .assistant,
                text: "找到 \(hits.count) 条相关记录（对话接口接上后会直接回答）：",
                citations: Array(hits.prefix(3))
            ))
        }
    }
}
