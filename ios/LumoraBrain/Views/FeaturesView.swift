import SwiftUI

/// 功能：多个功能左右滑动切换（睡眠、读书）。
struct FeaturesView: View {
    enum Page: Int, CaseIterable, Identifiable {
        case sleep, reading
        var id: Int { rawValue }
        var title: String { self == .sleep ? "睡眠" : "读书" }
    }

    @Binding var page: Page
    @State private var cardOpen = false
    @State private var bookOpen = false
    @State private var scrolledID: Page.ID?

    var body: some View {
        ZStack(alignment: .topTrailing) {
            ScrollView(.horizontal) {
                LazyHStack(spacing: 0) {
                    SleepView(cardOpen: $cardOpen)
                        .containerRelativeFrame(.horizontal)
                        .id(Page.sleep.id)
                    ReadingView(bookOpen: $bookOpen)
                        .containerRelativeFrame(.horizontal)
                        .id(Page.reading.id)
                }
                .scrollTargetLayout()
            }
            .scrollTargetBehavior(.paging)
            .scrollIndicators(.hidden)
            .scrollPosition(id: $scrolledID)
            .scrollDisabled(cardOpen || bookOpen)
            .onAppear {
                scrolledID = page.id
                #if DEBUG
                if UserDefaults.standard.string(forKey: "LumoraCard") == "open" { cardOpen = true }
                #endif
            }
            .onChange(of: scrolledID) { _, value in
                if let value, let next = Page(rawValue: value), next != page { page = next }
            }
            .onChange(of: page) { _, value in
                if scrolledID != value.id { withAnimation(.snappy) { scrolledID = value.id } }
            }

            if !cardOpen && !bookOpen {
                PageHeader(page: page) { target in page = target }
                    .padding(.trailing, 16)
                    .padding(.top, 6)
                    .transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.2), value: cardOpen)
        .animation(.easeOut(duration: 0.2), value: bookOpen)
    }
}

private struct PageHeader: View {
    let page: FeaturesView.Page
    let select: (FeaturesView.Page) -> Void

    var body: some View {
        HStack(spacing: 8) {
            Text(page.title).font(.footnote.weight(.semibold))
            HStack(spacing: 4) {
                ForEach(FeaturesView.Page.allCases) { item in
                    Capsule()
                        .fill(item == page ? Palette.accent : Color.secondary.opacity(0.35))
                        .frame(width: item == page ? 14 : 6, height: 6)
                        .onTapGesture { select(item) }
                }
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(.regularMaterial, in: Capsule())
        .animation(.snappy, value: page)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("功能：\(page.title)")
        .accessibilityAdjustableAction { direction in
            let next = direction == .increment ? page.rawValue + 1 : page.rawValue - 1
            if let target = FeaturesView.Page(rawValue: next) { select(target) }
        }
    }
}
