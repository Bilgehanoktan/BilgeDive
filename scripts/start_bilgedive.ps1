# BilgeDive — Tek Tık Masaüstü Başlatıcı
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

$ArgsList = @("-m", "bilgedive.main_gui", "--workspace", $Root, "--audit-port", "$AuditPort")
if ($Voice) {
    $ArgsList += "--enable-voice"
}

& $Py @ArgsList
