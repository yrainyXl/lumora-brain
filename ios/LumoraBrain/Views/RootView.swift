import SwiftUI

struct RootView: View {
    enum TabID: Hashable { case today, features, voice, goals, settings }

    @EnvironmentObject private var model: AppModel
    @EnvironmentObject private var sleep: SleepStore
    @Environment(\.scenePhase) private var phase
    @AppStorage("lumora.sleep.openWhileSleeping") private var openSleepWhileSleeping = true

    @State private var selection: TabID = .today
    @State private var featurePage: FeaturesView.Page = .sleep
    @StateObject private var recorder = VoiceRecorder()
    @State private var voiceVisible = false
    @State private var cancelArmed = false
    @State private var chatOpen = false
    @State private var chatMessages: [ChatMessage] = []

    var body: some View {
        ZStack {
            TabView(selection: $selection) {
                TodayView(openSettings: { selection = .settings })
                    .tabItem { Label("今天", systemImage: "checklist") }
                    .badge(model.dueItems.count)
                    .tag(TabID.today)
                FeaturesView(page: $featurePage)
                    .tabItem { Label("功能", systemImage: sleep.current == nil ? "square.grid.2x2" : "moon.zzz.fill") }
                    .tag(TabID.features)
                Color.clear
                    .tabItem { Label { Text(" ") } icon: { Image(systemName: "circle").hidden() } }
                    .tag(TabID.voice)
                    .accessibilityHidden(true)
                GoalsView()
                    .tabItem { Label("目标", systemImage: "target") }
                    .tag(TabID.goals)
                SettingsView(inTab: true)
                    .tabItem { Label("设置", systemImage: "gearshape") }
                    .tag(TabID.settings)
            }
            .onChange(of: selection) { old, new in
                // The middle slot is the voice key, not a page.
                if new == .voice { selection = old }
            }
            .overlay(alignment: .bottom) {
                MicButton(
                    active: voiceVisible && recorder.phase == .listening,
                    onTap: openChat,
                    onPressStart: startVoice,
                    onDrag: { dy in cancelArmed = dy < -50 },
                    onRelease: finishVoice
                )
                .padding(.bottom, 2)
            }

            if voiceVisible {
                VoiceOverlay(recorder: recorder, cancelArmed: cancelArmed)
                    .zIndex(2)
            }

            if chatOpen {
                ChatView(messages: $chatMessages, close: closeChat)
                    .transition(.move(edge: .top))
                    .zIndex(3)
            }
        }
        .animation(.spring(response: 0.42, dampingFraction: 0.88), value: chatOpen)
        .animation(.spring(response: 0.35, dampingFraction: 0.8), value: voiceVisible)
        .onAppear {
            jumpToSleepIfNeeded()
            #if DEBUG
            applyDebugLaunchState()
            #endif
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
                chatOpen = false
                selection = .today
            }
        }
        .onChange(of: phase) { _, value in
            guard value == .active else { return }
            Task { await model.refreshPending() }
            Task { await sleep.sync() }
            jumpToSleepIfNeeded()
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

    #if DEBUG
    /// Simulator checks: -LumoraTab features|goals|settings, -LumoraPage reading, -LumoraChat YES.
    private func applyDebugLaunchState() {
        let defaults = UserDefaults.standard
        switch defaults.string(forKey: "LumoraTab") {
        case "features": selection = .features
        case "goals": selection = .goals
        case "settings": selection = .settings
        case "today": selection = .today
        default: break
        }
        if defaults.string(forKey: "LumoraPage") == "reading" { featurePage = .reading }
        if defaults.bool(forKey: "LumoraChat") { chatOpen = true }
        if let voice = defaults.string(forKey: "LumoraVoice") {
            recorder.preview("明天上午十点前把报名表交了，顺便问一下截止时间，再提醒我带上身份证复印件", saved: voice == "saved")
            voiceVisible = true
        }
    }
    #endif

    private func jumpToSleepIfNeeded() {
        guard openSleepWhileSleeping, sleep.current != nil, sleep.staleCurrent == nil,
              model.deepLinkReminder == nil else { return }
        featurePage = .sleep
        selection = .features
    }

    // MARK: Voice + chat

    private func openChat() {
        chatOpen = true
    }

    private func closeChat() {
        UIApplication.shared.sendAction(#selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil)
        chatOpen = false
    }

    private func startVoice() {
        cancelArmed = false
        voiceVisible = true
        Task { await recorder.start() }
    }

    private func finishVoice() {
        Task {
            if cancelArmed {
                recorder.cancel()
            } else {
                let text = await recorder.finish()
                if !text.isEmpty { await model.saveVoiceRecord(text) }
            }
            let hold: Duration = recorder.phase == .saved ? .milliseconds(1600) : .milliseconds(700)
            try? await Task.sleep(for: hold)
            voiceVisible = false
            cancelArmed = false
            try? await Task.sleep(for: .milliseconds(400))
            recorder.reset()
        }
    }
}

/// Middle key of the tab bar. Tap: chat. Press and hold (0.35 s): voice capture; slide up to cancel.
private struct MicButton: View {
    let active: Bool
    let onTap: () -> Void
    let onPressStart: () -> Void
    let onDrag: (CGFloat) -> Void
    let onRelease: () -> Void

    @State private var pressing = false
    @State private var longPressed = false
    @State private var pressTask: Task<Void, Never>?

    var body: some View {
        ZStack {
            if active {
                Circle().stroke(Palette.accent.opacity(0.4), lineWidth: 2)
                    .frame(width: 62, height: 62)
                    .scaleEffect(active ? 1.25 : 1)
                    .opacity(active ? 0 : 1)
                    .animation(.easeOut(duration: 1.1).repeatForever(autoreverses: false), value: active)
            }
            Circle()
                .fill(Palette.accentGradient)
                .frame(width: 50, height: 50)
                .shadow(color: Palette.accent.opacity(0.45), radius: active ? 14 : 6, y: 3)
            Image(systemName: "waveform")
                .font(.system(size: 21, weight: .semibold))
                .foregroundStyle(.white)
                .symbolEffect(.variableColor.iterative, isActive: active)
        }
        .scaleEffect(pressing ? 0.92 : 1)
        .animation(.snappy(duration: 0.18), value: pressing)
        .contentShape(Circle().inset(by: -6))
        .gesture(
            DragGesture(minimumDistance: 0)
                .onChanged { value in
                    if !pressing {
                        pressing = true
                        longPressed = false
                        pressTask = Task {
                            try? await Task.sleep(for: .milliseconds(350))
                            guard !Task.isCancelled, pressing else { return }
                            longPressed = true
                            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
                            onPressStart()
                        }
                    }
                    if longPressed { onDrag(value.translation.height) }
                }
                .onEnded { _ in
                    pressTask?.cancel()
                    pressing = false
                    if longPressed { onRelease() } else { onTap() }
                    longPressed = false
                }
        )
        .accessibilityLabel("语音")
        .accessibilityHint("轻点打开对话，按住说话记录")
        .accessibilityAddTraits(.isButton)
        .accessibilityAction { onTap() }
    }
}
