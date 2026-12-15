import Foundation
import UIKit
import UserNotifications

@MainActor
final class NotificationManager: ObservableObject {
    static let shared = NotificationManager()

    @Published private(set) var authorizationStatus: UNAuthorizationStatus = .notDetermined

    private let center = UNUserNotificationCenter.current()

    func refreshStatus() async {
        let settings = await center.notificationSettings()
        authorizationStatus = settings.authorizationStatus
    }

    @discardableResult
    func requestAuthorization() async -> UNAuthorizationStatus {
        do {
            _ = try await center.requestAuthorization(options: [.alert, .sound, .badge])
        } catch {
            // Permission refusal is not fatal: reminders stay visible in-app.
        }
        await refreshStatus()
        if authorizationStatus == .authorized || authorizationStatus == .provisional {
            UIApplication.shared.registerForRemoteNotifications()
        }
        return authorizationStatus
    }

    func registerForRemoteNotifications() {
        UIApplication.shared.registerForRemoteNotifications()
    }

    var statusLabel: String {
        switch authorizationStatus {
        case .authorized: return "已授权"
        case .denied: return "已拒绝（提醒页仍可使用）"
        case .provisional: return "临时授权"
        case .ephemeral: return "临时授权"
        case .notDetermined: return "未请求"
        @unknown default: return "未知"
        }
    }
}

extension Notification.Name {
    static let lumoraAPNSToken = Notification.Name("lumora.apns.token")
    static let lumoraAPNSError = Notification.Name("lumora.apns.error")
    static let lumoraOpenReminder = Notification.Name("lumora.open.reminder")
}

/// Routes a notification tap to the matching reminder.  The id is also written
/// to UserDefaults so a cold start (delegate fires before SwiftUI is ready)
/// still opens the right reminder once the model boots.
enum NotificationRouter {
    private static let pendingKey = "lumora.pendingReminderID"

    static func handle(userInfo: [AnyHashable: Any]) {
        guard let id = userInfo["reminder_id"] as? String, !id.isEmpty else { return }
        UserDefaults.standard.set(id, forKey: pendingKey)
        NotificationCenter.default.post(name: .lumoraOpenReminder, object: id)
    }

    static func consumePending() -> String? {
        guard let id = UserDefaults.standard.string(forKey: pendingKey), !id.isEmpty else {
            return nil
        }
        UserDefaults.standard.removeObject(forKey: pendingKey)
        return id
    }

    static func clearPending() {
        UserDefaults.standard.removeObject(forKey: pendingKey)
    }
}

final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        return true
    }

    func application(
        _ application: UIApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        let hex = deviceToken.map { String(format: "%02x", $0) }.joined()
        NotificationCenter.default.post(name: .lumoraAPNSToken, object: hex)
    }

    func application(
        _ application: UIApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        NotificationCenter.default.post(name: .lumoraAPNSError, object: error.localizedDescription)
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        NotificationRouter.handle(
            userInfo: response.notification.request.content.userInfo
        )
    }
}
