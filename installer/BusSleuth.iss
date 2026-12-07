; Instalador de BusSleuth (Inno Setup 6: https://jrsoftware.org/isinfo.php)
; Compilar:  iscc /DAppVersion=5.0.1 installer\BusSleuth.iss
; Requiere la carpeta dist\BusSleuth\ (build.bat o PyInstaller) y genera dist\BusSleuth-<versión>-setup.exe
; Se instala para el usuario actual: no pide permisos de administrador.

#ifndef AppVersion
  #define AppVersion "5.0.1"
#endif
#ifndef AppPublisher
  #define AppPublisher "David Felipe Garavito"
#endif
#define AppName "BusSleuth"
#define AppExe "BusSleuth.exe"

[Setup]
; AppId identifica la app para actualizaciones/desinstalación: NO lo cambies entre versiones.
AppId={{C85F5356-5160-4293-923D-3126BA113AF4}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=BusSleuth-{#AppVersion}-setup
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\BusSleuth\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\THIRD_PARTY_NOTICES.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\examples\*.pcap"; DestDir: "{app}\examples"; Flags: ignoreversion

[InstallDelete]
; Borra las librerías de la versión anterior para no mezclar archivos viejos y nuevos
Type: filesandordirs; Name: "{app}\_internal"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
; Idioma inicial de la app = idioma elegido en el instalador (solo si aún no hay uno guardado)
Root: HKCU; Subkey: "Software\BusSleuth\BusSleuth\ui"; ValueType: string; ValueName: "language"; ValueData: "es"; Languages: spanish; Flags: createvalueifdoesntexist
Root: HKCU; Subkey: "Software\BusSleuth\BusSleuth\ui"; ValueType: string; ValueName: "language"; ValueData: "en"; Languages: english; Flags: createvalueifdoesntexist

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
