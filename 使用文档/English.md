# Link Downloader · 链接解析下载器

[简体中文](../README.md) · [Download](https://github.com/MoyerZhang-Claude/link-downloader/releases/latest) · [First download](#first-download) · [Troubleshooting](#troubleshooting) · [Developer guide](Development.md)

Link Downloader is a free, open-source app for Windows and Android. Paste a share link to see the available video qualities, images or files, then choose what to save. You can also import a QR code from a screenshot or open a torrent file.

The interface is in Chinese. This guide pairs the labels you see with their English meanings. See [what changed in 2.9.7](#whats-new-in-297) or read the [full release notes in Chinese](../发布说明/2.9.7.md).

Use the app only for content you own or have explicit permission to download. Read the [terms and disclaimer](../README.md#使用条款与免责声明) before using it. DRM-protected content and material your account cannot access are unsupported.

## Install

Open the [latest release](https://github.com/MoyerZhang-Claude/link-downloader/releases/latest) and choose one file under **Assets**. Replace `x.x.x` with the version shown there.

| Platform | File | How to start |
| --- | --- | --- |
| Windows 10 or 11 | `LinkDownloader-x.x.x-windows-setup.exe` | Run the installer, then open **链接解析下载器** from Start. |
| Windows portable | `LinkDownloader-x.x.x-windows.zip` | Extract the whole archive into a new folder. Keep the support folders next to `LinkDownloader.exe` and run it. |
| Android 10 or newer, 64-bit ARM | `LinkDownloader-x.x.x-android.apk` | Open the APK on your phone. If prompted, check the source before allowing installation. |

The Windows editions share settings and sign-ins for the current Windows user. When updating the portable edition, extract the new archive into its own folder. [Community ports](../README.md#社区移植) for other systems have separate maintainers.

## First download

1. Open a single post, video or shared folder you can access. Use **分享 → 复制链接** (Share → Copy link). You can copy the whole share message, including the link and extraction code.
2. On Windows, paste into the main box and press **Enter**. On Android, tap the clipboard button or use the system Share menu and choose **链接解析下载器** or **解析下载**. The app reads the link and shows a result card. This step is called **解析**.
3. Pick **清晰度** (quality) for a video or tick the files you want in a shared folder. Select **下载** (Download). Open the **下载** page to track, pause or retry tasks.

| Where to look | Default location |
| --- | --- |
| Windows | `%USERPROFILE%\Downloads\链接解析下载器`. The folder button below the input box opens the current location. |
| Android videos and files | `Download/链接解析下载器` in the Files app. Look inside `网盘` for cloud shares, `BT 种子` for torrents and `Telegram` for Telegram downloads. |
| Android photo posts | Open Gallery and find the album under **链接解析下载器**. |

If you changed the destination, check **设置 → 下载** (Settings → Downloads). Windows can sort files into subfolders by site and creator.

## What you can import

- **Videos and photo posts.** Supported sites include Bilibili, Douyin, YouTube, X and Instagram. Available options vary by site and account. Look for **仅音频** (audio only), **字幕** (subtitles) and **封面** (cover). On Windows the scissors button lets you select a clip.
- **Cloud shares.** Baidu, Quark, 123 Cloud, MEGA and PikPak have different sign-in and storage requirements. **提取码** means the share's extraction code. Some services ask you to sign in before downloading even when you can browse the files. Some downloads temporarily save a copy to your own cloud storage. Check the [provider notes](功能说明.md#网盘分享) before starting a large batch.
- **QR images.** On Windows paste a screenshot with **Ctrl+V** or drag the image into the app. On Android select **+ → 扫二维码 / 识别图片** (Scan or choose an image). Enter any code printed next to the QR image if prompted. Keep account sign-in QR codes private.
- **Torrents and Telegram.** Paste a magnet link or use **+** to open a `.torrent` file. Telegram requires an in-app sign-in, including for public channels. Private messages and groups require access through your own account.

## What's new in 2.9.7

- **UC Drive (UC网盘)** supports sign-in with a QR code from UC Browser or through the UC website. Once signed in, you can download directly. If a share QR code contains only a link, enter the extraction code from the original message.
- **Xunlei Cloud Drive (迅雷云盘)** opens its own sign-in window. When the share cannot provide a download address, the app may need space to save a copy in `PanDL临时转存（可删除）`. Pausing keeps it for resumption. After completion or removal of the task, the app moves only its verified copy to the recycle bin. If it cannot verify ownership, it leaves the file in place and asks you to check it. It never empties the recycle bin.
- **Telegram** now lists photos and animations alongside videos, audio, voice notes, video messages and files. Choose **+ → 我的 Telegram 对话 → 私聊** (My Telegram chats → Private chats) to select an existing one-to-one conversation. You do not need a share link. The app leaves these chats out of link history and automatic Google Drive uploads. Their downloads remain visible on the device. Secret chats, expiring media and protected posts are unsupported.
- **History** supports **多选** (Select) in video and drive sections, including subfolders. **全选** (Select all) covers all pages of the current search or section. Deleting records leaves downloaded files intact.
- **Android** can remember collapsed sidebar sections and a preferred video quality under **设置 → 下载 → 默认清晰度**. For X sign-in, confirm camera use only on a trusted verification page. The app requests camera access separately for each check.

## Optional AI assistant

On Windows, open **设置 → AI 助手 → 准备并打开** (Settings → AI assistant → Prepare and open). Open the resulting folder in Codex or Claude Code. Review the configuration before enabling `link_downloader`. Try asking it to list qualities for a public video without downloading it.

Only share links and text you are comfortable sending to your AI tool. Use the main app for cloud drives, torrents, Telegram, live streams and playlists. See the [AI assistant guide](AI助手.md) for supported actions and sign-in settings.

## Troubleshooting

| What you see | What to try |
| --- | --- |
| **解析失败** (could not read the link) | Open the item in a browser to check that it is still available. Copy the link to the item itself, then select **重试** (Retry). |
| **去登录** (sign in) | Sign in to the provider inside the app. An existing browser session may be separate. Check whether your account can access the requested quality or file. |
| A video stopped after a restart | Open **下载** and resume the task. On Android check your Wi-Fi and mobile data settings. |
| A Windows error mentions FFmpeg | Check that the portable archive was completely extracted, including `ffmpeg` and its supporting files. Try a fresh copy from the release page and keep the exact error text if it happens again. |

For more help, see the [Chinese FAQ](新手帮助.md#常见问题) or [open an issue](https://github.com/MoyerZhang-Claude/link-downloader/issues). Include the OS, app version from **设置 → 关于** (Settings → About), reproduction steps, expected result and exact error. Use a public example if possible. Remove account details, cookies, private links, QR codes and extraction codes from screenshots and logs.

## Project

The Windows interface uses Python and PySide6. Android uses Kotlin, Compose and a shared Python core. A Go engine handles cloud shares, torrents and Telegram on both platforms. See the [developer guide](Development.md) to run the source or contribute a test.

[GPL-3.0 license](../LICENSE) · [Credits](../README.md#图标与致谢) · [Rights holder contact](../README.md#权利人联系)
