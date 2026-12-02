# NexoMesh: firewall + autoarranque en Windows. Ejecutar en PowerShell COMO ADMINISTRADOR
# (solo administrador de TU laptop, no del router).
param([string]$Python = "python", [string]$AgentDir = (Resolve-Path "$PSScriptRoot\..\agent-py"))

# 1) Permitir latidos UDP y API HTTP solo en perfiles Privado (y Público si usas hotspot del móvil)
New-NetFirewallRule -DisplayName "NexoMesh UDP 47800" -Direction Inbound -Protocol UDP -LocalPort 47800 -Action Allow -Profile Private,Public -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName "NexoMesh TCP 47801" -Direction Inbound -Protocol TCP -LocalPort 47801 -Action Allow -Profile Private,Public -ErrorAction SilentlyContinue

# 2) Autoarranque al iniciar sesión (sin consola) usando pythonw
$pyw = (Get-Command $Python).Source -replace 'python.exe$','pythonw.exe'
$action  = New-ScheduledTaskAction -Execute $pyw -Argument "-m nexo_agent run --no-browser" -WorkingDirectory $AgentDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$set     = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "NexoMesh Agent" -Action $action -Trigger $trigger -Settings $set -Force
Write-Host "Listo. UI en http://127.0.0.1:47801/"
