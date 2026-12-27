# Starts Skyhop on Windows; called by windows.bat. Needs no administrator rights.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path -Parent $PSScriptRoot
$system = 'windows-x64'
$runtime = Join-Path $root "runtime\$system"
$live = Join-Path $runtime 'app'
$stamp = (Get-Content -LiteralPath "$root\setup\stamp.txt" -Raw).Trim()

function Fail([string]$text) { Write-Host "`n  $text`n" -ForegroundColor Yellow; exit 1 }
function Same([string]$file, [string]$sum) {
  (Test-Path -LiteralPath $file) -and ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -eq $sum)
}

function Draw([int]$percent, [string]$label) { # one line that fits the console, drawn over itself
  if ([Console]::IsOutputRedirected) { return }
  $columns = [Math]::Max([Console]::WindowWidth, 20)
  $size = [Math]::Min([int][Math]::Floor($columns / 3), 30)
  $full = [int][Math]::Floor([Math]::Min($percent, 100) * $size / 100)
  $text = '  ' + ([string][char]0x2588 * $full) + ([string][char]0x2591 * ($size - $full)) + (' {0,3}%  ' -f $percent) + $label
  if ($text.Length -gt $columns - 1) { $text = $text.Substring(0, $columns - 1) }
  [Console]::Write("`r" + $text)
}
function Fetch([string]$url, [string]$file, [long]$size, [string]$label) {
  $arguments = '-fsSL --retry 4 --retry-delay 2 -C - -o "{0}" "{1}"' -f $file, $url
  $curl = Start-Process "$env:SystemRoot\System32\curl.exe" -ArgumentList $arguments -NoNewWindow -PassThru
  $null = $curl.Handle # without this, Windows PowerShell forgets the exit code
  while (-not $curl.WaitForExit(200)) {
    $got = if (Test-Path -LiteralPath $file) { (New-Object IO.FileInfo $file).Length } else { 0 }
    Draw ([int]($got * 100 / $size)) $label
  }
  if ($curl.ExitCode -eq 0) { Draw 100 $label }
  if (-not [Console]::IsOutputRedirected) { Write-Host '' }
  return $curl.ExitCode -eq 0
}

if (-not [Environment]::Is64BitOperatingSystem) { Fail 'Skyhop needs 64-bit Windows 10 or 11.' }
try { New-Item -ItemType Directory -Force $runtime, "$root\data" | Out-Null } catch { Fail 'This drive is read-only. Skyhop needs to save its files on it.' }

$ready = "$runtime\ready.txt"
$isReady = (Test-Path -LiteralPath $ready) -and ((Get-Content -LiteralPath $ready -Raw).Trim() -eq $stamp) -and (Test-Path -LiteralPath "$live\electron\Skyhop.exe")
if (-not $isReady) {
  if (Get-Process Skyhop -ErrorAction SilentlyContinue | Where-Object { $_.Path -like "$live\*" }) { Fail 'Skyhop is still running. Quit it first, then start this again.' }
  Write-Host "`n  Welcome to Skyhop. The first start sets things up and takes a few minutes.`n"
  $line = Get-Content -LiteralPath "$root\setup\python.tsv" | Where-Object { $_ -like "$system`t*" }
  $null, $url, $sum, $size = $line -split "`t"
  $folder = if ($env:SKYHOP_DOWNLOADS) { $env:SKYHOP_DOWNLOADS } else { "$runtime\downloads" }
  New-Item -ItemType Directory -Force $folder | Out-Null
  $python = "$folder\python.tar.gz"
  if (-not (Same $python $sum)) {
    if (-not (Fetch $url "$python.part" $size 'Getting ready')) { Fail 'Could not download Python. Check the internet connection and start again.' }
    if (-not (Same "$python.part" $sum)) { Remove-Item -LiteralPath "$python.part"; Fail 'The Python download was damaged. Start again to retry.' }
    Move-Item -LiteralPath "$python.part" -Destination $python -Force
  }
  $stage = Join-Path $runtime 'new'
  if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
  New-Item -ItemType Directory $stage | Out-Null
  & "$env:SystemRoot\System32\tar.exe" -xzf $python -C $stage
  if ($LASTEXITCODE) { Fail 'Could not unpack Python.' }
  $with = '--root', $root, '--system', $system, '--stage', $stage, '--stamp', $stamp
  $code = 3
  if (-not $env:SKYHOP_TERMINAL) {
    Write-Host '  Carrying on in the Skyhop window.'
    & "$stage\python\python.exe" -I "$root\setup\window.py" @with
    $code = $LASTEXITCODE
  }
  if ($code -eq 130) { Write-Host '  Setup was stopped. Start Skyhop again to carry on.'; exit 0 }
  if ($code -eq 1) { Fail "Setup didn't finish. Start Skyhop again to retry." }
  if ($code -ne 0) {
    & "$stage\python\python.exe" -I "$root\setup\setup.py" @with
    if ($LASTEXITCODE) { exit 1 }
  }
  if (Test-Path -LiteralPath $live) { Remove-Item -LiteralPath $live -Recurse -Force }
  Move-Item -LiteralPath $stage -Destination $live
}
Start-Process -FilePath "$live\electron\Skyhop.exe" -ArgumentList "`"--skyhop-root=$root`"" -WorkingDirectory "$live\electron"
exit 0
