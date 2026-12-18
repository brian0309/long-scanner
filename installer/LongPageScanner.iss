; Long Page Scanner -- Inno Setup installer script
;
; Built by GitHub Actions (.github/workflows/release.yml) from the
; PyInstaller single-file exe in dist\. To build locally instead:
;   1. pyinstaller --onefile --noconsole --icon assets\logo.ico `
;        --add-data "assets\logo.png;assets" --add-data "assets\help1.png;assets" `
;        --add-data "assets\help2.png;assets" --name LongPageScanner main.py
;   2. "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\LongPageScanner.iss
; Override the version with:  ISCC.exe /DMyAppVersion=1.2.3 installer\LongPageScanner.iss
; All relative paths below are relative to this script's folder.

#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppName "Long Page Scanner"
#define MyAppExeName "LongPageScanner.exe"
#define MyAppPublisher "brian0309"

[Setup]
; Stable AppId (uuid5 of the repo URL) -- never change, so upgrades replace cleanly
AppId={{4912FCB4-7311-592A-8E10-93F10FCade67}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppSupportURL=https://github.com/brian0309/long-scanner
DefaultDirName={localappdata}\Programs\LongPageScanner
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\Output
OutputBaseFilename=LongPageScannerSetup
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
