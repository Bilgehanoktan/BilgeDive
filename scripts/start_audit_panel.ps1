# BilgeDive — Yerel Denetim Paneli Başlatıcı (yalnızca 127.0.0.1)
param(
    [int]$Port = 8765
)

$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root ".venv\Scripts\python.exe"
Write-Host "BilgeDive Denetim Paneli: http://127.0.0.1:$Port" -ForegroundColor Cyan
& $Py -c "from bilgedive.observability.audit_web import run_audit_server; run_audit_server(log_dir=r'$Root\logs', port=$Port)"
