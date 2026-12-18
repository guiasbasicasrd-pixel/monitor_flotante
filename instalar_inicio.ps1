# Crea un acceso directo en la carpeta de Inicio de Windows
# para que el monitor se abra solo al encender el equipo.

$ErrorActionPreference = "Stop"
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $base "monitor.py"

$py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $py) {
    $py = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\pythonw.exe"
}
if (-not (Test-Path $py)) {
    $py = "C:\Program Files\Python312\pythonw.exe"
}
if (-not (Test-Path $py)) {
    Write-Host "No se encontro pythonw.exe. Instala Python 3 y vuelve a intentarlo."
    exit 1
}

$startup = [Environment]::GetFolderPath("Startup")
$lnk = Join-Path $startup "Monitor de sistema.lnk"

$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnk)
$sc.TargetPath = $py
$sc.Arguments = '"' + $script + '"'
$sc.WorkingDirectory = $base
$sc.Description = "Monitor flotante del sistema"
$sc.IconLocation = "shell32.dll,13"
$sc.Save()

# Tarea para LibreHardwareMonitor (temperatura). Necesita permisos de administrador.
$lhm = Join-Path $base "_sensor\LibreHardwareMonitor.exe"
if (Test-Path $lhm) {
    try {
        $act = New-ScheduledTaskAction -Execute $lhm -WorkingDirectory (Split-Path $lhm)
        $trg = New-ScheduledTaskTrigger -AtLogOn
        $trg.Delay = 'PT15S'
        $prn = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
            -LogonType Interactive -RunLevel Highest
        Register-ScheduledTask -TaskName "LibreHardwareMonitor" -Action $act `
            -Trigger $trg -Principal $prn -Force `
            -Description "Sensores para el monitor flotante" | Out-Null
        Write-Host "Temperatura: LibreHardwareMonitor arrancara con Windows."
    } catch {
        Write-Host "Aviso: no se pudo crear la tarea de temperatura (hace falta ser administrador)."
    }
}

Write-Host ""
Write-Host "Listo. El monitor se abrira automaticamente al iniciar sesion."
Write-Host "Acceso directo: $lnk"
