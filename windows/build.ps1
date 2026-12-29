# Build the Windows installer from setup\Setup.cs and the led-studio package.
# The executable goes to dist. The release ZIP contains this executable.
# Use the Windows C# compiler and the Git file list. Run this command in PowerShell.
#   powershell -ExecutionPolicy Bypass -File build.ps1
# Build the installer again after changes in led-studio.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$source = Join-Path (Split-Path $here -Parent) 'led-studio'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
if (-not (Test-Path $csc)) { throw 'The C# compiler that comes with Windows was not found.' }

. (Join-Path $here 'release.ps1')
$release = Read-Release (Join-Path $source 'release.txt')

# Include the application files only. Omit settings, maps, and user data.
Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
$payload = Join-Path $here 'setup\payload.zip'
if (Test-Path $payload) { Remove-Item $payload -Force }
$wanted = @('server.py', 'release.txt', 'engine.py', 'bulk_transfer.py', 'requirements.txt', 'dtls_psk.py', 'hue.py', 'govee.py', 'catalog.py', 'catalog.json', 'wiring.py', 'secure.py', 'logbook.py', 'index.html', 'lock.html', 'mapview.js', 'effect-worker.js', 'studio/index.html', 'studio/app.css', 'studio/categories-default.json')
# Include only files tracked by Git in these folders. Omit local test effects and other untracked files.
$root = Split-Path $here -Parent
$tracked = & git -C $root -c core.quotepath=off ls-files -- 'led-studio/runtime' 'led-studio/studio/js' 'led-studio/studio/models' 'led-studio/studio/my-effects'
if ($LASTEXITCODE -ne 0 -or -not $tracked) { throw 'git could not list the files to pack.' }
$wanted += $tracked | Where-Object { $_ -notlike 'led-studio/studio/my-effects/*' -or $_ -like '*.js' } | ForEach-Object { $_.Substring('led-studio/'.Length) }
$zip = [System.IO.Compression.ZipFile]::Open($payload, 'Create')
try {
  foreach ($name in $wanted) {
    [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, (Join-Path $source ($name -replace '/', '\')), $name, 'Optimal')
  }
} finally { $zip.Dispose() }

$dist = Join-Path (Split-Path $here -Parent) 'dist'
New-Item -ItemType Directory -Force $dist | Out-Null
$out = Join-Path $dist "LED-Studio-$($release.Tag)-Windows-Setup.exe"
$releaseSource = Join-Path ([IO.Path]::GetTempPath()) ("led-studio-" + [Guid]::NewGuid() + ".cs")
try {
  Write-ReleaseSource $release $releaseSource
  & $csc /nologo /target:winexe /optimize+ /platform:anycpu "/out:$out" `
    "/win32icon:$(Join-Path $here 'setup\icon.ico')" "/win32manifest:$(Join-Path $here 'setup\app.manifest')" `
    "/resource:$payload,payload.zip" `
    /r:System.dll /r:System.Core.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:System.ServiceProcess.dll `
    (Join-Path $here 'setup\Setup.cs') $releaseSource
  if ($LASTEXITCODE -ne 0) { throw 'The setup program did not build.' }
} finally {
  if (Test-Path $releaseSource) { Remove-Item $releaseSource -Force }
}
Remove-Item $payload -Force
"Built: $out ($([math]::Round((Get-Item $out).Length / 1KB)) KB, $($wanted.Count) files inside)"
