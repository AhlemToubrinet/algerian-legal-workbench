# Start the backend (API, port 8080) and the frontend (web interface, port 8000), then open the browser.
#
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1
#
# Works from any folder, without activating the environment: it uses .venv's Python when it exists.
# Each server opens in its own window; close the windows (or Ctrl+C in them) to stop.

$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }        # no .venv: the Python on the PATH

function Test-Port($port) {
    try { (New-Object Net.Sockets.TcpClient("127.0.0.1", $port)).Close(); return $true } catch { return $false }
}

if (Test-Port 8080) { Write-Host "backend : already running on port 8080" }
else {
    Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command",
        "`$host.UI.RawUI.WindowTitle = 'Sanad backend (8080)'; & '$Py' -m uvicorn api.main:app --port 8080"
    Write-Host "backend : starting on http://localhost:8080 (the first request loads the models)"
}

if (Test-Port 8000) { Write-Host "frontend: already running on port 8000" }
else {
    Start-Process powershell -WorkingDirectory $Root -ArgumentList "-NoExit", "-Command",
        "`$host.UI.RawUI.WindowTitle = 'Sanad frontend (8000)'; & '$Py' -m http.server 8000 --directory web"
    Write-Host "frontend: starting on http://localhost:8000"
}

Start-Sleep -Seconds 3
Start-Process "http://localhost:8000"
Write-Host "open http://localhost:8000 (the interface). Stop: close the two server windows."
