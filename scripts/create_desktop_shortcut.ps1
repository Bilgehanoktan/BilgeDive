# BilgeDive — Windows Masaüstü Kısayolu Oluşturucu
$Root = Split-Path -Parent $PSScriptRoot
$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "BilgeDive.lnk"
$Launcher = Join-Path $Root "scripts\start_bilgedive.ps1"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "powershell.exe"
$Shortcut.Arguments = "-WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Launcher`""
$Shortcut.WorkingDirectory = $Root
$Shortcut.Description = "BilgeDive — Hibrit Masaüstü Kontrol ve Geliştirme Ajanı"
$Shortcut.Save()

Write-Host "Kisayol olusturuldu: $ShortcutPath" -ForegroundColor Green
