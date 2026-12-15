; ProfileHub — bộ cài một máy (không cần env, không cần key, database đi kèm).
; Dựng trên Windows:  iscc ProfileHub.iss
#define AppName "ProfileHub"
#define AppVersion "0.1.0"
#define AppExe "ProfileHub.exe"

[Setup]
AppId={{8C1D9F52-4E1B-4B7E-9C3B-7B2F0D2A9E11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=ProfileHub
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName=ProfileHub
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=ProfileHub-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile=AppIcon.ico
; The app runs its own PostgreSQL from the install folder, and the Windows Restart
; Manager refuses to upgrade a folder whose binaries are in use. We stop it ourselves.
CloseApplications=no
RestartApplications=no

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  RC: Integer;
  PgCtl: String;
  DataDir: String;
begin
  // {app} is wherever the person installed; hard-coding the default broke a custom folder.
  PgCtl := ExpandConstant('{app}\pgsql\bin\pg_ctl.exe');
  DataDir := ExpandConstant('{localappdata}\ProfileHub\pgdata');
  if FileExists(PgCtl) and DirExists(DataDir) then
    Exec(PgCtl, '-D "' + DataDir + '" stop -m fast', '', SW_HIDE, ewWaitUntilTerminated, RC);
  Result := '';
end;

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng ngoài Desktop"; GroupDescription: "Tuỳ chọn:"

; An upgrade must not leave files the new bundle no longer ships: the old install kept
; pywebview 2.1 next to 6.2.1, and Python imported the stale one. Wipe the two trees the
; payload fully owns, then copy. User data lives outside {app} and is never touched.
[InstallDelete]
Type: filesandordirs; Name: "{app}\python\Lib\site-packages"
Type: filesandordirs; Name: "{app}\app"

[Files]
Source: "payload\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\ProfileHub"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\AppIcon.ico"
Name: "{autodesktop}\ProfileHub"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\AppIcon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Mở ProfileHub"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

; Stop the bundled PostgreSQL before the uninstaller removes its binaries. User data
; (%LOCALAPPDATA%\ProfileHub: master.key, pgdata, objects, login.txt) is deliberately
; NOT touched — uninstalling the app must never destroy a person's sessions.
[UninstallRun]
Filename: "{app}\pgsql\bin\pg_ctl.exe"; Parameters: "-D ""{localappdata}\ProfileHub\pgdata"" stop -m fast -w -t 30"; Flags: runhidden; RunOnceId: "StopPostgres"
