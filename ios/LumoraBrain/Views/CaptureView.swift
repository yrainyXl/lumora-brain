import SwiftUI

struct CaptureView: View {
    @EnvironmentObject private var model: AppModel
    @State private var showSettings = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    CaptureComposer()
                }

            }
            .listStyle(.insetGrouped)
            .navigationTitle("记录")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showSettings = true
                    } label: {
                        Image(systemName: "gearshape")
                    }
                    .accessibilityLabel("设置")
                }
            }
            .sheet(isPresented: $showSettings) {
                SettingsView()
            }
        }
    }
}

struct CaptureComposer: View {
    @EnvironmentObject private var model: AppModel
    @FocusState private var focused: Bool
    var autoFocus = false

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ZStack(alignment: .topLeading) {
                TextEditor(text: Binding(
                    get: { model.captureText },
                    set: { model.updateDraft($0) }
                ))
                .frame(minHeight: 172, maxHeight: 300)
                .scrollContentBackground(.hidden)
                .disabled(model.captureState == .sending)
                .focused($focused)

                if model.captureText.isEmpty {
                    Text("记下一个想法，或刚才发生的事")
                        .foregroundStyle(.secondary)
                        .padding(.top, 8)
                        .padding(.leading, 5)
                        .allowsHitTesting(false)
                }
            }

            HStack(spacing: 12) {
                statusView
                Spacer()
                if model.captureState.isFailed {
                    Button("重试") {
                        Task { await model.retryCapture() }
                    }
                    .buttonStyle(.bordered)
                    .disabled(model.captureState == .sending)
                }
                Button {
                    Task { await model.sendCapture() }
                } label: {
                    if model.captureState == .sending {
                        ProgressView()
                    } else {
                        Text("保存")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(
                    model.captureText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        || model.captureState == .sending
                )
            }
        }
        .padding(.vertical, 4)
        .onAppear {
            if autoFocus { focused = true }
        }
    }

    @ViewBuilder
    private var statusView: some View {
        switch model.captureState {
        case .saved:
            Label("已保存", systemImage: "checkmark.circle")
                .font(.caption)
                .foregroundStyle(.green)
        case let .failed(message):
            Label(message, systemImage: "exclamationmark.triangle")
                .font(.caption)
                .foregroundStyle(.orange)
                .lineLimit(1)
        case .sending:
            Label("未同步，正在发送", systemImage: "arrow.triangle.2.circlepath")
                .font(.caption)
                .foregroundStyle(.secondary)
        case .idle:
            Text("草稿会自动保留")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }
}

extension AppModel.CaptureState {
    var isFailed: Bool {
        if case .failed = self { return true }
        return false
    }
}

struct EmptyStateView: View {
    let icon: String
    let title: String
    let subtitle: String

    var body: some View {
        VStack(spacing: 8) {
            Image(systemName: icon)
                .font(.title2)
                .foregroundStyle(.secondary)
            Text(title)
                .font(.headline)
            Text(subtitle)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 24)
    }
}
