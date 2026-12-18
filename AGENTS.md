# AGENTS.md — Monitor flotante

Widget de escritorio Windows en **un solo archivo Python** (`monitor.py`, ~1.9k líneas; Tkinter + psutil + ctypes). No hay git, tests, CI ni manifiesto de dependencias. La verificación es ejecutarlo y mirar la pantalla.

Todas las rutas llevan espacios (OneDrive): **cita siempre** en PowerShell.

## Comandos

```powershell
# Comprobar sintaxis (lo único parecido a un test)
python -c "import ast; ast.parse(open('monitor.py',encoding='utf-8').read())"

# Reiniciar tras cambiar código (mata la instancia y relanza sin consola)
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*monitor_flotante*' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep 1
Remove-Item error.log -ErrorAction SilentlyContinue
wscript "Iniciar monitor.vbs"
```

- Python 3.12 en `C:\Program Files\Python312` (`python`/`pythonw`); psutil 7.2.2 ya instalado. No hay venv.
- `python monitor.py` **bloquea** la consola: úsalo en una segunda terminal para depurar.
- `pythonw` se traga los tracebacks de callbacks Tk; solo escribe `error.log` si `main()` falla al arrancar. Para ver errores de UI, mata la instancia `pythonw` y ejecuta `python monitor.py`.
- Mutex `Local\MonitorSistemaFlotante`: una segunda instancia sale en silencio. Por eso hay que matar la actual antes de probar en consola.

## Arquitectura

- `monitor.py`: utilidades/constantes → `GpuPdh` (contadores PDH vía ctypes) → `Sampler` (hilo) → `MonitorWidget` (Tk) → `main()` (DPI + mutex).
- `Sampler` muestrea ~1 s y publica un dict `snapshot()` con `seq`; la UI lo consume en `_tick` cada 60 ms. No metas llamadas bloqueantes en `_tick`.
- La temperatura va en **otro hilo** (`_temp_loop`, cada ~3 s) porque el JSON de LibreHardwareMonitor puede tardar; escribe `self.sensors`. El sampler nunca debe esperar a LHM.
- Gráficos: deque de 60 s por bloque, dibujado en `_draw_graphs`. Historial de red con autoescala.
- Sensores bajo demanda: globo al pasar el mouse (`_show_tip`) y ventanitas fijas al hacer clic (`self.pins`, una por bloque). `_tip_content` fusiona `snapshot` + `LHM`. El globo se suprime solo para el bloque que ya tiene ventanita fija; si hay otras abiertas, se coloca debajo para no taparlas.
- Layout: 5 columnas iguales; dos vistas en `VIEWS`: normal `960x108` y barra `960x96`. El botón ▴/▾ de la esquina y el menú llaman a `_toggle_view` → `_apply_view`, que reconstruye el canvas (no reutiliza items). Usa `self.h`/`VIEWS[self.view]` para coordenadas, nunca constantes; las columnas se calculan desde `W` y `geometry` exige enteros.
- Disco: `config.json` guarda `disk` como punto de montaje (`"C:\\"`, `"D:\\"`) o `"total"`. Solo lista discos fijos; la etiqueta sale de `GetVolumeInformationW`.
- Textos de UI y `LEEME.txt` en **español**, con coma decimal (`fmt_num`). Mantén ese estilo.

## LibreHardwareMonitor (temperatura real)

- Vive en `_sensor\` (portable, no editar DLLs) y publica en `http://127.0.0.1:8085/data.json`.
- Arranca elevado por la tarea programada **`LibreHardwareMonitor`** (Highest, al iniciar sesión, retardo 15 s) y queda en la bandeja. No la borres.
- Su config es `_sensor\LibreHardwareMonitor.config` (XML `appSettings`). Claves necesarias: `startMinMenuItem`, `minTrayMenuItem`, `runWebServerMenuItem`, `listenerPort=8085`.
- **Trampa de la versión 0.9.6**: `listenerIp` no admite loopback y acaba escuchando en `0.0.0.0`. El acceso remoto lo corta la regla de firewall **`LibreHardwareMonitor (solo local)`** (TCP 8085 inbound, Block). No la elimines.
- El sensor ACPI de este Dell OptiPlex 3020 es fijo (~28/30 °C) y no sirve; la iGPU HD 4400 no expone temperatura. Si LHM no está, la UI muestra `—`.
- Reiniciar LHM (requiere consola elevada):

```powershell
Stop-Process -Name LibreHardwareMonitor -Force
Start-ScheduledTask LibreHardwareMonitor
Invoke-WebRequest 'http://127.0.0.1:8085/data.json' -UseBasicParsing -TimeoutSec 10
```

## Arranque con Windows

- Conviven dos cosas: acceso directo `Monitor de sistema.lnk` en la carpeta Inicio (widget) y la tarea `LibreHardwareMonitor` (sensores).
- `instalar_inicio.ps1` crea ambas (necesita administrador); `quitar_inicio.ps1` elimina ambas. Los `.bat` son solo envoltorios.

## Gotchas de Tk/Windows ya resueltos

- `geometry()` exige enteros: coordenadas flotantes lanzan `TclError: bad geometry specifier`. Castea con `int()`.
- Color clave de transparencia: `#ff00fe` (`TRANSPARENT`). No lo uses en el diseño.
- Globo: `WS_EX_TRANSPARENT` para que el clic lo atraviese. Ventanitas fijas: `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` para no robar el foco.
- El widget y los popups son `overrideredirect` + `-topmost`; el tamaño del canvas debe actualizarse junto con `geometry`.
- Clic vs arrastre: se abre ventanita si el puntero se mueve <5 px (`_maybe_drag`). No vuelvas a arrastrar desde `ButtonPress` sin ese umbral.
- `config.json` se guarda al arrastrar/cerrar; los cambios manuales requieren reiniciar el widget.
