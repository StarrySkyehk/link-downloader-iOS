; 链接解析下载器 安装包（Inno Setup 6）
; 由 tools/build_release.py 指定本次目录、版本和打包标记
; 先运行 PyInstaller 生成 dist\链接解析下载器，再打成安装包 dist\installer\LinkDownloader-x.y.z-windows-setup.exe
;
; 装在当前用户的 %LOCALAPPDATA%\Programs 下，不需要管理员权限。
; 设置、历史记录、登录信息、头像、日志在 %APPDATA%\VideoDownloader，卸载时保留（重装后还在）。

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppName "链接解析下载器"
; exe 用英文名：exe 文件名是中文时，部分电脑一启动约 5 秒就闪退（GitHub #5、#21），改成英文就好。
; 快捷方式、开始菜单、卸载列表里显示的名字照旧是 AppName（中文）
#define AppExe "LinkDownloader.exe"
; 2.7.0 及以前的 exe 名：升级时删掉
#define OldExe "链接解析下载器.exe"
#ifndef SrcDir
#define SrcDir "dist\链接解析下载器"
#endif
; 升级时删不掉的旧文件先挪到这里（见 [Code] 的 ClearOld），下次升级或卸载时删
#define AsideDir "旧版文件（可以删除）"
; 和软件里的 APP_ID（app\gui.py）一致：系统通知最上面显示软件名、任务栏把固定的图标和打开的窗口认成同一个，都靠它
#define AppUserModelID "VideoDownloader.App"

