#ifndef NvidiaRoot
  #error Supply /DNvidiaRoot with the verified acceleration package directory
#endif
[Setup]
AppName=YOHO NVIDIA Acceleration
AppVersion=0.11.0
AppPublisher=YOHO
DefaultDirName={localappdata}\Programs\YOHO
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=YOHO-0.11.0-NVIDIA-Addon
Compression=zip/1
SolidCompression=no
DiskSpanning=no
Uninstallable=no
WizardStyle=modern

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal\torch"

[Files]
Source: "{#NvidiaRoot}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Manifest: AnsiString;
begin
  Result := '';
  if not FileExists(ExpandConstant('{app}\YOHO.exe')) or
     not LoadStringFromFile(ExpandConstant('{app}\release-integrity.json'), Manifest) then
    Result := 'Install YOHO 0.11.0 core first, then select the same installation folder.'
  else if (Pos('"version": "0.11.0"', Manifest) = 0) or
          ((Pos('"variant": "core-cpu"', Manifest) = 0) and
           (Pos('"variant": "core-nvidia-cpu"', Manifest) = 0)) then
    Result := 'This acceleration package requires the YOHO 0.11.0 CPU core installation.';
end;
