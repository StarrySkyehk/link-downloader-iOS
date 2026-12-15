// 由 界面设计/gen_ios_icons.py 根据电脑版 app/icons.py 生成，请不要手改
import SwiftUI

/// 24×24 圆头细线图标与单色平台 Logo（和电脑版 / 安卓版同一套）
enum LineIcons {
    static let plus = "plus"
    static let menu = "menu"
    static let arrowLeft = "arrow_left"
    static let arrowUp = "arrow_up"
    static let arrowDown = "arrow_down"
    static let folder = "folder"
    static let clock = "clock"
    static let eyeOff = "eye_off"
    static let download = "download"
    static let cloud = "cloud"
    static let cloudUp = "cloud_up"
    static let settings = "settings"
    static let search = "search"
    static let zoomIn = "zoom_in"
    static let zoomOut = "zoom_out"
    static let rotate = "rotate"
    static let chevronDown = "chevron_down"
    static let chevronUp = "chevron_up"
    static let chevronRight = "chevron_right"
    static let chevronLeft = "chevron_left"
    static let check = "check"
    static let x = "x"
    static let pause = "pause"
    static let play = "play"
    static let stop = "stop"
    static let record = "record"
    static let trash = "trash"
    static let more = "more"
    static let sun = "sun"
    static let moon = "moon"
    static let monitor = "monitor"
    static let sidebar = "sidebar"
    static let external = "external"
    static let scissors = "scissors"
    static let image = "image"
    static let danmaku = "danmaku"
    static let qr = "qr"
    static let subtitles = "subtitles"
    static let fileText = "file_text"
    static let logOut = "log_out"
    static let help = "help"
    static let info = "info"
    static let alert = "alert"
    static let checkCircle = "check_circle"
    static let playCircle = "play_circle"
    static let refresh = "refresh"
    static let grid = "grid"
    static let list = "list"
    static let magnet = "magnet"
    static let clipboard = "clipboard"
    static let copy = "copy"
    static let globe = "globe"
    static let signal = "signal"
    static let bell = "bell"
    static let cube = "cube"
    static let user = "user"
    static let lock = "lock"
    static let link = "link"
    static let film = "film"
    static let tv = "tv"
    static let keyboard = "keyboard"
    static let type = "type"
    static let chat = "chat"
    static let heart = "heart"
    static let github = "github"
    static let edit = "edit"
    static let folderMove = "folder_move"
    static let folderPlus = "folder_plus"
    static let star = "star"
    static let music = "music"
    static let game = "game"
    static let book = "book"
    static let camera = "camera"
    static let cap = "cap"
    static let bookmark = "bookmark"
    static let coffee = "coffee"
    static let plane = "plane"
    static let dumbbell = "dumbbell"
    static let food = "food"
    static let paw = "paw"
    static let palette = "palette"
    static let code = "code"
    static let mic = "mic"
    static let leaf = "leaf"
    static let flame = "flame"
    static let gift = "gift"
    static let home = "home"
    static let car = "car"
    static let smile = "smile"
    static let sparkle = "sparkle"
    static let trophy = "trophy"
    static let news = "news"
    static let moonStar = "moon_star"

    // 平台 Logo（单色模板渲染，颜色由主题决定）
    static let brandBilibili = "brand_bilibili"
    static let brandX = "brand_x"
    static let brandYoutube = "brand_youtube"
    static let brandDouyin = "brand_douyin"
    static let brandKuaishou = "brand_kuaishou"
    static let brandChannels = "brand_channels"
    static let brandBaidupan = "brand_baidupan"
    static let brandQuark = "brand_quark"
    static let brand123pan = "brand_123pan"
    static let brandMega = "brand_mega"
    static let brandPikpak = "brand_pikpak"
    static let brandTelegram = "brand_telegram"

    /// 新建分区时可以选的图标（和电脑版同一个图标库）
    static let sectionIcons: [String] = ["folder", "star", "heart", "bookmark", "music", "film", "tv", "game", "camera", "mic", "book", "cap", "news", "code", "palette", "sparkle", "trophy", "gift", "smile", "paw", "leaf", "flame", "coffee", "food", "dumbbell", "plane", "car", "home", "globe", "moon_star"]

    static let knownNames: Set<String> = ["plus", "menu", "arrow_left", "arrow_up", "arrow_down", "folder", "clock", "eye_off", "download", "cloud", "cloud_up", "settings", "search", "zoom_in", "zoom_out", "rotate", "chevron_down", "chevron_up", "chevron_right", "chevron_left", "check", "x", "pause", "play", "stop", "record", "trash", "more", "sun", "moon", "monitor", "sidebar", "external", "scissors", "image", "danmaku", "qr", "subtitles", "file_text", "log_out", "help", "info", "alert", "check_circle", "play_circle", "refresh", "grid", "list", "magnet", "clipboard", "copy", "globe", "signal", "bell", "cube", "user", "lock", "link", "film", "tv", "keyboard", "type", "chat", "heart", "github", "edit", "folder_move", "folder_plus", "star", "music", "game", "book", "camera", "cap", "bookmark", "coffee", "plane", "dumbbell", "food", "paw", "palette", "code", "mic", "leaf", "flame", "gift", "home", "car", "smile", "sparkle", "trophy", "news", "moon_star", "brand_bilibili", "brand_x", "brand_youtube", "brand_douyin", "brand_kuaishou", "brand_channels", "brand_baidupan", "brand_quark", "brand_123pan", "brand_mega", "brand_pikpak", "brand_telegram"]

    static func named(_ name: String?) -> String {
        guard let name, knownNames.contains(name) else { return folder }
        return name
    }
}

struct LIcon: View {
    let name: String
    var tint: Color
    var size: CGFloat = 20

    init(_ name: String, tint: Color, size: CGFloat = 20) {
        self.name = name
        self.tint = tint
        self.size = size
    }

    var body: some View {
        Image(LineIcons.named(name))
            .renderingMode(.template)
            .resizable()
            .aspectRatio(contentMode: .fit)
            .foregroundStyle(tint)
            .frame(width: size, height: size)
    }
}
