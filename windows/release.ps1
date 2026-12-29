function Read-Release($path) {
  $tag = (Get-Content -LiteralPath $path -Raw).Trim()
  if ($tag -cnotmatch '^v((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))$') {
    throw "Invalid release tag in $path."
  }
  @{ Tag = $tag; Version = $Matches[1] }
}

function Write-ReleaseSource($release, $path) {
  @"
static partial class Core
{
    public const string Version = "$($release.Version)";
}
"@ | Set-Content -LiteralPath $path -Encoding ASCII
}
