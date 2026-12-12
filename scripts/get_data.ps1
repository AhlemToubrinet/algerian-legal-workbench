# Download the knowledge base (jo.zip) and the search index (chroma.zip), check them, extract them.
#
#   powershell -ExecutionPolicy Bypass -File scripts\get_data.ps1
#
# Result: data\db\jo.sqlite and data\chroma\  (what the workbench reads, see SETUP.md).
# The zips come from the repository's GitHub Release "data-v1"; set $env:DATA_URL to use another place.
# A zip already in data\ is reused (no download) when its checksum is right.

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"          # Invoke-WebRequest is much faster without the progress bar

$Root = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $Root "data"
$BaseUrl = if ($env:DATA_URL) { $env:DATA_URL.TrimEnd("/") } else {
    "https://github.com/AhlemToubrinet/algerian-legal-workbench/releases/download/data-v1"
}
$Files = [ordered]@{
    "jo.zip"     = "e74fd01b4d59762f502b4ec2e582c33180f8a8e7739744cd7eb9180919877072"
    "chroma.zip" = "ae75ac52cd44be598abcdb3611289a55758282f9926cdaa34392d7e3bd0aee4d"
}

New-Item -ItemType Directory -Force -Path $Data | Out-Null

foreach ($name in $Files.Keys) {
    $zip = Join-Path $Data $name
    $want = $Files[$name]
    if ((Test-Path $zip) -and ((Get-FileHash $zip -Algorithm SHA256).Hash.ToLower() -eq $want)) {
        Write-Host "$name : already here, checksum OK"
        continue
    }
    Write-Host "$name : downloading from $BaseUrl/$name ..."
    Invoke-WebRequest -Uri "$BaseUrl/$name" -OutFile "$zip.part"
    $got = (Get-FileHash "$zip.part" -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $want) {
        Remove-Item "$zip.part" -Force
        throw "$name : wrong checksum ($got). The download is incomplete or the file changed."
    }
    Move-Item -Force "$zip.part" $zip
    Write-Host "$name : downloaded, checksum OK"
}

Write-Host "extracting ..."
Expand-Archive -Path (Join-Path $Data "jo.zip") -DestinationPath (Join-Path $Data "db") -Force
Expand-Archive -Path (Join-Path $Data "chroma.zip") -DestinationPath $Data -Force

$ok = (Test-Path (Join-Path $Data "db\jo.sqlite")) -and (Test-Path (Join-Path $Data "chroma\chroma.sqlite3"))
if (-not $ok) { throw "extraction failed: data\db\jo.sqlite or data\chroma\ is missing" }
Write-Host "done: data\db\jo.sqlite and data\chroma\ are ready"
