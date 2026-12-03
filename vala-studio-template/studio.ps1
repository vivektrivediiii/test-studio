# The Vala's Studio launcher (Windows PowerShell): .\studio.ps1 start | stop | logs | set-claude | clear-claude
param([string]$cmd)
Set-Location $PSScriptRoot
$base = "http://127.0.0.1:7860"
switch ($cmd) {
  "start" {
    $env:STUDIO_TOKEN = -join ((1..16) | ForEach-Object { '{0:x2}' -f (Get-Random -Max 256) })
    if (Test-Path .claude-token) { $env:CLAUDE_CODE_OAUTH_TOKEN = (Get-Content .claude-token -Raw).Trim() }
    docker compose up -d --build; if ($LASTEXITCODE) { exit 1 }
    foreach ($i in 1..30) { try { Invoke-WebRequest "$base/?t=$env:STUDIO_TOKEN" -UseBasicParsing -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep 1 } }
    Start-Process "$base/?t=$env:STUDIO_TOKEN"
    Write-Host "Studio running -> $base/?t=$env:STUDIO_TOKEN" }
  "stop" { docker compose down }
  "logs" { docker compose logs -f }
  "set-claude" {
    Write-Host "1) In another terminal run:  claude setup-token"
    $s = Read-Host "2) Paste the token (hidden)" -AsSecureString
    $tok = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
    if (-not $tok) { Write-Host "No token entered."; exit 1 }
    Set-Content .claude-token $tok -NoNewline
    icacls .claude-token /inheritance:r /grant:r "$($env:USERNAME):F" | Out-Null
    & $PSCommandPath start }
  "clear-claude" { Remove-Item .claude-token -ErrorAction SilentlyContinue; Write-Host "Removed. Run .\studio.ps1 start to apply." }
  default { Write-Host "usage: .\studio.ps1 start|stop|logs|set-claude|clear-claude" }
}
