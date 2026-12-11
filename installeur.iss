[Setup]
AppName=Assistant Chirurgical Veterinaire
AppVersion=0.1
DefaultDirName={autopf}\AssistantChirurgical
DefaultGroupName=AssistantChirurgical
OutputBaseFilename=Installateur_AssistantChirurgical
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\AssistantChirurgical\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Assistant Chirurgical"; Filename: "{app}\AssistantChirurgical.exe"
Name: "{autodesktop}\Assistant Chirurgical"; Filename: "{app}\AssistantChirurgical.exe"