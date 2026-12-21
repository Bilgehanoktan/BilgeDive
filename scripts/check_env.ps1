# BilgeDive — Ortam ve Donanım Sağlık Kontrolü (Salt Okunur)
$ErrorActionPreference = "Continue"

Write-Host "=== BilgeDive Ortam Kontrolu ===" -ForegroundColor Cyan

Write-Host "`n[GPU]" -ForegroundColor Yellow
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader
} else {
    Write-Host "nvidia-smi bulunamadi"
}

Write-Host "`n[Araclar]" -ForegroundColor Yellow
foreach ($cmd in @("ollama", "python", "node", "npm", "git", "uv")) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if ($found) {
        Write-Host ("  OK   {0,-8} -> {1}" -f $cmd, $found.Source)
    } else {
        Write-Host ("  YOK  {0,-8}" -f $cmd)
    }
}

Write-Host "`n[Ollama Modelleri]" -ForegroundColor Yellow
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    ollama list
}

Write-Host "`n[Yapilandirma Dosyalari]" -ForegroundColor Yellow
$root = Split-Path -Parent $PSScriptRoot
foreach ($rel in @("config\models.example.yaml", "config\mcp_servers.example.json", "config\policies.example.yaml", ".env")) {
    $full = Join-Path $root $rel
    $state = if (Test-Path $full) { "VAR" } else { "YOK" }
    Write-Host ("  {0,-4} {1}" -f $state, $rel)
}
