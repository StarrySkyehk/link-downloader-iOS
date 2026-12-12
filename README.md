# 链接解析下载器 · iOS 版

原生 **iOS 16+ SwiftUI** 链接解析与下载客户端，基于开源项目 [MoyerZhang-Claude/link-downloader](https://github.com/MoyerZhang-Claude/link-downloader)（GPL-3.0）移植与适配。

> [!NOTE]
> 本仓库专注于 **iOS / iPadOS（iPhone / iPad）** 客户端移植与构建。如需 **Windows 电脑版** 或 **Android 安卓版**，请前往原版上游仓库：[MoyerZhang-Claude/link-downloader](https://github.com/MoyerZhang-Claude/link-downloader)。

## 核心特性

- **原生 SwiftUI 体验**：支持 iOS 16+，提供 **浅色（Light）/ 深色（Dark）/ OLED 纯黑** 三套主题，涵盖首页解析、多选剧集、评论抓取、历史与分类管理、头像裁剪及系统「共享」扩展唤起。
- **内嵌 Python 3.13 解析核心**：集成 `Python.xcframework`（`beeware/Python-Apple-support`）与 `JavaScriptCore`，复用上游 `app/` 解析核心及 `yt-dlp`、`yt-dlp-ejs`，支持多平台视频与图文内容解析。
- **进程内 Go 引擎（`PanEngine.xcframework`）**：支持百度网盘、夸克网盘、123 云盘、Mega 网盘分享下载，以及 Telegram 频道/群组（MTProto）与磁力链接 / `.torrent` 种子下载。
- **原生媒体处理与隐私安全**：
  - 基于 `AVFoundation` / `VideoToolbox` 实现 TS→MP4 无损封装与 60/120fps 弹幕烧录。
  - 使用系统 `Keychain` + `CryptoKit` 加密保存登录凭据与 Cookie。
  - 文件保存至 `Documents/链接解析下载器/`，支持一键写入系统相册。

## 支持平台与资源类型

- **视频与图文平台**：B站（支持登录大会员画质、分P/合集/弹幕与字幕）、抖音、快手、YouTube、X (Twitter)、TikTok、小红书、Instagram 及 `yt-dlp` 支持的上千个网站。
- **网盘分享**：百度网盘、夸克网盘、123 云盘、Mega。
- **其他协议**：Telegram 公开/已加入私有频道与群组文件、Magnet 磁力链接与 `.torrent` 种子。

## 下载与安装（iOS）

1. 前往本仓库的 [Releases](https://github.com/StarrySkyehk/link-downloader-iOS/releases)（或 GitHub Actions 构建产物）下载最新的未签名安装包 `LinkDownloader-x.y.z-ios.ipa`。
2. 使用以下任意工具重签名并安装到 iPhone / iPad（需 iOS 16.0 及以上系统）：
   - **AltStore / SideStore**
   - **Sideloadly**
   - **TrollStore**（若设备环境支持）
   - **本地 Xcode**
3. 若使用个人 Apple ID 自签安装，首次打开前请前往设备 **设置 > 通用 > VPN 与设备管理** 中信任对应的开发者证书。

## 仓库目录结构

```text
.
├── ios/                    # 原生 iOS 16+ SwiftUI 工程源码、桥接层、构建脚本与单元测试
│   ├── LinkDownloader/     # App 入口、Core 桥接、Models、SwiftUI Views 与资源文件
│   ├── LinkDownloaderTests/# XCTest 单元测试
│   ├── python/             # iOS 端 Python 桥接脚本
│   ├── scripts/            # 依赖准备、Go XCFramework 编译与 IPA 打包脚本
│   └── project.yml         # XcodeGen 工程配置文件
├── app/                    # 共享 Python 解析核心与业务模块
├── pan/                    # Go 网盘 / Telegram / BT 下载引擎（含 pan-ios 导出层）
├── android/                # 上游 Android 版源码（保留自上游仓库）
└── .github/workflows/      # GitHub Actions 自动化测试与 macOS IPA 构建工作流
