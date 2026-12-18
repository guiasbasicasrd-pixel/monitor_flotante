# Quita el acceso directo de la carpeta de Inicio de Windows
# y la tarea de LibreHardwareMonitor (temperatura).

$startup = [Environment]::GetFolderPath("Startup")
$lnk = Join-Path $startup "Monitor de sistema.lnk"
if (Test-Path $lnk) {
    Remove-Item $lnk -Force
    Write-Host "Listo. El monitor ya no se abrira automaticamente."
} else {
    Write-Host "No habia un acceso directo instalado."
}

try {
    Unregister-ScheduledTask -TaskName "LibreHardwareMonitor" `
        -Confirm:$false -ErrorAction Stop
    Write-Host "Tarea de temperatura eliminada."
} catch {
    Write-Host "No habia tarea de temperatura instalada."
}
