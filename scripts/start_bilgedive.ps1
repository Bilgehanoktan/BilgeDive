# BilgeDive — Tek Tık Masaüstü Başlatıcı (Tekil Örnek + Sağlık Kontrollü Ollama)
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

# Eşzamanlı çift-tık yarışını engellemek için adlandırılmış başlatıcı kilidi
$LaunchMutex = New-Object System.Threading.Mutex($false, "Local\BilgeDive_Launcher_Lock")
$LockAcquired = $false
try {
    $LockAcquired = $LaunchMutex.WaitOne(5000)
} catch [System.Threading.AbandonedMutexException] {
    $LockAcquired = $true
}
if (-not $LockAcquired) {
    exit 0
}

try {
    # Önceki açık kalmış BilgeDive GUI ve bu çalışma alanına ait DeskDive süreçlerini kapat
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -like "python*" -and $_.CommandLine -and $_.CommandLine -like "*bilgedive.main_gui*") -or
        ($_.Name -like "deskdive*" -and $_.ExecutablePath -and $_.ExecutablePath.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase))
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 400

    # Ollama yerel servisi kapalıysa başlat ve hazır olana kadar en fazla 10 sn yokla
    function Test-OllamaReady {
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 1 | Out-Null
            return $true
        } catch {
            return $false
        }
    }

    if (-not (Test-OllamaReady)) {
        $ollamaApp = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
        if (Test-Path $ollamaApp) {
            Start-Process -FilePath $ollamaApp | Out-Null
        } elseif (Get-Command ollama -ErrorAction SilentlyContinue) {
            Start-Process -FilePath (Get-Command ollama).Source -ArgumentList "serve" -WindowStyle Hidden | Out-Null
        }
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-OllamaReady) { break }
        }
    }

    $ArgsList = @("-m", "bilgedive.main_gui", "--workspace", "`"$Root`"", "--audit-port", "$AuditPort")
    if ($Voice) {
        $ArgsList += "--enable-voice"
    }

    Start-Process -FilePath $Runner -ArgumentList $ArgsList -WorkingDirectory $Root
} finally {
    if ($LockAcquired) {
        $LaunchMutex.ReleaseMutex()
    }
    $LaunchMutex.Dispose()
}
