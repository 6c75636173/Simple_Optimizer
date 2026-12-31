#define MyApp "RAM Optimizer"
#define MyExe "RamOptimizer.exe"
; Lu dans le programme construit : le numéro se change dans Directory.Build.props
#define MyVersion GetVersionNumbersString(AddBackslash(SourcePath) + "dist\" + MyExe)

[Setup]
AppId={{B7C0F1D2-5A3E-4C71-9E0B-2D4F6A8C1E35}
AppName={#MyApp}
AppVersion={#MyVersion}
AppPublisher=RAM Optimizer
DefaultDirName={autopf}\RamOptimizer
DefaultGroupName={#MyApp}
OutputDir=dist
OutputBaseFilename=RamOptimizer-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#MyExe}
SetupIconFile=Launcher\app.ico
WizardStyle=modern
CloseApplications=force

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le Bureau"; Flags: unchecked

[Files]
Source: "dist\{#MyExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyApp}"; Filename: "{app}\{#MyExe}"
Name: "{autodesktop}\{#MyApp}"; Filename: "{app}\{#MyExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyExe}"; Description: "Lancer {#MyApp}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "taskkill"; Parameters: "/F /IM {#MyExe}"; Flags: runhidden; RunOnceId: "StopApp"
Filename: "schtasks"; Parameters: "/Delete /TN RamOptimizerWinUI /F"; Flags: runhidden; RunOnceId: "DelTask"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\RamOptimizer"
