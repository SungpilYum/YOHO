[Setup]
AppId={{84DFB5BF-82F2-48C2-8B34-53DA91CC402A}
AppName=YOHO
AppVersion=0.11.1
AppPublisher=YOHO
DefaultDirName={localappdata}\Programs\YOHO
DefaultGroupName=YOHO
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=dist
OutputBaseFilename=YOHO-0.11.1-Windows-Setup
Compression=zip/1
SolidCompression=no
#if defined(GPUDistribution) || defined(SplitDistribution)
DiskSpanning=yes
DiskSliceSize=2000000000
#else
DiskSpanning=no
#endif
WizardStyle=modern
SetupIconFile=yoho\assets\branding\yoho.ico
UninstallDisplayIcon={app}\YOHO.exe
Uninstallable=not IsValidationInstall

[Files]
#ifndef PackageRoot
  #define PackageRoot "dist\v0.11.1\YOHO"
#endif
Source: "{#PackageRoot}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

#ifndef GPUDistribution
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal\torch"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal\torch"
#endif

[Icons]
Name: "{group}\YOHO"; Filename: "{app}\YOHO.exe"; IconFilename: "{app}\YOHO.exe"; Check: not IsValidationInstall
Name: "{autodesktop}\YOHO"; Filename: "{app}\YOHO.exe"; IconFilename: "{app}\YOHO.exe"; Tasks: desktopicon; Check: not IsValidationInstall

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Run]
Filename: "{app}\YOHO.exe"; Description: "Launch YOHO"; Flags: nowait postinstall skipifsilent

[Code]
function IsValidationInstall: Boolean;
begin
  Result := ExpandConstant('{param:VALIDATION|0}') = '1';
end;