[Setup]
; AppId 不要改：升级安装靠它认出是同一个软件
AppId={{6F1E3C5A-8B2D-4C7E-9A41-2D5B7E0C9F13}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=MoyerZhang-Claude
AppPublisherURL=https://github.com/MoyerZhang-Claude/link-downloader
AppSupportURL=https://github.com/MoyerZhang-Claude/link-downloader/issues
AppUpdatesURL=https://github.com/MoyerZhang-Claude/link-downloader/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist\installer
OutputBaseFilename=LinkDownloader-{#AppVersion}-windows-setup
SetupIconFile=app\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; 升级时如果软件开着，先关掉它（托盘里的也算）。只关自己的：默认会把占着任何一个 DLL 的程序都强行关掉，
; 包括用户正在看视频的播放器；被它们占着的旧文件由 [Code] 的 ClearOld 挪开，不用关
CloseApplications=force
CloseApplicationsFilter={#AppExe},{#OldExe},pan-engine.exe
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
#ifdef BuildStamp
VersionInfoDescription={#AppName} {#BuildStamp}
#endif

[Languages]
Name: "chs"; MessagesFile: "installer\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "快捷方式："

[Files]
; 只装程序本身；就算 dist 文件夹里有旧版留下的个人数据，也不会打进安装包
Source: "{#SrcDir}\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SrcDir}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SrcDir}\ffmpeg\*"; DestDir: "{app}\ffmpeg"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; 升级时清掉上一版的程序文件，避免新旧文件混在一起
Type: filesandordirs; Name: "{app}\_internal"
Type: files; Name: "{app}\{#OldExe}"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\{#AsideDir}"

[Icons]
; 带上 AppUserModelID：系统通知最上面才显示「链接解析下载器」和图标（没有的话显示 VideoDownloader.App）
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "{#AppUserModelID}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "现在打开{#AppName}"; Flags: nowait postinstall skipifsilent
; 软件内更新是静默安装（/SILENT，只显示进度）：装完直接打开新版
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
; 卸载前先结束从安装文件夹里运行的程序（软件本身、网盘引擎、ffmpeg 等）。按路径找、不按进程名，
; 别处同名的程序（比如另一份解压版）不会被关掉。命令参数由 [Code] 里的 KillArgs 生成。
; RunOnceId 不要改：2.7.0 及以前在卸载记录里留了两条按进程名结束的命令（taskkill /im，会把别处同名的也关掉）。
; 卸载记录里同一个 RunOnceId 只执行最新的一条，所以用同样的两个 RunOnceId 把它们都盖掉（两条命令是一样的）。
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "{code:KillArgs}"; Flags: runhidden; RunOnceId: "KillApp"
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "{code:KillArgs}"; Flags: runhidden; RunOnceId: "KillEngine"

[Messages]
chs.WelcomeLabel2=将在你的电脑上安装 [name/ver]。%n%n一个输入框，解析视频和网盘分享链接。%n%n设置、历史记录和登录信息保存在你的用户数据文件夹里，以后升级或重装都不会丢。
; 文件写不进去时弹的窗口：先说怎么办（原来只有一句「MoveFile 失败；错误代码 5。拒绝访问」，用户只好点「跳过」，装完打不开）
chs.ErrorRenamingTemp=这个文件写不进去，多半是杀毒软件（360、火绒、电脑管家等）正在检查或者拦截它。%n%n请先点「重试」；还不行，就退出杀毒软件再点「重试」。%n不要点「跳过」：少了文件，软件会打不开。%n%n系统给的原因：
chs.ErrorCreatingTemp=这个文件写不进去，多半是杀毒软件（360、火绒、电脑管家等）正在检查或者拦截它。%n%n请先点「重试」；还不行，就退出杀毒软件再点「重试」。%n不要点「跳过」：少了文件，软件会打不开。%n%n系统给的原因：
chs.ErrorReplacingExistingFile=旧版的这个文件换不掉：杀毒软件正在检查它，或者有别的程序占着它。%n%n请等几秒再点「重试」；还不行，就退出杀毒软件，或者重启电脑再安装。%n不要点「跳过」：新旧文件混在一起，软件会打不开。%n%n系统给的原因：

[Code]
// powershell.exe 的参数：结束从安装文件夹里运行的所有程序（软件本身、网盘引擎、ffmpeg 等，新旧 exe 名都算）。
// 只认路径在安装文件夹里的进程，不按进程名：别处的同名程序（另一份解压版、别的软件的 ffmpeg）不会被误杀。
// 跳过 unins*：卸载时卸载程序自己也在安装文件夹里。
// 升级（PrepareToInstall）和卸载（[UninstallRun]）都用它。
function KillArgs(Param: String): String;
var
  Dir, Q: String;
begin
  Dir := ExpandConstant('{app}');
  Q := '''';
  StringChangeEx(Dir, Q, Q + Q, True);   // PowerShell 单引号字符串里的 ' 要写两遍
  // Escape：文件夹名里的 [ ] 不能当通配符
  Result := '-NoProfile -NonInteractive -Command "Get-Process | Where-Object Path -like ([WildcardPattern]::Escape(' +
            Q + Dir + Q + ') + ' + Q + '\*' + Q + ') | Where-Object Name -notlike ' + Q + 'unins*' + Q +
            ' | Stop-Process -Force -ErrorAction SilentlyContinue"';
end;

// 升级前：先结束从安装文件夹里运行的程序，再去掉旧文件的只读属性。
// 否则 [InstallDelete] 删旧的 _internal 时会报「MoveFile 失败，错误代码 5，拒绝访问」。
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  if not DirExists(ExpandConstant('{app}')) then
    Exit;
  Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), KillArgs(''), '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\attrib.exe'), '-R "' + ExpandConstant('{app}') + '\*" /S /D', '', SW_HIDE,
       ewWaitUntilTerminated, ResultCode);
  Sleep(300);
end;

// 清掉旧版的程序文件：能删就删；正被别的程序占着的删不掉，但是可以挪走。
// 2.7.1 及以前，从软件里打开的播放器会顺带加载 _internal 里的几个 DLL，它还开着就删不掉，安装就报「错误代码 5，拒绝访问」。
procedure ClearOld(const Dir, Aside: String);
var
  Rec: TFindRec;
  Path: String;
begin
  if not FindFirst(Dir + '\*', Rec) then
    Exit;
  try
    repeat
      Path := Dir + '\' + Rec.Name;
      if (Rec.Name = '.') or (Rec.Name = '..') or (Rec.Attributes and $400 <> 0) then   // $400：指向别处的链接，不跟进去
        Continue;
      if Rec.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
        ClearOld(Path, Aside)
      else if not DeleteFile(Path) then
      begin
        ForceDirectories(Aside);
        if RenameFile(Path, GenerateUniqueName(Aside, '.old')) then
          Log('Moved aside: ' + Path);
      end;
    until not FindNext(Rec);
  finally
    FindClose(Rec);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Aside: String;
begin
  if CurStep <> ssInstall then
    Exit;
  Aside := ExpandConstant('{app}\{#AsideDir}');
  DelTree(Aside, True, True, True);
  ClearOld(ExpandConstant('{app}\_internal'), Aside);
end;
