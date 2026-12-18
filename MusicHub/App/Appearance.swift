import SwiftUI

/// Light or dark: dark unless changed in Settings (or following the iPhone, if chosen).
enum Appearance: String, CaseIterable {
    case dark, light, system

    static let key = "appearance"

    var label: String {
        switch self {
        case .dark: "Dark"
        case .light: "Light"
        case .system: "Like iPhone"
        }
    }

    var scheme: ColorScheme? {
        switch self {
        case .dark: .dark
        case .light: .light
        case .system: nil
        }
    }
}
