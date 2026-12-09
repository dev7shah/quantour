<#
.SYNOPSIS
Registers or starts a Windows Scheduled Task running the Quantour local acquisition scheduler at logon.
Run as current user inside the Quantour repository checkout.
#>
param(
    [string]$RepoRoot = (Resolve-Path "$PSScriptRoot\..\..").Path,
    [ValidateSet("lightweight", "full", "market_only", "corporate_only", "regulatory_only", "offline")]
    [string]$Profile = "lightweight"
)

$QuantourExe = Join-Path $RepoRoot ".venv\Scripts\quantour.exe"
if (-not (Test-Path $QuantourExe)) {
    Write-Error "Missing Quantour CLI at $QuantourExe. Create .venv and run pip install -e . first."
    exit 1
}

$Action = New-ScheduledTaskAction `
    -Execute $QuantourExe `
    -Argument "scheduler run --profile $Profile --poll-seconds 30" `
    -WorkingDirectory $RepoRoot

$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask `
    -TaskName "QuantourScheduler" `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Quantour continuous financial data acquisition scheduler ($Profile)" `
    -Force

Write-Host "Registered Windows Scheduled Task 'QuantourScheduler' for $RepoRoot"
