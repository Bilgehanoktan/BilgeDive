# BilgeDive — Yerel Denetim Paneli Başlatıcı (yalnızca 127.0.0.1)
param(
    [int]$Port = 8765
)

$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Error "Izole .venv bulunamadi: $Py"
    exit 1
}

$LogsDir = Join-Path $Root "logs"
Write-Host "BilgeDive Denetim Paneli: http://127.0.0.1:$Port" -ForegroundColor Cyan
& $Py -c "import sys; from bilgedive.observability.audit_web import run_audit_server; run_audit_server(log_dir=sys.argv[1], port=int(sys.argv[2]))" "$LogsDir" "$Port"
