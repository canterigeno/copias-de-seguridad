; Instalador de «Copias de seguridad» (Inno Setup 6). Lo compila construir.py.
; Instala en «Archivos de programa» y cada versión nueva sustituye a la anterior sin tocar la configuración
; ni las contraseñas (viven en %LOCALAPPDATA%, no en la carpeta del programa).
#ifndef APPVER
  #define APPVER "2.15.0"
#endif
#ifndef DIST
  #error Falta /DDIST=<carpeta con Copias de seguridad.exe y _internal>
#endif
#ifndef SALIDA
  #define SALIDA "Instalar Copias de seguridad"
#endif

[Setup]
; AppId fijo: es lo que hace que cada versión nueva sustituya a la anterior. NO CAMBIARLO NUNCA.
AppId={{8E3B6C1A-5D2F-4E7B-9A41-E129C0B1A5E2}
AppName=Copias de seguridad
AppVersion={#APPVER}
AppVerName=Copias de seguridad {#APPVER}
AppPublisher=Copias de seguridad
VersionInfoVersion={#APPVER}
VersionInfoDescription=Instalador de Copias de seguridad
DefaultDirName={autopf}\Copias de seguridad
DisableDirPage=yes
DefaultGroupName=Copias de seguridad
DisableProgramGroupPage=yes
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=salida
OutputBaseFilename={#SALIDA}
SetupIconFile=copias\copias.ico
UninstallDisplayIcon={app}\Copias de seguridad.exe
UninstallDisplayName=Copias de seguridad
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ShowLanguageDialog=no
LanguageDetectionMethod=none

[Languages]
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "escritorio"; Description: "Poner un acceso directo en el escritorio"

[InstallDelete]
; la carpeta interna de la versión anterior se cambia ENTERA (que no queden piezas viejas mezcladas)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#DIST}\*"; DestDir: "{app}"; Excludes: "config.json"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "instalada.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Copias de seguridad"; Filename: "{app}\Copias de seguridad.exe"
Name: "{autodesktop}\Copias de seguridad"; Filename: "{app}\Copias de seguridad.exe"; Tasks: escritorio

[Run]
Filename: "{app}\Copias de seguridad.exe"; Description: "Abrir Copias de seguridad ahora"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Messages]
es.WelcomeLabel2=Se va a instalar Copias de seguridad {#APPVER} en este equipo.%n%nSi ya la tenías instalada, se cambia por esta versión: lo que elegiste y tus contraseñas no se tocan.%n%nCierra la app antes de seguir.
