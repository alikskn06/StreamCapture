#define MyAppName "StreamCapture"
#define MyAppVersion "2.0.0"
#define MyAppExeName "StreamCapture.exe"

[Setup]
AppId={{4E2A91C7-8B35-4F6D-A219-7C5D0E3B8F20}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=StreamCapture
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=app\assets\icon.ico
DefaultDirName={autopf}\StreamCapture
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=dist
OutputBaseFilename=StreamCapture_Setup
Compression=lzma2/max
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
ChangesEnvironment=yes
WizardStyle=modern

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "Masaüstü kısayolu oluştur"; GroupDescription: "Ek görevler:"
Name: "startupicon"; Description: "Windows başladığında otomatik başlat (sistem tepsisinde)"; GroupDescription: "Ek görevler:"; Flags: unchecked

[Files]
Source: "dist\StreamCapture\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "extension\*"; DestDir: "{app}\extension"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\StreamCapture"; Filename: "{app}\StreamCapture.exe"
Name: "{group}\StreamCapture'ı Kaldır"; Filename: "{uninstallexe}"
Name: "{autodesktop}\StreamCapture"; Filename: "{app}\StreamCapture.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\StreamCapture.exe"; ValueType: string; ValueData: "{app}\StreamCapture.exe"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Microsoft\Windows\CurrentVersion\App Paths\StreamCapture.exe"; ValueType: string; ValueName: "Path"; ValueData: "{app}"
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "StreamCapture"; ValueData: """{app}\StreamCapture.exe"" --minimized"; Tasks: startupicon; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "CanliYayinIndirici"; Flags: deletevalue

[Run]
Filename: "{app}\StreamCapture.exe"; Description: "StreamCapture'ı şimdi başlat"; Flags: nowait postinstall skipifsilent
Filename: "{win}\explorer.exe"; Parameters: """{app}\extension"""; Description: "Chrome eklenti klasörünü aç (chrome://extensions için)"; Flags: nowait postinstall unchecked skipifsilent shellexec

[Code]
var
  DownloadPage: TDownloadWizardPage;
  NeedYtDlp, NeedFfmpeg, UserChoseInstallDeps: Boolean;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(
    'Bağımlılıklar İndiriliyor',
    'Eksik araçlar indiriliyor, lütfen bekleyin...',
    nil);
end;

function PathContainsExe(PathStr, ExeName: String): Boolean;
var
  Rest, Dir: String;
  P: Integer;
begin
  Result := False;
  Rest := PathStr;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P > 0 then
    begin
      Dir := Copy(Rest, 1, P - 1);
      Delete(Rest, 1, P);
    end
    else
    begin
      Dir := Rest;
      Rest := '';
    end;
    Dir := Trim(Dir);
    if Dir <> '' then
    begin
      if FileExists(AddBackslash(Dir) + ExeName) then
      begin
        Result := True;
        Exit;
      end;
    end;
  end;
end;

function HasExe(ExeName, FallbackPath: String): Boolean;
var
  RegPath: String;
begin
  Result := False;
  if FileExists(FallbackPath) then
  begin
    Result := True;
    Exit;
  end;
  if PathContainsExe(GetEnv('PATH'), ExeName) then
  begin
    Result := True;
    Exit;
  end;
  if RegQueryStringValue(HKCU, 'Environment', 'Path', RegPath) then
    if PathContainsExe(RegPath, ExeName) then
    begin
      Result := True;
      Exit;
    end;
  if RegQueryStringValue(
       HKLM,
       'SYSTEM\CurrentControlSet\Control\Session Manager\Environment',
       'Path', RegPath) then
    if PathContainsExe(RegPath, ExeName) then
    begin
      Result := True;
      Exit;
    end;
end;

procedure AddToSystemOrUserPath(NewDir: String);
var
  RootKey: Integer;
  SubKeyName, Existing, LowerExisting, LowerNew: String;
begin
  if IsAdminInstallMode then
  begin
    RootKey := HKLM;
    SubKeyName :=
      'SYSTEM\CurrentControlSet\Control\Session Manager\Environment';
  end
  else
  begin
    RootKey := HKCU;
    SubKeyName := 'Environment';
  end;
  if not RegQueryStringValue(RootKey, SubKeyName, 'Path', Existing) then
    Existing := '';
  LowerExisting := ';' + LowerCase(Existing) + ';';
  LowerNew := LowerCase(NewDir);
  if Pos(';' + LowerNew + ';', LowerExisting) > 0 then
    Exit;
  if (Existing <> '') and (Existing[Length(Existing)] <> ';') then
    Existing := Existing + ';';
  Existing := Existing + NewDir;
  RegWriteExpandStringValue(RootKey, SubKeyName, 'Path', Existing);
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Mesaj: String;
begin
  Result := True;
  if (CurPageID = wpReady) and (not WizardSilent) then
  begin
    NeedYtDlp := not HasExe('yt-dlp.exe', 'C:\yt-dlp\yt-dlp.exe');
    NeedFfmpeg := not HasExe('ffmpeg.exe', 'C:\ffmpeg\bin\ffmpeg.exe');
    UserChoseInstallDeps := False;
    if NeedYtDlp or NeedFfmpeg then
    begin
      Mesaj := 'Sistemde aşağıdaki araçlar bulunamadı:' + #13#10;
      if NeedYtDlp then
        Mesaj := Mesaj + '  - yt-dlp' + #13#10;
      if NeedFfmpeg then
        Mesaj := Mesaj + '  - ffmpeg' + #13#10;
      Mesaj := Mesaj + #13#10 +
        'Eksik bağımlılıklar C:\yt-dlp ve/veya C:\ffmpeg\bin ' +
        'klasörlerine otomatik indirip PATH''e eklensin mi?';
      if MsgBox(Mesaj, mbConfirmation, MB_YESNO) = IDYES then
      begin
        DownloadPage.Clear;
        if NeedYtDlp then
          DownloadPage.Add(
            'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe',
            'yt-dlp.exe', '');
        if NeedFfmpeg then
          DownloadPage.Add(
            'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip',
            'ffmpeg.zip', '');
        DownloadPage.Show;
        try
          try
            DownloadPage.Download;
            UserChoseInstallDeps := True;
          except
            MsgBox(
              'İndirme sırasında hata oluştu: ' + GetExceptionMessage +
              Chr(13) + Chr(10) +
              'StreamCapture kurulumuna devam edilecek; eksik araçları ' +
              'daha sonra kurabilirsiniz.',
              mbError, MB_OK);
          end;
        finally
          DownloadPage.Hide;
        end;
      end;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  PsKomut, PsExe: String;
begin
  if (CurStep = ssPostInstall) and UserChoseInstallDeps then
  begin
    if NeedYtDlp and FileExists(ExpandConstant('{tmp}\yt-dlp.exe')) then
    begin
      ForceDirectories('C:\yt-dlp');
      if FileCopy(
           ExpandConstant('{tmp}\yt-dlp.exe'),
           'C:\yt-dlp\yt-dlp.exe', False) then
        AddToSystemOrUserPath('C:\yt-dlp')
      else
        MsgBox('yt-dlp.exe C:\yt-dlp klasörüne kopyalanamadı.',
          mbError, MB_OK);
    end;
    if NeedFfmpeg and FileExists(ExpandConstant('{tmp}\ffmpeg.zip')) then
    begin
      ForceDirectories('C:\ffmpeg');
      PsKomut :=
        '$ErrorActionPreference = ''Stop''; ' +
        'Expand-Archive -LiteralPath ''' +
        ExpandConstant('{tmp}\ffmpeg.zip') + ''' -DestinationPath ''' +
        ExpandConstant('{tmp}\ffmpeg_ext') + ''' -Force; ' +
        '$bin = Get-ChildItem -Path ''' +
        ExpandConstant('{tmp}\ffmpeg_ext') +
        ''' -Recurse -Filter ffmpeg.exe | Select-Object -First 1; ' +
        'if ($bin) { Copy-Item -Path (Join-Path $bin.Directory.Parent.FullName ''*'') ' +
        '-Destination ''C:\ffmpeg'' -Recurse -Force }';
      PsExe := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
      if not FileExists(PsExe) then
        PsExe := 'powershell.exe';
      Exec(
        PsExe,
        '-NoProfile -ExecutionPolicy Bypass -Command "' + PsKomut + '"',
        '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
      if FileExists('C:\ffmpeg\bin\ffmpeg.exe') then
        AddToSystemOrUserPath('C:\ffmpeg\bin')
      else
        MsgBox(
          'ffmpeg C:\ffmpeg\bin klasörüne çıkarılamadı. Daha sonra ' +
          'C:\ffmpeg\bin\ffmpeg.exe olacak şekilde kurup PATH''e ' +
          'ekleyebilirsiniz.',
          mbError, MB_OK);
    end;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and (not UninstallSilent) and
     DirExists(ExpandConstant('{userappdata}\StreamCapture')) then
  begin
    if SuppressibleMsgBox(
         'Kayıtlı StreamCapture ayarları da silinsin mi?',
         mbConfirmation, MB_YESNO, IDNO) = IDYES then
      DelTree(
        ExpandConstant('{userappdata}\StreamCapture'),
        True, True, True);
  end;
end;
