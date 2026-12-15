import SwiftUI

struct RootView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.scenePhase) private var phase
    @State private var selection = 0

    var body: some View {
        TabView(selection: $selection) {
            CaptureView()
                .tabItem { Label("记录", systemImage: "square.and.pencil") }
                .tag(0)
            RemindersView { selection = 0 }
                .tabItem { Label("提醒", systemImage: "bell") }
                .badge(model.dueItems.count).tag(1)
            GoalsView()
                .tabItem { Label("目标", systemImage: "target") }
                .tag(2)
        }
        .task(id: phase) {
            guard phase == .active else { return }
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
                await model.refreshPending()
            }
        }
        .onChange(of: model.deepLinkReminder?.id) { _, newValue in
            if newValue != nil {
                selection = 1
            }
        }
        .onChange(of: phase) { _, value in
            if value == .active { Task { await model.refreshPending() } }
        }
        .alert(
            "提示",
            isPresented: Binding(
                get: { model.errorMessage != nil },
                set: { if !$0 { model.errorMessage = nil } }
            )
        ) {
            Button("知道了", role: .cancel) { model.errorMessage = nil }
        } message: {
            Text(model.errorMessage ?? "")
        }
    }
}
