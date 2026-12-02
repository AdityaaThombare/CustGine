<#
 One-command launcher for Windows PowerShell (also used by "Launch Customs Portal.bat").
   .\start.ps1            create/complete .env, build, start, wait until healthy
   .\start.ps1 -Demo      ...and (re)load DEVELOPMENT demo accounts/shipments (prints the password once)
   .\start.ps1 -Auto      like the default, but loads demo data automatically on the first run (empty database)
   .\start.ps1 -Open      open the portal in the default browser when ready
   .\start.ps1 -Stop | -Logs | -Status | -Reset   (Reset deletes the database and uploads after asking)
#>
param([switch]$Demo, [switch]$Auto, [switch]$Open, [switch]$Stop, [switch]$Logs, [switch]$Status, [switch]$Reset, [switch]$ExamData)
$ErrorActionPreference = "Continue"   # native docker output goes to stderr; failures are checked explicitly via $LASTEXITCODE
Set-Location $PSScriptRoot

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
  throw "Docker is not installed. Install Docker Desktop first: https://docs.docker.com/desktop/setup/install/windows-install/"
}

function Ensure-Docker {
  docker info *> $null
  if ($LASTEXITCODE -eq 0) { return }
  $exe = "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
  if (Test-Path $exe) {
    Write-Host "Starting Docker Desktop (this can take a minute)..."
    Start-Process $exe
  } else { throw "Docker is installed but not running. Start Docker Desktop and run this again." }
  for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep -Seconds 3
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { return }
  }
  throw "Docker did not start in time. Open Docker Desktop, wait until it says 'running', then try again."
}
Ensure-Docker

if ($Stop)   { docker compose down; return }
if ($Logs)   { docker compose logs -f --tail=100; return }
if ($Status) { docker compose ps; return }
if ($Reset)  { if ((Read-Host "This DELETES the database and uploaded documents. Type 'yes' to continue") -eq "yes") { docker compose down -v }; return }

$py = (Get-Command python -ErrorAction SilentlyContinue); if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { throw "Python 3 is required once, to create .env (standard library only): https://www.python.org/downloads/" }
& $py.Source scripts/init_env.py
if ($LASTEXITCODE -ne 0) { throw "init_env failed" }

function EnvVal($k, $default) {
  $v = [Environment]::GetEnvironmentVariable($k)
  if (-not $v -and (Test-Path .env)) {
    $line = Select-String -Path .env -Pattern "^$k=(.*)$" | Select-Object -First 1
    if ($line) { $v = $line.Matches[0].Groups[1].Value.Trim("'", '"') }
  }
  if ($v) { $v } else { $default }
}
function Save-EnvVal($k, $v) {
  $lines = if (Test-Path .env) { @(Get-Content .env) } else { @() }
  $found = $false
  $lines = $lines | ForEach-Object { if ($_ -match "^$k=") { $found = $true; "$k=$v" } else { $_ } }
  if (-not $found) { $lines += "$k=$v" }
  Set-Content -Path .env -Value $lines -Encoding UTF8
}
function Port-Busy($p) { [bool](Get-NetTCPConnection -State Listen -LocalPort $p -ErrorAction SilentlyContinue) }

# If this stack is not already running and a default port is taken by something else, pick the next free one.
$running = docker compose ps -q web 2>$null
if (-not $running) {
  foreach ($pair in @(@("WEB_PORT", 8000), @("HTTP_PORT", 80), @("DB_PUBLISH_PORT", 5432))) {
    $name = $pair[0]; $want = [int](EnvVal $name $pair[1])
    if (Port-Busy $want) {
      $p = $want + 1
      while (Port-Busy $p) { $p++ }
      Write-Host "Port $want is in use; using $p for $name."
      [Environment]::SetEnvironmentVariable($name, "$p", "Process")
      Save-EnvVal $name $p      # remember it so later launches use the same ports
    }
  }
}

$projectDrive = Get-PSDrive -Name ((Split-Path -Qualifier $PSScriptRoot).TrimEnd(':')) -ErrorAction SilentlyContinue
$dockerDrive = Get-PSDrive -Name C -ErrorAction SilentlyContinue
foreach ($drive in @($projectDrive, $dockerDrive) | Where-Object { $_ }) {
  if ($drive.Free -lt 3GB) {
    throw "Docker needs more free space on $($drive.Name): before it can rebuild images. Free at least 3 GB, then run this launcher again."
  }
}

docker compose up --build -d
if ($LASTEXITCODE -ne 0) {
  Write-Host "`nDocker Compose failed. Showing the latest service logs:" -ForegroundColor Red
  docker compose ps --all
  docker compose logs --tail 80
  throw "docker compose failed; review the Docker error above."
}
$web = EnvVal "WEB_PORT" "8000"; $http = EnvVal "HTTP_PORT" "80"

Write-Host -NoNewline "Waiting for the app to become healthy"
$ok = $false
for ($i = 0; $i -lt 150; $i++) {
  try { if ((Invoke-WebRequest "http://localhost:$web/healthz" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { $ok = $true; break } } catch {}
  Write-Host -NoNewline "."; Start-Sleep -Seconds 2
}
Write-Host ""
if (-not $ok) { throw "The app did not become healthy. Run .\start.ps1 -Logs to see why." }

if ($Auto -and -not $Demo) {
  $n = (docker compose exec -T web python manage.py shell -c "from customs.models import User; print(User.objects.count())" 2>$null | Select-Object -Last 1)
  if ("$n".Trim() -eq "0") { $Demo = $true; Write-Host "Empty database: loading demo data." }
}

if ($Demo) {
  $pw = $env:DEMO_PASSWORD
  if (-not $pw) { $pw = (& $py.Source -c "import secrets;print(secrets.token_urlsafe(14))").Trim() }
  docker compose exec -T web sh -c "python manage.py seed_demo --password $pw --reset-passwords 2>/dev/null" | Select-Object -Last 3
  Write-Host "`nDemo password for every demo_* account (shown once, not stored): $pw"
  Write-Host "  Sign in as demo_importer, demo_exporter, demo_officer1, demo_inspector1, demo_analyst or demo_admin"
}

if ($ExamData) {
  docker compose exec -T web python manage.py seed_exam_data
  if ($LASTEXITCODE -ne 0) { throw "Could not load the November exam sample data." }
}

Write-Host "`nReady:"
Write-Host "  Dashboard UI  : http://localhost:$http/   (React app with the live analysis demo)"
Write-Host "  Portals + API : http://localhost:$web/"
Write-Host "  Health        : http://localhost:$web/healthz"
if (-not $Demo) { Write-Host "  Demo users: .\start.ps1 -Demo   |   admin account: docker compose exec web python manage.py createsuperuser" }
Write-Host "  Stop with 'Stop Customs Portal.bat' (or .\start.ps1 -Stop)."
if ($Open) { Start-Process "http://localhost:$http/" }
