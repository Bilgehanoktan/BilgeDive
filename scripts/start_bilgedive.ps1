# BilgeDive — Tek Tık Masaüstü Başlatıcı (Ollama E:\OllamaModels otomatik başlatma dahil)
param(
    [switch]$Voice,
    [int]$AuditPort = 8765
)

$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Izole .venv bulunamadi: $Py"
    exit 1
}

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

& $Py @ArgsList
