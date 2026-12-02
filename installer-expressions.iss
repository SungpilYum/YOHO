#ifndef ModelRoot
  #error Supply /DModelRoot with the pinned models directory
#endif
[Setup]
AppId={{38F8A117-4854-4FB9-857A-7478B1E114CC}
AppName=YOHO Nonverbal AI Add-on
AppVersion=0.11.0
AppPublisher=YOHO
DefaultDirName={localappdata}\Programs\YOHO
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=YOHO-0.11.0-Nonverbal-AI-Addon
Compression=zip/1
SolidCompression=yes
DiskSpanning=no
WizardStyle=modern
UninstallDisplayIcon={app}\YOHO.exe
UninstallFilesDir={app}\nonverbal-addon-uninstall

[Files]
Source: "{#ModelRoot}\expressions\*"; DestDir: "{app}\_internal\models\expressions"; Flags: ignoreversion recursesubdirs createallsubdirs

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not FileExists(ExpandConstant('{app}\YOHO.exe')) or
     not FileExists(ExpandConstant('{app}\_internal\models\moss\manifest.json')) then
    Result := 'Install YOHO core first, then select the same installation folder for this add-on.';
end;
