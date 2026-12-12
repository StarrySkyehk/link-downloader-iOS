import Foundation

/// 首页问候语（和电脑版 app/greetings.py、安卓版 Greetings.kt 同一套规则）。
enum Greetings {
    private static let weekChars = Array("一二三四五六日")

    private struct Period {
        let from: Int
        let to: Int
        let id: String
        let texts: [String]
    }

    private static let periods: [Period] = [
        Period(from: 0, to: 5, id: "midnight", texts: ["夜深了，{n}", "还没睡呀，{n}？", "夜猫子，你好呀", "熬夜看视频？早点休息哦，{n}"]),
        Period(from: 5, to: 9, id: "morning", texts: ["早上好，{n}", "早安，{n}", "{n}，今天起得真早", "新的一天，从一杯咖啡开始"]),
        Period(from: 9, to: 11, id: "forenoon", texts: ["上午好，{n}", "早上好，{n}", "{n}，上午好呀"]),
        Period(from: 11, to: 13, id: "noon", texts: ["中午好，{n}", "午饭吃了吗，{n}？", "午休时间到啦，{n}"]),
        Period(from: 13, to: 17, id: "afternoon", texts: ["下午好，{n}", "来杯下午茶吧，{n}", "{n}，下午好呀"]),
        Period(from: 17, to: 19, id: "dusk", texts: ["傍晚好，{n}", "辛苦一天了，{n}", "{n}，忙完了吗？"]),
        Period(from: 19, to: 23, id: "evening", texts: ["晚上好，{n}", "今晚想看点什么，{n}？", "{n}，晚上好呀", "忙完了吗，{n}？"]),
        Period(from: 23, to: 24, id: "late", texts: ["夜深了，{n}", "还没睡呀，{n}？", "{n}，记得早点休息"]),
    ]

    private static let general = ["又见面了，{n}", "欢迎回来，{n}", "{n}，今天想下载点什么？", "有什么好看的视频要存吗？", "你好呀，{n}"]

    private static let fixedHolidays: [(Int, Int, Int, [String])] = [
        (1, 1, 1, ["新年快乐，{n}", "元旦快乐，{n}"]),
        (2, 14, 1, ["情人节快乐，{n}"]),
        (4, 1, 1, ["愚人节快乐，{n}"]),
        (5, 1, 5, ["劳动节快乐，{n}", "五一快乐，{n}"]),
        (6, 1, 1, ["儿童节快乐，{n}"]),
        (10, 1, 7, ["国庆快乐，{n}", "国庆假期愉快，{n}"]),
        (10, 31, 1, ["万圣节快乐，{n}"]),
        (12, 24, 1, ["平安夜快乐，{n}"]),
        (12, 25, 1, ["圣诞快乐，{n}"]),
        (12, 31, 1, ["跨年快乐，{n}", "今年最后一天啦，{n}"]),
    ]

    private static let lunarDates: [String: [String]] = [
        "春节": ["2026-02-17", "2027-02-06", "2028-01-26", "2029-02-13", "2030-02-03"],
        "端午": ["2026-06-19", "2027-06-09", "2028-05-28", "2029-06-16", "2030-06-05"],
        "中秋": ["2026-09-25", "2027-09-15", "2028-10-03", "2029-09-22", "2030-09-12"],
    ]

    private static let lunarTexts: [String: [String]] = [
        "除夕": ["除夕快乐，{n}", "{n}，过年好"],
        "春节": ["新年快乐，{n}", "{n}，过年好", "春节快乐，{n}"],
        "端午": ["端午安康，{n}"],
        "中秋": ["中秋快乐，{n}", "{n}，月饼吃了吗？"],
    ]

    private static var lastGreeting = ""

    private static func fill(_ template: String, name: String) -> String {
        if !name.isEmpty {
            return template.replacingOccurrences(of: "{n}", with: name)
        }
        return template
            .replacingOccurrences(of: "，{n}", with: "")
            .replacingOccurrences(of: "{n}，", with: "")
            .replacingOccurrences(of: "{n}", with: "")
            .trimmingCharacters(in: CharacterSet(charactersIn: "，"))
    }

    private static func currentPeriod(for date: Date, cal: Calendar) -> Period {
        let hour = cal.component(.hour, from: date)
        return periods.first { hour >= $0.from && hour < $0.to } ?? periods[0]
    }

    private static func weekdayTexts(for date: Date, cal: Calendar) -> [String] {
        // Calendar weekday: 1 = Sunday, 2 = Monday ... 7 = Saturday -> 0 = Mon .. 6 = Sun
        let raw = cal.component(.weekday, from: date)
        let d = (raw + 5) % 7
        let ch = weekChars[d]
        var out = ["周\(ch)快乐，{n}", d < 6 ? "星期\(ch)快乐，{n}" : "星期天快乐，{n}"]
        if d == 0 {
            out.append("新的一周，加油，{n}")
        } else if d == 4 {
            out += ["周五啦，周末就要来了", "{n}，明天就是周末啦"]
        } else if d >= 5 {
            out += ["周末愉快，{n}", "难得周末，好好放松一下吧"]
        }
        return out
    }

    private static func holidayTexts(for date: Date, cal: Calendar) -> [String] {
        let today = cal.startOfDay(for: date)
        let year = cal.component(.year, from: today)
        var out: [String] = []
        for (month, day, span, texts) in fixedHolidays {
            if let start = cal.date(from: DateComponents(year: year, month: month, day: day)),
               let end = cal.date(byAdding: .day, value: span, to: start),
               today >= start && today < end {
                out += texts
            }
        }
        let fmt = DateFormatter()
        fmt.calendar = cal
        fmt.dateFormat = "yyyy-MM-dd"
        for (fest, dates) in lunarDates {
            for s in dates {
                guard let d0 = fmt.date(from: s) else { continue }
                if fest == "春节", let eve = cal.date(byAdding: .day, value: -1, to: d0), today == eve {
                    out += lunarTexts["除夕"] ?? []
                } else if let end = cal.date(byAdding: .day, value: fest == "春节" ? 7 : 1, to: d0),
                          today >= d0 && today < end {
                    out += lunarTexts[fest] ?? []
                }
            }
        }
        return out
    }

    static func slot(now: Date = Date()) -> String {
        let cal = Calendar.current
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        return "\(fmt.string(from: now))-\(currentPeriod(for: now, cal: cal).id)"
    }

    static func pick(name: String, now: Date = Date()) -> String {
        let n = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let cal = Calendar.current
        let holidays = holidayTexts(for: now, cal: cal)
        let pool: [String]
        if !holidays.isEmpty && Double.random(in: 0..<1) < 0.7 {
            pool = holidays
        } else {
            let pTexts = currentPeriod(for: now, cal: cal).texts
            let wTexts = weekdayTexts(for: now, cal: cal)
            pool = Array(repeating: pTexts, count: 3).flatMap { $0 }
                + Array(repeating: wTexts, count: 2).flatMap { $0 }
                + general
        }
        let filled = pool.map { fill($0, name: n) }
        let choices = filled.filter { $0 != lastGreeting }
        let chosen = (choices.isEmpty ? filled : choices).randomElement() ?? "你好"
        lastGreeting = chosen
        return chosen
    }
}
