import SwiftUI

extension Color {
    init(hex: UInt32, alpha: Double = 1.0) {
        let r = Double((hex >> 16) & 0xFF) / 255.0
        let g = Double((hex >> 8) & 0xFF) / 255.0
        let b = Double(hex & 0xFF) / 255.0
        self.init(.sRGB, red: r, green: g, blue: b, opacity: alpha)
    }
}

struct AppPalette {
    let dark: Bool
    let bg: Color
    let surface: Color
    let surface2: Color
    let sidebar: Color
    let brand: Color
    let primary: Color
    let onPrimary: Color
    let accent: Color
    let text: Color
    let text2: Color
    let text3: Color
    let text4: Color
    let border: Color
    let borderStrong: Color
    let ok: Color
    let err: Color
    let subtle: Color
    let selected: Color
    let tintAccent: Color
    let tooltip: Color
    let onTooltip: Color

    static let light = AppPalette(
        dark: false,
        bg: Color(hex: 0xF5F4EF),
        surface: Color(hex: 0xFFFFFF),
        surface2: Color(hex: 0xF0EEE6),
        sidebar: Color(hex: 0xEDEBE3),
        brand: Color(hex: 0xD97757),
        primary: Color(hex: 0x1F1E1D),
        onPrimary: Color(hex: 0xFFFFFF),
        accent: Color(hex: 0xC6613F),
        text: Color(hex: 0x141413),
        text2: Color(hex: 0x474642),
        text3: Color(hex: 0x73726C),
        text4: Color(hex: 0x9C9B94),
        border: Color(hex: 0x141413, alpha: 0.09),
        borderStrong: Color(hex: 0x141413, alpha: 0.18),
        ok: Color(hex: 0x2E7D32),
        err: Color(hex: 0xC63A29),
        subtle: Color(hex: 0x141413, alpha: 0.05),
        selected: Color(hex: 0x141413, alpha: 0.07),
        tintAccent: Color(hex: 0xC6613F, alpha: 0.12),
        tooltip: Color(hex: 0x1F1E1D),
        onTooltip: Color(hex: 0xF5F4EF)
    )

    static let darkDefault = AppPalette(
        dark: true,
        bg: Color(hex: 0x21201E),
        surface: Color(hex: 0x2B2A27),
        surface2: Color(hex: 0x34332F),
        sidebar: Color(hex: 0x1A1917),
        brand: Color(hex: 0xE08260),
        primary: Color(hex: 0xFAF9F5),
        onPrimary: Color(hex: 0x141413),
        accent: Color(hex: 0xE08260),
        text: Color(hex: 0xF5F4EF),
        text2: Color(hex: 0xC2C0B6),
        text3: Color(hex: 0x9C9A90),
        text4: Color(hex: 0x6D6B63),
        border: Color.white.opacity(0.10),
        borderStrong: Color.white.opacity(0.20),
        ok: Color(hex: 0x68B96E),
        err: Color(hex: 0xF0806E),
        subtle: Color.white.opacity(0.06),
        selected: Color.white.opacity(0.09),
        tintAccent: Color(hex: 0xE08260, alpha: 0.15),
        tooltip: Color(hex: 0x383733),
        onTooltip: Color(hex: 0xFAF9F5)
    )

    static let darkOled = AppPalette(
        dark: true,
        bg: Color.black,
        surface: Color(hex: 0x0E0E0D),
        surface2: Color(hex: 0x181816),
        sidebar: Color(hex: 0x070707),
        brand: Color(hex: 0xE08260),
        primary: Color(hex: 0xFAF9F5),
        onPrimary: Color(hex: 0x141413),
        accent: Color(hex: 0xE08260),
        text: Color(hex: 0xF5F4EF),
        text2: Color(hex: 0xC2C0B6),
        text3: Color(hex: 0x9C9A90),
        text4: Color(hex: 0x6D6B63),
        border: Color.white.opacity(0.11),
        borderStrong: Color.white.opacity(0.22),
        ok: Color(hex: 0x68B96E),
        err: Color(hex: 0xF0806E),
        subtle: Color.white.opacity(0.07),
        selected: Color.white.opacity(0.10),
        tintAccent: Color(hex: 0xE08260, alpha: 0.16),
        tooltip: Color(hex: 0x262624),
        onTooltip: Color(hex: 0xFAF9F5)
    )

    static func resolve(mode: String, systemScheme: ColorScheme, oled: Bool) -> AppPalette {
        let isDark: Bool
        switch mode {
        case "dark": isDark = true
        case "light": isDark = false
        default: isDark = (systemScheme == .dark)
        }
        if !isDark { return .light }
        return oled ? .darkOled : .darkDefault
    }
}

struct AppTypography {
    let mainScale: CGFloat
    let sideScale: CGFloat
    let generation: Int

    func sans(_ size: CGFloat, weight: Font.Weight = .regular, sidebar: Bool = false) -> Font {
        let s = size * (sidebar ? sideScale : mainScale)
        if let custom = AppFontStore.customPostScriptName(for: "sans") {
            return .custom(custom, size: s).weight(weight)
        }
        // Bundled VDSans if registered in Info.plist / CTFontManager
        let familyName: String
        switch weight {
        case .bold, .heavy, .black: familyName = "VDSans-Bold"
        case .semibold: familyName = "VDSans-SemiBold"
        case .medium: familyName = "VDSans-Medium"
        default: familyName = "VDSans-Regular"
        }
        if UIFont(name: familyName, size: s) != nil {
            return .custom(familyName, size: s)
        }
        return .system(size: s, weight: weight, design: .default)
    }

    func serif(_ size: CGFloat, weight: Font.Weight = .regular, sidebar: Bool = false) -> Font {
        let s = size * (sidebar ? sideScale : mainScale)
        if let custom = AppFontStore.customPostScriptName(for: "serif") {
            return .custom(custom, size: s).weight(weight)
        }
        if UIFont(name: "VDSerif-Regular", size: s) != nil {
            return .custom("VDSerif-Regular", size: s).weight(weight)
        }
        return .system(size: s, weight: weight, design: .serif)
    }

    func mono(_ size: CGFloat, weight: Font.Weight = .regular) -> Font {
        let s = size * mainScale
        if let custom = AppFontStore.customPostScriptName(for: "mono") {
            return .custom(custom, size: s).weight(weight)
        }
        return .system(size: s, weight: weight, design: .monospaced)
    }
}

private struct PaletteKey: EnvironmentKey {
    static let defaultValue: AppPalette = .light
}

private struct ShowTipsKey: EnvironmentKey {
    static let defaultValue: Bool = true
}

private struct AppTypographyKey: EnvironmentKey {
    static let defaultValue = AppTypography(mainScale: 1.0, sideScale: 1.0, generation: 0)
}

extension EnvironmentValues {
    var palette: AppPalette {
        get { self[PaletteKey.self] }
        set { self[PaletteKey.self] = newValue }
    }

    var showTips: Bool {
        get { self[ShowTipsKey.self] }
        set { self[ShowTipsKey.self] = newValue }
    }

    var typo: AppTypography {
        get { self[AppTypographyKey.self] }
        set { self[AppTypographyKey.self] = newValue }
    }
}
