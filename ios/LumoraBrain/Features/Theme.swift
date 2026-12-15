import SwiftUI
import UIKit

/// Colours from design/ios-mockups/theme.css and v3.css (light / dark pairs).
enum Palette {
    static let accent = dynamic(0x5856D6, 0x7D6CFF)
    static let accent2 = dynamic(0x8E6CFF, 0x9A6CFF)
    static let done = dynamic(0x30B0A0, 0x3DDC97)
    static let doneBg = Color(UIColor { $0.userInterfaceStyle == .dark
        ? UIColor(red: 61 / 255, green: 220 / 255, blue: 151 / 255, alpha: 0.13)
        : UIColor(hex: 0xE2F5EF) })
    static let doneInk = dynamic(0x1F8F7F, 0x3DDC97)
    static let warn = dynamic(0xFF9500, 0xFFB547)
    static let warnBg = dynamic(0xFFF3E0, 0x2A2316)
    static let sleepTop = dynamic(0xE6E4FF, 0x120F2B)
    static let sleepLabel = dynamic(0x5856D6, 0x9A92D6)
    static let track = dynamic(0xE5E5EA, 0x262A36)
    static let card = Color(UIColor.secondarySystemGroupedBackground)
    static let page = Color(UIColor.systemGroupedBackground)

    static var accentGradient: LinearGradient {
        LinearGradient(colors: [accent, accent2], startPoint: .topLeading, endPoint: .bottomTrailing)
    }

    static var wakeGradient: LinearGradient {
        LinearGradient(colors: [Color(UIColor(hex: 0xFFC04D)), Color(UIColor(hex: 0xFF8A3D))],
                       startPoint: .topLeading, endPoint: .bottomTrailing)
    }

    private static func dynamic(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? UIColor(hex: dark) : UIColor(hex: light) })
    }
}

extension UIColor {
    convenience init(hex: UInt32) {
        self.init(
            red: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: 1
        )
    }
}

struct CardBackground: ViewModifier {
    func body(content: Content) -> some View {
        content
            .padding(16)
            .background(Palette.card, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
    }
}

extension View {
    func lumoraCard() -> some View { modifier(CardBackground()) }
}

enum Clock {
    static let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .current

    static var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = shanghai
        calendar.locale = Locale(identifier: "zh_CN")
        calendar.firstWeekday = 2
        return calendar
    }

    static func format(_ date: Date, _ pattern: String) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.timeZone = shanghai
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }

    static func hm(_ date: Date) -> String { format(date, "HH:mm") }

    /// "7:35" style duration from minutes.
    static func duration(_ minutes: Int) -> String {
        "\(minutes / 60):" + String(format: "%02d", minutes % 60)
    }

    static func dayKey(_ date: Date) -> String { format(date, "yyyy-MM-dd") }

    static func date(fromDayKey key: String) -> Date? {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = shanghai
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.date(from: key)
    }

    static func iso(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }
}
