$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

& docker compose up --build -d
if ($LASTEXITCODE -ne 0) {
    throw "Docker Compose failed to start VoiceGuard."
}

$publishedAddress = (& docker compose port web 5000 | Out-String).Trim()
$portMatch = [regex]::Match($publishedAddress, ":(\d+)$")
if ($LASTEXITCODE -ne 0 -or -not $portMatch.Success) {
    throw "Could not determine the published VoiceGuard web port."
}

$appUrl = "http://127.0.0.1:$($portMatch.Groups[1].Value)"
$healthUrl = "$appUrl/healthz"
$ready = $false

for ($attempt = 0; $attempt -lt 60; $attempt++) {
    $healthResponse = & curl.exe --silent --fail --max-time 2 $healthUrl 2>$null
    if ($LASTEXITCODE -eq 0 -and $healthResponse -match '"status"\s*:\s*"ok"') {
        $ready = $true
        break
    }
    Start-Sleep -Seconds 2
}

if (-not $ready) {
    & docker compose ps
    & docker compose logs --tail 50 web
    throw "VoiceGuard did not become healthy. Check the Compose output above."
}

Start-Process $appUrl
Write-Host "VoiceGuard is ready at $appUrl"
