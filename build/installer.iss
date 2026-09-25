; LeadOutreach installer (Inno Setup 6). Per-user, no admin. Compile via build\build_installer.ps1.
; Defines passed by the script: /DAppVersion=x.y.z /DExeName=LeadOutreach.exe /DSuffix=
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef ExeName
  #define ExeName "LeadOutreach.exe"
#endif
#ifndef Suffix
  #define Suffix ""
#endif

[Setup]
; AppId changed once (pre-release rename LeadGen -> LeadOutreach); keep STABLE from now on.
AppId={{3E7A9D14-5C82-4B6F-A1D0-7F2B94C6E813}
AppName=LeadOutreach
AppVersion={#AppVersion}
AppPublisher=Arth
VersionInfoCompany=Arth
VersionInfoProductName=LeadOutreach
VersionInfoVersion={#AppVersion}.0
DefaultDirName={autopf}\LeadOutreach
DefaultGroupName=LeadOutreach
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=LeadOutreach-Setup-{#AppVersion}{#Suffix}
SetupIconFile=..\leadgen\resources\brand\app.ico
UninstallDisplayIcon={app}\{#ExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; Flags: unchecked

[Files]
; NEVER include a data\ folder: user data lives in {app}\data and is created by the app on first run.
Source: "..\dist\LeadOutreach\*"; DestDir: "{app}"; Excludes: "data,data\*"; Flags: recursesubdirs ignoreversion createallsubdirs

[Icons]
Name: "{group}\LeadOutreach"; Filename: "{app}\{#ExeName}"
Name: "{group}\Uninstall LeadOutreach"; Filename: "{uninstallexe}"
Name: "{userdesktop}\LeadOutreach"; Filename: "{app}\{#ExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#ExeName}"; Description: "Launch LeadOutreach"; Flags: nowait postinstall skipifsilent

[Code]
{ The uninstaller removes program files only. The data folder (leads, WhatsApp sessions, settings) is kept
  unless the user explicitly answers Yes to the question below. Silent uninstalls always keep data. }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{app}\data');
    if DirExists(DataDir) and (not UninstallSilent) then
    begin
      if MsgBox('Also remove my data (leads, WhatsApp sessions, settings, exports)?' + #13#10 +
                'Choose No to keep it for a future install.' + #13#10#13#10 + DataDir,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
    end;
    RemoveDir(ExpandConstant('{app}'));
  end;
end;
