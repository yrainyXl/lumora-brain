import SwiftUI

struct SettingsView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var url = ""
    @State private var token = ""
    @State private var message: String?
    @State private var busy = false
    @State private var showLogoutConfirm = false
    @AppStorage("lumora.sleep.openWhileSleeping") private var openSleepWhileSleeping = true
    var inTab = false

    var body: some View {
        NavigationStack {
            Form {
                Section("服务器") {
                    TextField("https://brain.example.com", text: $url)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("访问令牌", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    Button(busy ? "验证中…" : "保存并验证") {
                        Task { await saveAndTest() }
                    }
                    .disabled(busy || token.isEmpty || url.isEmpty)
                    if let message {
                        Text(message)
                            .font(.footnote)
                            .foregroundStyle(message.hasPrefix("连接成功") ? .green : .orange)
                    }
                }

                Section("登录状态") {
                    HStack {
                        Text("状态")
                        Spacer()
                        Text(model.isConfigured ? "已配置" : "未配置")
                            .foregroundStyle(.secondary)
                    }
                    Button("测试当前连接") {
                        Task { message = await model.testConnection() }
                    }
                }

                Section {
                    Toggle("睡眠中直达打卡页", isOn: $openSleepWhileSleeping)
                } header: {
                    Text("功能")
                } footer: {
                    Text("睡眠中打开 App 时直接进入睡眠打卡页。语音输入在本机转写，转写结果作为普通记录保存。")
                }

                Section("数据") {
                    Text("记录以 Markdown + SQLite 保存在你的服务器。服务器地址与令牌只保存在本机 Keychain。")
                        .font(.caption)
                    Text("令牌属于高敏感信息，请勿截图或分享。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }

                Section {
                    Button("退出登录", role: .destructive) {
                        showLogoutConfirm = true
                    }
                }



                Section("关于") {
                    HStack {
                        Text("版本")
                        Spacer()
                        Text(Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.1.0")
                            .foregroundStyle(.secondary)
                    }
                    HStack {
                        Text("客户端")
                        Spacer()
                        Text("iPhone 原生 · SwiftUI")
                            .foregroundStyle(.secondary)
                    }
                }
            }
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(inTab ? .large : .inline)
            .toolbar {
                if !inTab {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("完成") { dismiss() }
                    }
                }
            }
            .onAppear {
                url = model.serverURL
                token = model.token
                Task { await model.notifications.refreshStatus() }
            }
            .confirmationDialog(
                "退出登录会清除本机令牌，但不会删除服务器数据。",
                isPresented: $showLogoutConfirm,
                titleVisibility: .visible
            ) {
                Button("退出登录", role: .destructive) {
                    Task {
                        await model.logout()
                        if !inTab { dismiss() }
                    }
                }
                Button("取消", role: .cancel) {}
            }
        }
    }

    private func saveAndTest() async {
        busy = true
        guard model.saveSettings(url: url, token: token) else {
            message = model.connectionMessage ?? "保存失败"
            busy = false
            return
        }
        url = model.serverURL
        message = await model.testConnection()
        busy = false
        if message?.hasPrefix("连接成功") == true {
            await model.bootstrap()
        }
    }
}
