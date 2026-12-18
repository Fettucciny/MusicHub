import SwiftUI
import UIKit

/// The app icon's colours: celadon silk (light) and the deep fold of the same silk (dark).
enum Theme {
    /// The screen behind everything, top to bottom.
    static let top = dynamic(light: 0xE6EDF1, dark: 0x263540)
    static let bottom = dynamic(light: 0xBFD0DA, dark: 0x111A22)
    /// A grouped list's rows (Settings, Activity, Search) on top of it.
    static let row = dynamic(light: 0xF4F8FA, dark: 0x2D3D48)

    private static func dynamic(light: UInt32, dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? color(dark) : color(light) })
    }

    private static func color(_ hex: UInt32) -> UIColor {
        UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
    }
}

struct ThemeBackground: View {
    var body: some View {
        LinearGradient(colors: [Theme.top, Theme.bottom], startPoint: .top, endPoint: .bottom)
            .ignoresSafeArea()
    }
}

extension View {
    /// A list, form or scroll view on the app's celadon background.
    func themed() -> some View {
        scrollContentBackground(.hidden)
            .background { ThemeBackground() }
    }
}
