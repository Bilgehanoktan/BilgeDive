# BilgeDive — Tek Tık Masaüstü Başlatıcı (Tekil Örnek + Ollama E:\OllamaModels)
param(
    [switch]$Voice,
    [int]$AuditPort = 8765
)

$Root = Split-Path -Parent $PSScriptRoot
$PyW = Join-Path $Root ".venv\Scripts\pythonw.exe"
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Runner = if (Test-Path $PyW) { $PyW } else { $Py }
if (-not (Test-Path $Runner)) {
    Write-Error "Izole .venv bulunamadi: $Py"
    exit 1
}

# Onceki acik kalmis BilgeDive GUI orneklerini kapat (cift hap & 8765 port cakismasini onler)
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "python*" -and $_.CommandLine -and $_.CommandLine -like "*bilgedive.main_gui*"
} | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Get-Process -Name "deskdive*" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

if (-not $env:OLLAMA_MODELS -and (Test-Path "E:\OllamaModels")) {
    $env:OLLAMA_MODELS = "E:\OllamaModels"
}

# Ollama yerel servisi kapaliysa E:\OllamaModels ile otomatik baslat
try {
    Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 2 | Out-Null
} catch {
    $ollamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
    if (Test-Path $ollamaApp) {
        Start-Process -FilePath $ollamaApp | Out-Null
        Start-Sleep -Seconds 3
    } elseif (Get-Command ollama -ErrorAction SilentlyContinue) {
        Start-Process -FilePath (Get-Command ollama).Source -ArgumentList "serve" -WindowStyle Hidden | Out-Null
        Start-Sleep -Seconds 3
    }
}

$ArgsList = @("-m", "bilgedive.main_gui", "--workspace", $Root, "--audit-port", "$AuditPort")
if ($Voice) {
    $ArgsList += "--enable-voice"
}

Start-Process -FilePath $Runner -ArgumentList $ArgsList -WorkingDirectory $Root
