; BrkRaw installer (Inno Setup 6). Build:
;   ISCC.exe /DAppVersion=0.5.0 /DViewerVersion=0.5.0 /DBrkrawVersion=0.6.1 /DPrerelease=false /DUvExe=path\to\uv.exe brkraw.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef ViewerVersion
  #define ViewerVersion AppVersion
#endif
#ifndef BrkrawVersion
  #error BrkrawVersion define is required
#endif
#ifndef Prerelease
  #define Prerelease "false"
#endif
#ifndef UvExe
  #define UvExe "uv.exe"
#endif

[Setup]
AppId={{6F0B1D52-5B6A-4C57-9C3E-0B1A2C3D4E5F}
AppName=BrkRaw
AppVersion={#AppVersion}
AppPublisher=BrkRaw
DefaultDirName={localappdata}\BrkRaw
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=Output
OutputBaseFilename=BrkRaw-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
SetupIconFile=..\..\src\brkraw_viewer\assets\icon.ico
UninstallDisplayIcon={app}\icon.ico
ArchitecturesAllowed=x64compatible
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "addpath"; Description: "Add BrkRaw to PATH (current user)"; GroupDescription: "Options:"; Flags: unchecked

; An update leaves no wheel of the earlier version behind.
[InstallDelete]
Type: files; Name: "{app}\wheels\*.whl"

[Files]
Source: "{#UvExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "wheels\*.whl"; DestDir: "{app}\wheels"; Flags: ignoreversion
Source: "install.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "uninstall.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch-viewer.pyw"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\src\brkraw_viewer\assets\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userdesktop}\BrkRaw Viewer"; Filename: "{app}\tools\brkraw\Scripts\pythonw.exe"; Parameters: """{app}\launch-viewer.pyw"""; WorkingDir: "{app}"; AppUserModelID: "BrkRaw.Viewer"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon
Name: "{userprograms}\BrkRaw Viewer"; Filename: "{app}\tools\brkraw\Scripts\pythonw.exe"; Parameters: """{app}\launch-viewer.pyw"""; WorkingDir: "{app}"; AppUserModelID: "BrkRaw.Viewer"; IconFilename: "{app}\icon.ico"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Params, AddPath: String;
begin
  if CurStep = ssPostInstall then
  begin
    if WizardIsTaskSelected('addpath') then AddPath := 'true' else AddPath := 'false';
    Params := '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\install.ps1') + '"' +
      ' -InstallDir "' + ExpandConstant('{app}') + '"' +
      ' -ViewerVersion "{#ViewerVersion}" -BrkrawVersion "{#BrkrawVersion}"' +
      ' -Prerelease "{#Prerelease}" -AddToPath "' + AddPath + '"';
    WizardForm.StatusLabel.Caption := 'Installing Python and BrkRaw (this can take a few minutes)...';
    if (not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Params, '', SW_HIDE,
                 ewWaitUntilTerminated, ResultCode)) or (ResultCode <> 0) then
    begin
      if not WizardSilent then
        MsgBox('Installation failed. See the log: ' + ExpandConstant('{app}\install.log'), mbError, MB_OK);
      SaveStringToFile(ExpandConstant('{app}\install.failed'), 'install.ps1 failed, exit code ' + IntToStr(ResultCode) + #13#10, False);
      Log('install.ps1 failed, exit code ' + IntToStr(ResultCode));
      Abort;
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
    Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
         '-NoProfile -ExecutionPolicy Bypass -File "' + ExpandConstant('{app}\uninstall.ps1') + '" -InstallDir "' + ExpandConstant('{app}') + '"',
         '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;
