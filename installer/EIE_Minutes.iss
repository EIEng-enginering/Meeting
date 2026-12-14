; Inno Setup (7 or 6) script: one-file installer for EIE Minutes. Made by tools\build_windows.ps1.
#ifndef Source
  #define Source "D:\EIE_Minutes\dist\EIE Minutes"
#endif
#ifndef Output
  #define Output "..\release"
#endif

[Setup]
AppId={{8E2B6E0C-6B5A-4C4E-9B55-3B8E3C1F7A41}
AppName=EIE Minutes
AppVersion=1.0.0
AppPublisher=Enhance Integration Engineering
DefaultDirName={autopf}\EIE Minutes
DefaultGroupName=EIE Minutes
DisableProgramGroupPage=yes
; Installs for the current person only, so no administrator password is needed.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#Output}
OutputBaseFilename=EIE-Minutes-Setup
SetupIconFile=..\minutes\resources\icon.ico
UninstallDisplayIcon={app}\EIE Minutes.exe
Compression=lzma2
SolidCompression=yes
CloseApplications=yes

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Tasks]
Name: desktopicon; Description: "Put an icon on the desktop"

[Icons]
Name: "{group}\EIE Minutes"; Filename: "{app}\EIE Minutes.exe"
Name: "{autodesktop}\EIE Minutes"; Filename: "{app}\EIE Minutes.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\EIE Minutes.exe"; Description: "Start EIE Minutes"; Flags: nowait postinstall skipifsilent

[Code]
var
  DataPage: TInputDirWizardPage;

function StandardData: String;
begin
  Result := ExpandConstant('{localappdata}\EIE Minutes');
end;

procedure InitializeWizard;
var
  Previous: TArrayOfString;
begin
  DataPage := CreateInputDirPage(wpSelectDir, 'Where should meetings be kept?',
    'Recordings, transcripts and minutes go in this folder.',
    'Choose a folder on this PC (not a cloud-synchronised one). It is kept if you remove the program.', False, '');
  DataPage.Add('');
  DataPage.Values[0] := StandardData;
  if DirExists('D:\') then DataPage.Values[0] := 'D:\EIE_Minutes\data';
  { an earlier installation keeps its folder }
  if LoadStringsFromFile(AddBackslash(WizardDirValue) + 'datadir.txt', Previous) then
    if GetArrayLength(Previous) > 0 then DataPage.Values[0] := Trim(Previous[0]);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Lines: TArrayOfString;
begin
  if CurStep = ssPostInstall then
  begin
    SetArrayLength(Lines, 1);
    Lines[0] := DataPage.Values[0];
    SaveStringsToUTF8File(ExpandConstant('{app}\datadir.txt'), Lines, False);
  end;
end;
