<#
.SYNOPSIS
  Microsoft 365 setup for the AP invoice demo. Idempotent: safe to re-run.

.DESCRIPTION
  Run one step at a time (each step signs in with a device code):
    -Step Mailboxes   shared mailboxes "AP Invoices" + "Supplier Inbox (Demo)", Full Access + Send As for the admin
    -Step Persona     set the finance manager's job title / department
    -Step Team        Team "AP Team (Demo)" (private) + channel "Invoice exceptions", finance manager as member
    -Step Library     document library "Invoices" with folders Inbox, Posted, Rejected, Parked on the team site
    -Step Verify      read back everything above
  IDs and URLs are written to the local .env (outside the repo). Nothing tenant-specific lives in this file.

.EXAMPLE
  .\m365_setup.ps1 -Step Mailboxes -TenantDomain <tenant>.onmicrosoft.com -Admin <admin-upn> -FinanceManager <finance-manager-upn>
#>
param(
    [Parameter(Mandatory)][ValidateSet('Mailboxes', 'Persona', 'Team', 'Library', 'Verify')][string]$Step,
    [Parameter(Mandatory)][string]$TenantDomain,
    [Parameter(Mandatory)][string]$Admin,
    [Parameter(Mandatory)][string]$FinanceManager,
    [string]$EnvFile = "$env:LOCALAPPDATA\ap-invoice-demo\.env"
)
$ErrorActionPreference = 'Stop'

$TeamName    = 'AP Team (Demo)'
$ChannelName = 'Invoice exceptions'
$LibraryName = 'Invoices'
$Folders     = 'Inbox', 'Posted', 'Rejected', 'Parked'
$Mailboxes   = @(
    @{ Alias = 'ap-invoices';    Name = 'AP Invoices' },
    @{ Alias = 'supplier-inbox'; Name = 'Supplier Inbox (Demo)' }
)

