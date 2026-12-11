<#
.SYNOPSIS
  Publishes function_app/ (rules engine + HTTP wrapper) to the demo Function App and saves its key.

.DESCRIPTION
  Reads AZURE_CONFIG_DIR, AZURE_SUBSCRIPTION_ID and FUNC_NAME from the private .env file and refuses
  to run against any other subscription. Zips function_app/ without tests (see .funcignore), runs a
  zip deploy with a remote build (Flex Consumption installs requirements.txt in Azure), then writes
  the default function key to .env as FUNC_KEY. The key is never printed.

.EXAMPLE
  .\publish_function.ps1
#>
[CmdletBinding()]
param(
    [string] $ResourceGroup = 'rg-ap-invoice-demo',
    [string] $EnvFile = "$env:LOCALAPPDATA\ap-invoice-demo\.env"
)
$ErrorActionPreference = 'Stop'

function Get-EnvValue([string]$Key) {
    $line = Get-Content $EnvFile | Where-Object { $_ -match "^$Key=" } | Select-Object -First 1
    if (-not $line -or -not ($line -split '=', 2)[1]) { throw "$Key is missing in $EnvFile" }
    return ($line -split '=', 2)[1].Trim()
}

function Set-EnvValue([string]$Key, [string]$Value) {
    $lines = @(Get-Content $EnvFile)
    if ($lines -match "^$Key=") { $lines = $lines -replace "^$Key=.*", "$Key=$Value" } else { $lines += "$Key=$Value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding utf8
    Write-Host "  .env: $Key set"
}

function Invoke-Az {
    $out = & az @args
    if ($LASTEXITCODE -ne 0) { throw "az $($args[0..2] -join ' ') failed" }
    return $out
}

# 1. Demo Azure profile + subscription guard.
$env:AZURE_CONFIG_DIR = (Get-EnvValue 'AZURE_CONFIG_DIR') -replace '^~', $HOME
if ((Invoke-Az account show --query id -o tsv) -ne (Get-EnvValue 'AZURE_SUBSCRIPTION_ID')) {
    throw "Signed-in subscription is not the demo subscription. Stopping."
}
Write-Host "subscription: OK (demo subscription)"
$name = Get-EnvValue 'FUNC_NAME'

# 2. Package function_app/ without tests and caches.
$src = Join-Path $PSScriptRoot '..\function_app' | Resolve-Path
$stage = Join-Path $env:LOCALAPPDATA 'ap-invoice-demo\publish'
$zip = Join-Path $env:LOCALAPPDATA 'ap-invoice-demo\function_app.zip'
Remove-Item $stage, $zip -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $stage | Out-Null
Copy-Item "$src\function_app.py", "$src\host.json", "$src\requirements.txt" $stage
Copy-Item "$src\ap_rules" $stage -Recurse
Get-ChildItem $stage -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Compress-Archive -Path "$stage\*" -DestinationPath $zip
Write-Host "package: $((Get-ChildItem $stage -Recurse -File).Count) files"

# 3. Zip deploy with remote build.
Write-Host "deploying to the function app (remote build, takes 1-3 minutes)..."
Invoke-Az functionapp deployment source config-zip -g $ResourceGroup -n $name --src $zip --build-remote true -o none
Remove-Item $stage, $zip -Recurse -Force

# 4. Show the functions and save the default function key (never printed).
Invoke-Az functionapp function list -g $ResourceGroup -n $name --query "[].{name:name, url:invokeUrlTemplate}" -o table
$key = Invoke-Az functionapp keys list -g $ResourceGroup -n $name --query functionKeys.default -o tsv
if (-not $key) { throw "No default function key returned." }
Set-EnvValue 'FUNC_KEY' $key
