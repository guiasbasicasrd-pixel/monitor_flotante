# Monitor de sistema flotante

Widget ligero para el escritorio de Windows hecho en **Python + Tkinter + psutil** (un solo archivo `monitor.py`). Muestra en una sola fila el estado del equipo y, al pasar el mouse o hacer clic en cada bloque, sensores detallados.

## Bloques

`CPU | MEMORIA | DISCO | ETHERNET | GPU`

Cada bloque muestra el porcentaje de uso, un gráfico del último minuto y un dato extra.

### Sensores en el globo / ventanita fija

- **CPU:** temperatura, consumo (W), frecuencia, carga por núcleo, tiempo encendido y cantidad de procesos.
- **MEMORIA:** RAM usada, disponible y total, memoria virtual y paginación real.
- **DISCO:** temperatura, actividad, lectura/escritura, cola de disco, tiempo de respuesta y espacio libre.
- **ETHERNET:** subida, bajada, datos totales, IP local, puerta de enlace y latencia (ping al router).
- **GPU:** temperatura (si existe), consumo, carga D3D, VRAM y velocidad del ventilador (si el equipo expone el sensor). En gráficas integradas, VRAM muestra la memoria compartida usada/total.

### Alertas por umbral

Cuando el uso o la temperatura supera el umbral, el bloque cambia a color de alerta. Los umbrales se pueden cambiar en `config.json` (sección `thresholds`); si no están, se usan estos valores:

```json
"thresholds": {
  "cpu": 90, "ram": 90, "disk": 90, "gpu": 90,
  "temp_cpu": 80, "temp_gpu": 80, "temp_hdd": 75
}
```

## Uso

1. Requiere **Windows 10/11**, Python 3 (probado con 3.12) y `psutil` (`pip install psutil`).
2. Ejecuta `Iniciar monitor.vbs` (doble clic) para abrirlo sin ventana de consola.
3. Arrastra el widget para moverlo. Clic derecho para opciones (opacidad, siempre visible, elegir disco, vista normal/barra, salir).
4. Pasa el mouse por un bloque para ver el globo; haz clic para dejarlo fijo como ventanita arrastrable.

Para arrancar automáticamente con Windows: `Agregar al inicio.bat` (o `instalar_inicio.ps1` como administrador), que además registra la tarea `LibreHardwareMonitor`. Para quitarlo: `Quitar del inicio.bat`.

## Temperatura y sensores extra

La carpeta `_sensor/` incluye **LibreHardwareMonitor** en modo portable. Publica los sensores en `http://127.0.0.1:8085/data.json` y se ejecuta con permisos elevados mediante la tarea programada `LibreHardwareMonitor`. Si no está en marcha, los sensores que dependen de él aparecen como `—`.

El resto de métricas (CPU, RAM, red, paginación, actividad/cola/respuesta del disco, IP y latencia) se leen con `psutil`, contadores PDH de Windows y comandos del sistema, sin depender de LibreHardwareMonitor.

## Archivos

- `monitor.py`: programa principal.
- `Iniciar monitor.vbs`: lanzador sin consola.
- `_sensor/`: LibreHardwareMonitor portable y su configuración.
- `instalar_inicio.ps1` / `quitar_inicio.ps1`: instalar/quitar el arranque automático.
- `LEEME.txt`: guía detallada en español.
- `config.json`: se genera al mover o cerrar el widget (posición, opacidad, disco, vista y umbrales).

## Créditos

- [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor), incluido en `_sensor/` sin modificaciones (licencia MPL-2.0).
