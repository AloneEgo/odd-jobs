# install.ps1 - register the Scheduled Task that reconnects a paired Bluetooth
# speaker/headphones after boot, resume from sleep and unlock.
# No administrator rights needed. ASCII only on purpose (PS 5.1 codepage).
#
#   powershell -ExecutionPolicy Bypass -File install.ps1
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Mac AABBCCDDEEFF
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall
#
# The exe is copied to %USERPROFILE%\bin\bt-audio and the task is registered
# under the current user; the task itself lives in Task Scheduler only.

param(
    [string]$Mac = "",
    [string]$TaskName = "bt-audio-autoconnect",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$src = $PSScriptRoot
$dst = Join-Path $env:USERPROFILE "bin\bt-audio"
$exe = Join-Path $dst "bt-audio.exe"

if ($Uninstall) {
    schtasks /Delete /TN $TaskName /F | Out-Null
    if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
    Write-Host "Removed task $TaskName and $dst"
    exit 0
}

if (-not (Test-Path (Join-Path $src "bt-audio.exe"))) {
    throw "bt-audio.exe not found next to install.ps1 - build it first (see README)"
}

New-Item -ItemType Directory -Force -Path $dst | Out-Null
Copy-Item (Join-Path $src "bt-audio.exe") $dst -Force

$argline = "--action auto"
if ($Mac -ne "") { $argline = "$argline --mac $($Mac.ToUpperInvariant())" }

$user = "$env:COMPUTERNAME\$env:USERNAME"
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Reconnect paired Bluetooth audio devices after boot, sleep resume and unlock. Runs bt-audio.exe; exits at once when everything is already connected.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <Delay>PT8S</Delay>
      <UserId>$user</UserId>
    </LogonTrigger>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Delay>PT5S</Delay>
      <Subscription>&lt;QueryList&gt;&lt;Query Id="0" Path="System"&gt;&lt;Select Path="System"&gt;*[System[Provider[@Name='Microsoft-Windows-Power-Troubleshooter'] and EventID=1]]&lt;/Select&gt;&lt;/Query&gt;&lt;/QueryList&gt;</Subscription>
    </EventTrigger>
    <SessionStateChangeTrigger>
      <Enabled>true</Enabled>
      <Delay>PT3S</Delay>
      <StateChange>SessionUnlock</StateChange>
      <UserId>$user</UserId>
    </SessionStateChangeTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <UseUnifiedSchedulingEngine>true</UseUnifiedSchedulingEngine>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT3M</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>8</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$exe</Command>
      <Arguments>$argline</Arguments>
    </Exec>
  </Actions>
</Task>
"@

$tmp = Join-Path $env:TEMP "bt-audio-task.xml"
[System.IO.File]::WriteAllText($tmp, $xml, [System.Text.Encoding]::Unicode)
schtasks /Create /XML $tmp /TN $TaskName /F | Out-Null
Remove-Item $tmp -Force

& $exe --action status
$connected = ($LASTEXITCODE -eq 0)
Write-Host ("Task '{0}' registered for {1}. exe: {2}" -f $TaskName, $user, $exe)
if ($connected) { Write-Host "Bluetooth audio device is connected now." }
else { Write-Host "Bluetooth audio device is not connected now - turn it on, it will be picked up on the next trigger or run: schtasks /Run /TN $TaskName" }
