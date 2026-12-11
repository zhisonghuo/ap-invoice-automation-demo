<#
.SYNOPSIS
  Deploys the demo's Azure resources (infra/main.bicep) into one resource group.

.DESCRIPTION
  Reads its settings from the private .env file (never committed):
    AZURE_CONFIG_DIR       Azure CLI profile folder to use (keeps this demo away from other logins)
    AZURE_SUBSCRIPTION_ID  the only subscription this script will deploy to
    ALERT_EMAIL            who receives the budget alert
  The script refuses to run if the signed-in subscription is not AZURE_SUBSCRIPTION_ID.

  -Mode WhatIf   show what would be created or changed (default, changes nothing)
  -Mode Create   deploy, then write DI_ENDPOINT, DI_KEY, FUNC_NAME, FUNC_URL to .env
  -Mode Verify   list the resources and call the Document Intelligence info endpoint

.EXAMPLE
  .\deploy.ps1 -Mode WhatIf
  .\deploy.ps1 -Mode Create
  .\deploy.ps1 -Mode Verify
#>
[CmdletBinding()]
param(
    [ValidateSet('WhatIf', 'Create', 'Verify')] [string] $Mode = 'WhatIf',
    [string] $ResourceGroup = 'rg-ap-invoice-demo',
    [string] $Location = 'australiaeast',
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
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed" }
    return $out
}

# 1. Use the demo's own Azure CLI profile and check the subscription.
$env:AZURE_CONFIG_DIR = (Get-EnvValue 'AZURE_CONFIG_DIR') -replace '^~', $HOME
$expected = Get-EnvValue 'AZURE_SUBSCRIPTION_ID'
$actual = Invoke-Az account show --query id -o tsv
if ($actual -ne $expected) { throw "Signed-in subscription is not the demo subscription. Stopping." }
Write-Host "subscription: OK (demo subscription)"

if ($Mode -eq 'Verify') {
    Invoke-Az resource list -g $ResourceGroup --query "[].{name:name, type:type, sku:sku.name}" -o table
    $endpoint = Get-EnvValue 'DI_ENDPOINT'
    $key = Get-EnvValue 'DI_KEY'
    $r = Invoke-WebRequest -Uri "$($endpoint.TrimEnd('/'))/documentintelligence/info?api-version=2024-11-30" -Headers @{ 'Ocp-Apim-Subscription-Key' = $key }
    Write-Host "document intelligence info: HTTP $($r.StatusCode) $($r.Content)"
    $func = Get-EnvValue 'FUNC_URL'
    $state = Invoke-Az resource show -g $ResourceGroup -n (Get-EnvValue 'FUNC_NAME') --resource-type Microsoft.Web/sites --query "[properties.state, properties.functionAppConfig.runtime.name, properties.functionAppConfig.runtime.version]" -o tsv
    Write-Host "function app: $func (state/runtime: $($state -join ' '))"
    return
}

# 2. Resource providers the template needs.
foreach ($p in 'Microsoft.Web', 'Microsoft.CognitiveServices', 'Microsoft.Storage', 'Microsoft.ManagedIdentity', 'Microsoft.Consumption') {
    if ((Invoke-Az provider show -n $p --query registrationState -o tsv) -ne 'Registered') {
        Write-Host "registering provider $p ..."
        Invoke-Az provider register -n $p --wait | Out-Null
    }
}
Write-Host "providers: OK"

# 3. Resource group and deployment.
Invoke-Az group create -n $ResourceGroup -l $Location --tags project=ap-invoice-demo purpose=portfolio-demo -o none
$template = Join-Path $PSScriptRoot 'main.bicep'
$start = (Get-Date -Day 1).ToString('yyyy-MM-01')
# Parameters go through a temp file: PowerShell drops the quotes from JSON passed on the az command line.
$paramFile = Join-Path ([IO.Path]::GetTempPath()) 'apdemo-infra.parameters.json'
@{
    '$schema'      = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
    contentVersion = '1.0.0.0'
    parameters     = @{
        budgetStartDate = @{ value = $start }
        alertEmails     = @{ value = @((Get-EnvValue 'ALERT_EMAIL')) }
    }
} | ConvertTo-Json -Depth 5 | Set-Content -Path $paramFile -Encoding utf8
$params = @('--parameters', "@$paramFile")

if ($Mode -eq 'WhatIf') {
    & az deployment group what-if -g $ResourceGroup -f $template @params --result-format ResourceIdOnly
    return
}

$out = Invoke-Az deployment group create -g $ResourceGroup -n apdemo-infra -f $template @params --query properties.outputs -o json | ConvertFrom-Json
Write-Host "deployed: $($out.functionAppName.value), $($out.documentIntelligenceName.value)"

# 4. Save the values later tasks need to the private .env file.
Set-EnvValue 'DI_ENDPOINT' $out.documentIntelligenceEndpoint.value
Set-EnvValue 'DI_KEY' (Invoke-Az cognitiveservices account keys list -g $ResourceGroup -n $out.documentIntelligenceName.value --query key1 -o tsv)
Set-EnvValue 'FUNC_NAME' $out.functionAppName.value
Set-EnvValue 'FUNC_URL' $out.functionAppUrl.value
