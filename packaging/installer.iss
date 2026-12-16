; 卫戍助手 Inno Setup 6 安装包脚本（可选，若本机或 GitHub Actions 安装了 Inno Setup 可直接编译）
; 用法：ISCC /DMyAppVersion=0.1.0 packaging\installer.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.1.0"
#endif

#define MyAppName "卫戍助手"
#define MyAppExeName "卫戍助手.exe"
#define MyAppPublisher "ninimu"

[Setup]
AppId={{8E74A9D2-5C31-4B8F-9A63-2F1E7C84D5B0}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
; 默认安装到当前用户目录，免管理员权限且可直接读写小队存档；同时允许用户在向导中自由更换任意安装目录
DefaultDirName={localappdata}\Programs\{#MyAppName}
DisableDirPage=no
DirExistsWarning=auto
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\release
OutputBaseFilename=卫戍助手-Setup-v{#MyAppVersion}
SetupIconFile=..\assets\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加快捷方式："

[Files]
; 保留用户已有的 ocr_fix.json / 存档文件，覆盖更新其余程序文件
Source: "..\dist\卫戍助手\ocr_fix.json"; DestDir: "{app}"; Flags: onlyifdoesntexist
Source: "..\dist\卫戍助手\*"; DestDir: "{app}"; Excludes: "ocr_fix.json,squads.json,settings.json,observatory.json,name_cache.json"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