function Set-EnvValue([string]$Key, [string]$Value) {
    $lines = if (Test-Path $EnvFile) { @(Get-Content $EnvFile) } else { @() }
    $found = $false
    $lines = $lines | ForEach-Object { if ($_ -match "^$Key=") { $found = $true; "$Key=$Value" } else { $_ } }
    if (-not $found) { $lines += "$Key=$Value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding utf8
    Write-Host "  .env: $Key set"
}

function Connect-DemoGraph {
    Connect-MgGraph -UseDeviceCode -NoWelcome -TenantId $TenantDomain `
        -Scopes 'User.ReadWrite.All', 'Group.ReadWrite.All', 'Team.Create', 'Channel.Create', 'TeamMember.ReadWrite.All', 'Sites.Manage.All'
    $ctx = Get-MgContext
    if ($ctx.Account -ne $Admin) { throw "Signed in as $($ctx.Account), expected $Admin. Run Disconnect-MgGraph and retry." }
}

function G([string]$Method, [string]$Uri, $Body) {
    # Microsoft Graph REST call via the signed-in Microsoft.Graph.Authentication session (no extra modules needed)
    if ($null -ne $Body) { return Invoke-MgGraphRequest -Method $Method -Uri $Uri -Body ($Body | ConvertTo-Json -Depth 10) -ContentType 'application/json' }
    return Invoke-MgGraphRequest -Method $Method -Uri $Uri
}

function Find-Group([string]$Name) {
    $f = [uri]::EscapeDataString("displayName eq '$Name' and resourceProvisioningOptions/Any(x:x eq 'Team')")
    return (G GET "v1.0/groups?`$filter=$f&`$select=id,displayName").value | Select-Object -First 1
}

function Get-TeamDrive {
    $group = Find-Group $TeamName
    if (-not $group) { throw "Team '$TeamName' not found; run -Step Team first." }
    $site = G GET "v1.0/groups/$($group.id)/sites/root"
    $list = (G GET "v1.0/sites/$($site.id)/lists?`$select=id,displayName").value | Where-Object { $_.displayName -eq $LibraryName } | Select-Object -First 1
    return @{ Group = $group; Site = $site; List = $list }
}

switch ($Step) {
    'Mailboxes' {
        Connect-ExchangeOnline -Device -UserPrincipalName $Admin -ShowBanner:$false
        foreach ($m in $Mailboxes) {
            $smtp = "$($m.Alias)@$TenantDomain"
            if (Get-Mailbox -Identity $smtp -ErrorAction SilentlyContinue) {
                Write-Host "exists:  $($m.Name) <$smtp>"
            } else {
                New-Mailbox -Shared -Name $m.Name -DisplayName $m.Name -Alias $m.Alias -PrimarySmtpAddress $smtp | Out-Null
                Write-Host "created: $($m.Name) <$smtp>"
            }
            Add-MailboxPermission -Identity $smtp -User $Admin -AccessRights FullAccess -InheritanceType All -AutoMapping $false -WarningAction SilentlyContinue | Out-Null
            Add-RecipientPermission -Identity $smtp -Trustee $Admin -AccessRights SendAs -Confirm:$false -WarningAction SilentlyContinue | Out-Null
            Write-Host "         Full Access + Send As for $Admin"
        }
        $plusOff = (Get-OrganizationConfig).DisablePlusAddressInRecipients
        Write-Host "plus addressing (supplier-inbox+name@): $(if ($plusOff) {'DISABLED'} else {'enabled'})"
        Set-EnvValue 'SHARED_MAILBOX' "ap-invoices@$TenantDomain"
        Set-EnvValue 'SUPPLIER_INBOX' "supplier-inbox@$TenantDomain"
        Disconnect-ExchangeOnline -Confirm:$false
    }
    'Persona' {
        Connect-DemoGraph
        G PATCH "v1.0/users/$FinanceManager" @{ jobTitle = 'Finance Manager'; department = 'Finance' } | Out-Null
        $u = G GET "v1.0/users/$($FinanceManager)?`$select=displayName,jobTitle,department"
        Write-Host "finance manager: $($u.displayName) | $($u.jobTitle) | $($u.department)"
        Set-EnvValue 'FINANCE_MANAGER_UPN' $FinanceManager
    }
    'Team' {
        Connect-DemoGraph
        $group = Find-Group $TeamName
        if (-not $group) {
            $adminId = (G GET "v1.0/users/$($Admin)?`$select=id").id
            G POST 'v1.0/teams' @{
                'template@odata.bind' = "https://graph.microsoft.com/v1.0/teamsTemplates('standard')"
                displayName = $TeamName
                description = 'Synthetic demo: AP invoice exceptions and approvals'
                visibility  = 'Private'
                members     = @(@{
                    '@odata.type'     = '#microsoft.graph.aadUserConversationMember'
                    roles             = @('owner')
                    'user@odata.bind' = "https://graph.microsoft.com/v1.0/users('$adminId')"
                })
            } | Out-Null
            Write-Host "creating team (takes 1-3 minutes)..."
            for ($i = 0; $i -lt 30 -and -not $group; $i++) { Start-Sleep -Seconds 10; $group = Find-Group $TeamName }
            if (-not $group) { throw "Team not visible after 5 minutes; re-run -Step Team." }
            for ($i = 0; $i -lt 30; $i++) { try { G GET "v1.0/teams/$($group.id)" | Out-Null; break } catch { Start-Sleep -Seconds 10 } }
        }
        Write-Host "team:    $TeamName ($($group.id))"
        $fmId = (G GET "v1.0/users/$($FinanceManager)?`$select=id").id
        $members = (G GET "v1.0/teams/$($group.id)/members").value
        if (-not ($members | Where-Object { $_.userId -eq $fmId })) {
            G POST "v1.0/teams/$($group.id)/members" @{
                '@odata.type' = '#microsoft.graph.aadUserConversationMember'; roles = @()
                'user@odata.bind' = "https://graph.microsoft.com/v1.0/users('$fmId')"
            } | Out-Null
        }
        Write-Host "member:  $FinanceManager"
        $channel = (G GET "v1.0/teams/$($group.id)/channels").value | Where-Object { $_.displayName -eq $ChannelName } | Select-Object -First 1
        if (-not $channel) {
            $channel = G POST "v1.0/teams/$($group.id)/channels" @{ displayName = $ChannelName; membershipType = 'standard'; description = 'Duplicates, write-back failures and other AP alerts' }
        }
        Write-Host "channel: $ChannelName ($($channel.id))"
        Set-EnvValue 'TEAM_ID' $group.id
        Set-EnvValue 'CHANNEL_ID' $channel.id
    }
    'Library' {
        Connect-DemoGraph
        $t = Get-TeamDrive
        $list = $t.List
        if (-not $list) {
            $list = G POST "v1.0/sites/$($t.Site.id)/lists" @{ displayName = $LibraryName; list = @{ template = 'documentLibrary' } }
            Write-Host "created library: $LibraryName"
        } else { Write-Host "exists:  library $LibraryName" }
        $drive = G GET "v1.0/sites/$($t.Site.id)/lists/$($list.id)/drive"
        $existing = (G GET "v1.0/drives/$($drive.id)/root/children?`$select=name").value.name
        foreach ($f in $Folders) {
            if ($existing -contains $f) { Write-Host "exists:  folder $f"; continue }
            G POST "v1.0/drives/$($drive.id)/root/children" @{ name = $f; folder = @{}; '@microsoft.graph.conflictBehavior' = 'fail' } | Out-Null
            Write-Host "created: folder $f"
        }
        Set-EnvValue 'SITE_URL' $t.Site.webUrl
        Set-EnvValue 'LIBRARY_DRIVE_ID' $drive.id
    }
    'Verify' {
        Connect-DemoGraph
        foreach ($m in $Mailboxes) {
            $ok = $true; try { G GET "v1.0/users/$($m.Alias)@$($TenantDomain)?`$select=id" | Out-Null } catch { $ok = $false }
            Write-Host ("mailbox  {0,-24} {1}" -f $m.Name, $(if ($ok) { 'OK' } else { 'MISSING' }))
        }
        $t = Get-TeamDrive
        $channels = ((G GET "v1.0/teams/$($t.Group.id)/channels").value.displayName) -join ', '
        $memberNames = ((G GET "v1.0/teams/$($t.Group.id)/members").value.displayName) -join ', '
        Write-Host "team     $TeamName -> members: $memberNames | channels: $channels"
        $drive = G GET "v1.0/sites/$($t.Site.id)/lists/$($t.List.id)/drive"
        $names = ((G GET "v1.0/drives/$($drive.id)/root/children?`$select=name").value.name | Sort-Object) -join ', '
        Write-Host "library  $LibraryName -> folders: $names"
        $fm = G GET "v1.0/users/$($FinanceManager)?`$select=displayName,jobTitle,department"
        Write-Host "persona  $($fm.displayName) | $($fm.jobTitle) | $($fm.department)"
    }
}
