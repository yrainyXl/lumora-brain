import SwiftUI

@main
struct LumoraBrainApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var model = AppModel()
    @StateObject private var sleep = SleepStore()
    @StateObject private var reading = ReadingStore()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .environmentObject(sleep)
                .environmentObject(reading)
                .task {
                    sleep.clientProvider = { [weak model] in model?.featureClient() }
                    reading.clientProvider = { [weak model] in model?.featureClient() }
                    #if DEBUG
                    DemoData.applyIfRequested(sleep: sleep, reading: reading)
                    #endif
                    await model.bootstrap()
                    await sleep.sync()
                }
        }
    }
}
