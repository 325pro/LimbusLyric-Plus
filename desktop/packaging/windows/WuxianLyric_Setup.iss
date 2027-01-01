; WuxianLyric (无限歌词) v3.0.0 — Official Windows Inno Setup Installer
; Supports silent in-place auto-updates launched by wuxian_lyric.updater.app_updater:
;   /SILENT /SUPPRESSMSGBOXES /NORESTART /DIR=<dir> /LIMBUSAUTOUPDATE=1

#ifndef MyAppName
  #define MyAppName "无限歌词 WuxianLyric"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "3.0.0"
#endif
#ifndef MyAppNumericVersion
  #define MyAppNumericVersion "3.0.0.0"
#endif
#ifndef MyAppPublisher
  #define MyAppPublisher "WuxianLyric"
#endif
#ifndef MyAppExeName
  #define MyAppExeName "WuxianLyric.exe"
#endif
#ifndef PayloadDir
  #define PayloadDir "..\..\dist\WuxianLyric"
#endif
#ifndef OutDir
  #define OutDir "..\..\dist"
#endif
#ifndef OutputBaseFilename
  #define OutputBaseFilename "WuxianLyric-v3.0.0-win64-Setup"
#endif

[Setup]
AppId={{44D0F2D8-2C7B-4B24-91E6-911CBA2CB4C7}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppComments=无限歌词 WuxianLyric — 跨平台三形态全屏艺术字 / 经典桌面歌词 / 灵动岛歌词提词器
DefaultDirName={localappdata}\Programs\WuxianLyric
UsePreviousAppDir=yes
AppendDefaultDirName=no
DefaultGroupName=WuxianLyric
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#OutDir}
OutputBaseFilename={#OutputBaseFilename}
#ifdef SetupIcon
SetupIconFile={#SetupIcon}
#endif
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=yes
CloseApplicationsFilter=*.exe,*.dll,*.pyd
RestartApplications=no
SetupLogging=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
VersionInfoVersion={#MyAppNumericVersion}
VersionInfoProductName={#MyAppName}
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=无限歌词 WuxianLyric v{#MyAppVersion} Windows 安装程序
VersionInfoProductTextVersion={#MyAppVersion}

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl"

[LangOptions]
LanguageName=简体中文
LanguageID=$0804
LanguageCodePage=936

[Messages]
SetupAppTitle=无限歌词 WuxianLyric
SetupWindowTitle=无限歌词 WuxianLyric 安装与更新
UninstallAppTitle=卸载
UninstallAppFullTitle=%1 卸载
ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonFinish=完成(&F)
WelcomeLabel1=欢迎使用 [name] 安装向导
WelcomeLabel2=即将在您的计算机上安装 [name/ver]。%n%n安装过程会自动更新核心程序并保留您的本地配置与日志。
WizardSelectDir=选择安装位置
WizardReady=准备安装
WizardInstalling=正在安装
FinishedHeadingLabel=[name] 安装完成
FinishedLabel=[name] 已安装到您的计算机，点击「完成」即可启动无限歌词。
RunEntryExec=启动 %1

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "快捷方式："; Flags: checkedonce

[InstallDelete]
; Clean stale PyInstaller _internal runtime from prior versions (e.g., v2.x PyQt5 -> v3.0 PySide6)
Type: filesandordirs; Name: "{app}\_internal"
; Remove legacy v2.x executable and old LimbusLyric shortcuts on upgrade
Type: files; Name: "{app}\LimbusLyric.exe"
Type: files; Name: "{autoprograms}\LimbusLyric.lnk"
Type: files; Name: "{autodesktop}\LimbusLyric.lnk"

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__,*.pyc,*.log"

[Icons]
Name: "{autoprograms}\无限歌词 WuxianLyric"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\无限歌词 WuxianLyric"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动无限歌词 WuxianLyric"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Flags: nowait; Check: IsAutoUpdateRelaunch

[Code]
function IsAutoUpdateRelaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:LIMBUSAUTOUPDATE|0}') = '1');
end;

function CleanInstallDir(Value: String): String;
var
  Previous: String;
begin
  Result := Trim(RemoveQuotes(Trim(Value)));
  repeat
    Previous := Result;
    Result := RemoveBackslashUnlessRoot(Previous);
  until Result = Previous;
end;

function InitializeSetup: Boolean;
begin
  if WizardSilent then
    Sleep(800);
  Result := True;
end;

procedure InitializeWizard();
var
  CustomDir, Candidate: String;
  LastDirBytes: AnsiString;
begin
  CustomDir := CleanInstallDir(ExpandConstant('{param:DIR|}'));
  if CustomDir <> '' then
  begin
    WizardForm.DirEdit.Text := CustomDir;
    Exit;
  end;
  if LoadStringFromFile(ExpandConstant('{localappdata}\LimbusLyric\last_install_dir.txt'), LastDirBytes) then
  begin
    Candidate := CleanInstallDir(Utf8Decode(LastDirBytes));
    if (Candidate <> '') and (ExtractFileDrive(Candidate) <> '') and
       (FileExists(AddBackslash(Candidate) + '{#MyAppExeName}') or FileExists(AddBackslash(Candidate) + 'LimbusLyric.exe')) then
    begin
      WizardForm.DirEdit.Text := Candidate;
      Exit;
    end;
  end;
end;

function ReplaceBundleFile(Source, Target: String; Flags: Cardinal): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';

procedure RepairLegacyBootstrap(AppDir: String);
var
  ScriptPath, TempPath, Content: String;
  Original: AnsiString;
begin
  if CompareText(ExtractFileName(AppDir), 'LimbusLyric') <> 0 then Exit;
  ScriptPath := AddBackslash(ExtractFileDir(AppDir)) + 'tools\_bootstrap_and_launch.ps1';
  if not FileExists(ScriptPath) then Exit;
  if not LoadStringFromFile(ScriptPath, Original) then Exit;
  Content := Utf8Decode(Original);
  if Utf8Encode(Content) <> Original then Exit;
  if StringChangeEx(Content, 'LimbusLyric\LimbusLyric.exe', 'LimbusLyric\WuxianLyric.exe', True) = 0 then Exit;
  TempPath := ScriptPath + '.v311.tmp';
  if FileExists(TempPath) then Exit;
  try
    if SaveStringToFile(TempPath, Utf8Encode(Content), False) then
      if not ReplaceBundleFile(TempPath, ScriptPath, 1) then
        Log('Could not replace legacy launcher; original retained.');
  finally
    if FileExists(TempPath) then DeleteFile(TempPath);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  OldRunVal: String;
  AppDir: String;
  ExeCmd: String;
begin
  if CurStep = ssPostInstall then
  begin
    AppDir := ExpandConstant('{app}');
    try
      RepairLegacyBootstrap(AppDir);
    except
      Log('Legacy launcher repair skipped: ' + GetExceptionMessage);
    end;
    ForceDirectories(ExpandConstant('{localappdata}\LimbusLyric'));
    SaveStringToFile(ExpandConstant('{localappdata}\LimbusLyric\last_install_dir.txt'), Utf8Encode(AppDir), False);

    if RegQueryStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'LimbusLyric', OldRunVal) then
    begin
      ExeCmd := '"' + AddBackslash(AppDir) + '{#MyAppExeName}" --minimized';
      RegWriteStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'WuxianLyric', ExeCmd);
      RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'LimbusLyric');
    end;
  end;
end;
