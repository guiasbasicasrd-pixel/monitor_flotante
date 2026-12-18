# -*- coding: utf-8 -*-
"""
Monitor de sistema flotante para el escritorio
----------------------------------------------
Widget ligero (Python + Tkinter + psutil) que muestra en una fila:
CPU, memoria RAM, disco, red y GPU.

Se puede arrastrar, recuerda su posicion y se queda siempre visible.
Clic derecho para opciones.  Clic en la "x" (al pasar el mouse) para cerrar.
Al pasar el mouse por un bloque se ve un globo; al hacer clic se queda fijo.
"""

import ctypes
import json
import math
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import traceback
import urllib.request
from collections import deque

import tkinter as tk

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
LOG_PATH = os.path.join(APP_DIR, "error.log")
_MUTEX = None

# ---------------------------------------------------------------- apariencia
W = 960
PAD_X = 18
TRANSPARENT = "#ff00fe"          # color clave (no se usa en el diseno)
CARD_BG = "#0f141b"
CARD_EDGE = "#1e2733"
CARD_EDGE_HOVER = "#2f4054"
CARD_TOP_HIGHLIGHT = "#212c39"
DIVIDER = "#1a222d"
TEXT = "#eef4fb"
TEXT_UNIT = "#8b99a9"
TEXT_LABEL = "#94a3b6"
TEXT_DETAIL = "#7d8a9a"
TRACK = "#1b2430"
GRIP = "#2b3746"

ACCENTS = {
    "cpu": "#5aa9ff",
    "ram": "#b18cff",
    "disk": "#3ddc97",
    "net": "#38d6e8",
    "gpu": "#ffc857",
}

FONT_LABEL = ("Segoe UI Semibold", 8)
FONT_VALUE = ("Segoe UI Semibold", 19)
FONT_UNIT = ("Segoe UI Semibold", 8)
FONT_DETAIL = ("Segoe UI", 8)

# Dos alturas: normal (108 px) y barra (96 px). Todo el dibujo se reajusta.
VIEWS = {
    "normal": {
        "h": 108, "radius": 16, "label_y": 23, "value_y": 51,
        "unit_y": 55, "graph_top": 68, "graph_bot": 82, "detail_y": 95,
        "sep_top": 24, "sep_bot": 90, "value_font": 19, "unit_font": 8,
        "detail_font": 8, "close_y": 14,
    },
    "bar": {
        "h": 96, "radius": 13, "label_y": 19, "value_y": 45,
        "unit_y": 49, "graph_top": 59, "graph_bot": 72, "detail_y": 84,
        "sep_top": 20, "sep_bot": 78, "value_font": 18, "unit_font": 8,
        "detail_font": 8, "close_y": 11,
    },
}

PSUTIL_OK = True
try:
    import psutil
except Exception:                                # pragma: no cover
    PSUTIL_OK = False

# temperatura real: la publica LibreHardwareMonitor en su servidor local
LHM_URL = "http://127.0.0.1:8085/data.json"
HIST_SECONDS = 60.0                # ventana del grafico de historial
TEMP_WARM = "#e8b45a"
TEMP_HOT = "#e06c75"

# Umbrales de alerta (se pueden cambiar en config.json -> "thresholds"):
# los bloques cambian a color de alerta cuando el uso o la temperatura los supera.
DEFAULT_THRESHOLDS = {
    "cpu": 90,
    "ram": 90,
    "disk": 90,
    "gpu": 90,
    "temp_cpu": 80,
    "temp_gpu": 80,
    "temp_hdd": 75,
}


# ------------------------------------------------------------------ utilidades
def fmt_num(value, decimals=1):
    """Numero con coma decimal (formato espanol)."""
    txt = f"{value:.{decimals}f}"
    return txt.replace(".", ",")


def fmt_bytes_speed(bytes_per_s):
    b = max(0.0, float(bytes_per_s))
    if b >= 1024 ** 3:
        return f"{fmt_num(b / 1024 ** 3)} GB/s"
    if b >= 1024 ** 2:
        return f"{fmt_num(b / 1024 ** 2)} MB/s"
    if b >= 1024:
        return f"{fmt_num(b / 1024, 0)} KB/s"
    return f"{b:.0f} B/s"


def fmt_uptime(seconds):
    """Tiempo encendido en formato corto (espanol)."""
    if seconds is None:
        return "—"
    s = int(max(0.0, float(seconds)))
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d} d {h} h {m} min"
    if h:
        return f"{h} h {m} min"
    if m:
        return f"{m} min"
    return f"{s} s"


def blend(color_a, color_b, amount):
    """Mezcla color_a sobre color_b (0 = b, 1 = a)."""
    a = tuple(int(color_a[i:i + 2], 16) for i in (1, 3, 5))
    b = tuple(int(color_b[i:i + 2], 16) for i in (1, 3, 5))
    mixed = tuple(round(b[i] + (a[i] - b[i]) * amount) for i in range(3))
    return "#%02x%02x%02x" % mixed


def short_gpu_name(name):
    if not name:
        return "GPU"
    for ugly in ("NVIDIA ", "AMD ", "Radeon ", "Intel(R) ", "Intel(R) "):
        name = name.replace(ugly, "")
    name = name.replace("Graphics", "Graphics").replace("  ", " ").strip()
    for suffix in (" Series", " (R)", "(R)", "(TM)"):
        name = name.replace(suffix, "")
    return name.strip()


def active_interface():
    """Nombre de la interfaz usada para salir a Internet."""
    ip = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    if ip and PSUTIL_OK:
        for nic, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == socket.AF_INET and a.address == ip:
                    return nic
        # sin match exacto: primera interfaz activa con IP privada
        for nic, addrs in psutil.net_if_addrs().items():
            if nic.lower().startswith("loopback"):
                continue
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith("127."):
                    return nic
    return None


# ------------------------------------------------------------------- GPU (PDH)
class GpuPdh:
    """Utilizacion de GPU con los contadores de rendimiento de Windows."""

    PDH_FMT_DOUBLE = 0x00000200
    PDH_MORE_DATA = 0x800007D2

    class _VAL(ctypes.Structure):
        _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]

    def __init__(self):
        self.ready = False
        self.util = []
        self.query = ctypes.c_void_p()
        try:
            self.pdh = ctypes.WinDLL("pdh.dll")
            self._bind()
            self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
            for path in self._expand("\\GPU Engine(*)\\Utilization Percentage"):
                if "engtype_3D" not in path:
                    continue
                h = ctypes.c_void_p()
                if self.pdh.PdhAddEnglishCounterW(self.query, path, 0,
                                                  ctypes.byref(h)) == 0:
                    self.util.append(h)
            if not self.util:
                return
            self.pdh.PdhCollectQueryData(self.query)
            self.ready = True
        except Exception:
            self.ready = False

    def _bind(self):
        from ctypes import wintypes
        self.pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t,
                                           ctypes.POINTER(ctypes.c_void_p)]
        self.pdh.PdhOpenQueryW.restype = ctypes.c_long
        self.pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p,
                                                   wintypes.LPCWSTR,
                                                   ctypes.c_size_t,
                                                   ctypes.POINTER(ctypes.c_void_p)]
        self.pdh.PdhAddEnglishCounterW.restype = ctypes.c_long
        self.pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        self.pdh.PdhCollectQueryData.restype = ctypes.c_long
        self.pdh.PdhGetFormattedCounterValue.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
            ctypes.POINTER(self._VAL)]
        self.pdh.PdhGetFormattedCounterValue.restype = ctypes.c_long
        self.pdh.PdhExpandWildCardPathW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
            ctypes.POINTER(ctypes.c_ulong), ctypes.c_ulong]
        self.pdh.PdhExpandWildCardPathW.restype = ctypes.c_long

    def _expand(self, path):
        pdh = self.pdh
        size = ctypes.c_ulong(0)
        rc = pdh.PdhExpandWildCardPathW(None, path, None,
                                        ctypes.byref(size), 0) & 0xFFFFFFFF
        if rc != self.PDH_MORE_DATA:
            return []
        buf = ctypes.create_unicode_buffer(size.value)
        rc = pdh.PdhExpandWildCardPathW(None, path, buf,
                                        ctypes.byref(size), 0) & 0xFFFFFFFF
        if rc != 0:
            return []
        return [p for p in buf[:size.value].split("\0") if p]

    def read(self):
        if not self.ready:
            return None
        try:
            self.pdh.PdhCollectQueryData(self.query)
            total = 0.0
            for h in self.util:
                v = self._VAL()
                if self.pdh.PdhGetFormattedCounterValue(
                        h, self.PDH_FMT_DOUBLE, None, ctypes.byref(v)) == 0:
                    total += v.doubleValue
            return max(0.0, min(100.0, total))
        except Exception:
            return None


# ------------------------------------------------------------------- disco (PDH)
class DiskPdh:
    """Actividad, cola y tiempo de respuesta del disco con contadores PDH."""

    PDH_FMT_DOUBLE = 0x00000200

    class _VAL(ctypes.Structure):
        _fields_ = [("CStatus", ctypes.c_ulong), ("doubleValue", ctypes.c_double)]

    def __init__(self):
        self.ready = False
        self.handles = {}
        self.query = ctypes.c_void_p()
        try:
            self.pdh = ctypes.WinDLL("pdh.dll")
            self._bind()
            self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
            paths = {
                "idle": r"\PhysicalDisk(_Total)\% Idle Time",
                "queue": r"\PhysicalDisk(_Total)\Current Disk Queue Length",
                "read_sec": r"\PhysicalDisk(_Total)\Avg. Disk sec/Read",
                "write_sec": r"\PhysicalDisk(_Total)\Avg. Disk sec/Write",
                "reads": r"\PhysicalDisk(_Total)\Disk Reads/sec",
                "writes": r"\PhysicalDisk(_Total)\Disk Writes/sec",
                "read_bps": r"\PhysicalDisk(_Total)\Disk Read Bytes/sec",
                "write_bps": r"\PhysicalDisk(_Total)\Disk Write Bytes/sec",
            }
            for key, path in paths.items():
                h = ctypes.c_void_p()
                if self.pdh.PdhAddEnglishCounterW(self.query, path, 0,
                                                  ctypes.byref(h)) == 0:
                    self.handles[key] = h
            if not self.handles:
                return
            self.pdh.PdhCollectQueryData(self.query)
            self.ready = True
        except Exception:
            self.ready = False

    def _bind(self):
        from ctypes import wintypes
        self.pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t,
                                           ctypes.POINTER(ctypes.c_void_p)]
        self.pdh.PdhOpenQueryW.restype = ctypes.c_long
        self.pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p,
                                                   wintypes.LPCWSTR,
                                                   ctypes.c_size_t,
                                                   ctypes.POINTER(ctypes.c_void_p)]
        self.pdh.PdhAddEnglishCounterW.restype = ctypes.c_long
        self.pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        self.pdh.PdhCollectQueryData.restype = ctypes.c_long
        self.pdh.PdhGetFormattedCounterValue.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
            ctypes.POINTER(self._VAL)]
        self.pdh.PdhGetFormattedCounterValue.restype = ctypes.c_long

    def read(self):
        if not self.ready:
            return {}
        try:
            self.pdh.PdhCollectQueryData(self.query)
            out = {}
            for key, h in self.handles.items():
                v = self._VAL()
                if self.pdh.PdhGetFormattedCounterValue(
                        h, self.PDH_FMT_DOUBLE, None, ctypes.byref(v)) == 0:
                    out[key] = v.doubleValue
            return out
        except Exception:
            return {}


# ------------------------------------------------------------------- muestreo
class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.state = {}
        self.seq = 0
        self.stop_flag = False
        self.iface = active_interface()
        self.iface_age = 0
        self.prev_net = None
        self.prev_net_t = None
        self.gpu_pdh = GpuPdh()
        self.disk_pdh = DiskPdh()
        self.nvidia = shutil.which("nvidia-smi")
        self.gpu_name = self._gpu_name()
        self.gpu_mem = ""
        self.gpu_vram_used = None
        self.gpu_vram_total = None
        self.disk_path = os.environ.get("SystemDrive", "C:") + "\\"
        self.disk_target = "total"
        self.disk_volumes = []
        self.disk_vol_t = 0.0
        self.gpu_temp = None
        self.temp_cpu = None
        self.sensors = {}
        self.boot_time = 0.0
        self.net_info = {"ip": "", "gateway": "", "latency_ms": None}
        if PSUTIL_OK:
            psutil.cpu_percent(None)
            try:
                self.boot_time = psutil.boot_time()
            except Exception:
                self.boot_time = 0.0
        threading.Thread(target=self._temp_loop, daemon=True).start()
        threading.Thread(target=self._net_info_loop, daemon=True).start()

    # ------------------------------------------------------------ auxiliares
    @staticmethod
    def _gpu_name():
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_VideoController | "
                 "Sort-Object -Property AdapterRAM -Descending | "
                 "Select-Object -First 1 -ExpandProperty Name"],
                capture_output=True, text=True, timeout=6,
                creationflags=0x08000000)
            name = (out.stdout or "").strip().splitlines()
            if name:
                return short_gpu_name(name[0])
        except Exception:
            pass
        return "GPU"

    def _nvidia_read(self):
        try:
            out = subprocess.run(
                [self.nvidia, "--query-gpu=utilization.gpu,memory.used,"
                 "memory.total,temperature.gpu,name",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3,
                creationflags=0x08000000)
            line = (out.stdout or "").strip().splitlines()[0]
            util, used, total, temp, name = [
                x.strip() for x in line.split(",", 4)]
            self.gpu_name = short_gpu_name(name)
            self.gpu_mem = f"{int(float(used))}/{int(float(total))} MB"
            self.gpu_vram_used = float(used)
            self.gpu_vram_total = float(total)
            try:
                self.gpu_temp = float(temp)
            except Exception:
                self.gpu_temp = None
            return float(util)
        except Exception:
            return None

    def _temp_loop(self):
        """Lee los sensores de LibreHardwareMonitor sin frenar las metricas."""
        while not self.stop_flag:
            data = self._read_lhm()
            self.sensors = data
            cpu = data.get("cpu_temp")
            if cpu is None:
                self.temp_cpu = None
            else:
                self.temp_cpu = (cpu if self.temp_cpu is None
                                 else self.temp_cpu * 0.6 + cpu * 0.4)
            self.gpu_temp = data.get("gpu_temp")
            for _ in range(6):
                if self.stop_flag:
                    break
                time.sleep(0.5)

    @staticmethod
    def _default_gateway():
        """Puerta de enlace IPv4 predeterminada (route print es neutro al idioma)."""
        try:
            out = subprocess.run(
                ["route", "print", "-4", "0.0.0.0"],
                capture_output=True, text=True, timeout=4,
                creationflags=0x08000000)
            for line in (out.stdout or "").splitlines():
                parts = line.split()
                if (len(parts) >= 3 and parts[0] == "0.0.0.0"
                        and parts[1] == "0.0.0.0"):
                    return parts[2]
        except Exception:
            pass
        return ""

    @staticmethod
    def _local_ip():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.settimeout(0.2)
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
            finally:
                s.close()
            if ip and not ip.startswith("127."):
                return ip
        except Exception:
            pass
        if PSUTIL_OK:
            try:
                for addrs in psutil.net_if_addrs().values():
                    for a in addrs:
                        if (a.family == socket.AF_INET
                                and a.address
                                and not a.address.startswith("127.")):
                            return a.address
            except Exception:
                pass
        return ""

    @staticmethod
    def _ping_latency(host):
        if not host:
            return None
        try:
            out = subprocess.run(
                ["ping", "-n", "1", "-w", "700", host],
                capture_output=True, text=True, timeout=2,
                creationflags=0x08000000)
            text = out.stdout or ""
            if "TTL=" not in text.upper():
                return None
            m = re.search(
                r"(?:tiempo|time)\s*[=<]\s*([0-9]+(?:[.,][0-9]+)?)\s*(?:ms|m)\b",
                text, re.I)
            if not m:
                return 0.0
            val = float(m.group(1).replace(",", "."))
            return 0.5 if "<" in m.group(0) else val
        except Exception:
            return None

    def _net_info_loop(self):
        """IP local, puerta de enlace y latencia sin bloquear el muestreo."""
        while not self.stop_flag:
            gateway = self._default_gateway()
            ip = self._local_ip()
            latency = self._ping_latency(gateway or "8.8.8.8")
            self.net_info = {
                "ip": ip,
                "gateway": gateway,
                "latency_ms": latency,
            }
            for _ in range(16):
                if self.stop_flag:
                    return
                time.sleep(0.5)

    @staticmethod
    def _num_unit(node):
        try:
            parts = str(node.get("Value", "")).replace("\u00a0", " ").split()
            value = float(parts[0].replace(",", "."))
            unit = parts[1] if len(parts) > 1 else ""
            return value, unit
        except Exception:
            return None, ""

    @staticmethod
    def _to_bytes(value, unit):
        u = unit.lower()
        if u.startswith("gb"):
            return value * 1024 ** 3
        if u.startswith("mb"):
            return value * 1024 ** 2
        if u.startswith("kb"):
            return value * 1024
        return value

    def _read_lhm(self):
        """Sensores extra (temperaturas, potencia, disco, red) de LHM."""
        try:
            req = urllib.request.Request(LHM_URL)
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.load(resp)
        except Exception:
            return {}

        out = {}
        threads = {}

        def walk(node, hw_name):
            for child in node.get("Children") or []:
                if child.get("HardwareId"):
                    walk(child, str(child.get("Text", "")))
                    continue
                sid = str(child.get("SensorId") or "")
                if not sid:
                    walk(child, hw_name)
                    continue
                text = str(child.get("Text", ""))
                value, unit = self._num_unit(child)
                if value is None:
                    continue
                low = sid.lower()
                if "/temperature/" in low:
                    if "/gpu" in low:
                        if "gpu_temp" not in out and text in (
                                "GPU Core", "GPU Hot Spot"):
                            out["gpu_temp"] = value
                    elif "/hdd" in low:
                        out["hdd_temp"] = value
                    elif text == "CPU Package":
                        out["cpu_temp"] = value
                    elif text == "Core Max" and "cpu_temp" not in out:
                        out["cpu_temp"] = value
                elif ("/intelcpu/" in low or "/amdcpu/" in low):
                    if "/power/" in low:
                        if text == "CPU Package" or "cpu_power" not in out:
                            out["cpu_power"] = value
                    elif "/clock/" in low:
                        if "cpu_clock" not in out and text.startswith(
                                "CPU Core #1"):
                            out["cpu_clock"] = value
                    elif "/load/" in low and "Thread" in text:
                        m = re.search(r"Core #(\d)", text)
                        if m:
                            threads.setdefault(int(m.group(1)), []).append(
                                value)
                elif "/hdd/" in low:
                    if "/throughput/" in low:
                        bps = self._to_bytes(value, unit)
                        if text == "Read Rate":
                            out["hdd_read"] = bps
                        elif text == "Write Rate":
                            out["hdd_write"] = bps
                    elif text == "Total Activity":
                        out["hdd_activity"] = value
                    elif text == "Free Space":
                        out["hdd_free_gb"] = self._to_bytes(
                            value, unit) / 1024 ** 3
                elif "/gpu" in low:
                    if "/power/" in low:
                        out["gpu_power"] = value
                    elif "/fan/" in low:
                        if "gpu_fan" not in out:
                            out["gpu_fan"] = value
                            out["gpu_fan_unit"] = unit
                    elif "/load/" in low and text == "D3D 3D":
                        out["gpu_load"] = value
                    elif "Shared Memory Used" in text:
                        out["gpu_mem_used"] = self._to_bytes(
                            value, unit) / 1024 ** 2
                    elif "Shared Memory Total" in text:
                        out["gpu_mem_total"] = self._to_bytes(
                            value, unit) / 1024 ** 2
                    elif "Memory" in text and "Shared" not in text:
                        mb = self._to_bytes(value, unit) / 1024 ** 2
                        if "Used" in text and "vram_used" not in out:
                            out["vram_used"] = mb
                        elif "Total" in text and "vram_total" not in out:
                            out["vram_total"] = mb
                elif low.startswith("/ram/"):
                    if text == "Memory Used":
                        out["ram_used"] = value
                    elif text == "Memory Available":
                        out["ram_avail"] = value
                elif low.startswith("/vram/"):
                    # En LHM /vram/ es la memoria virtual del sistema (commit).
                    if text == "Memory Used":
                        out["vmem_used"] = self._to_bytes(
                            value, unit) / 1024 ** 3
                elif low.startswith("/nic/"):
                    if (self.iface and hw_name
                            and hw_name.lower() == str(self.iface).lower()):
                        if "/throughput/" in low:
                            bps = self._to_bytes(value, unit)
                            if "Upload" in text:
                                out["net_up"] = bps
                            elif "Download" in text:
                                out["net_down"] = bps
                        elif "/data/" in low:
                            gb = self._to_bytes(value, unit) / 1024 ** 3
                            if "Uploaded" in text:
                                out["net_up_total"] = gb
                            elif "Downloaded" in text:
                                out["net_down_total"] = gb
                walk(child, hw_name)

        walk(data, "")
        if threads:
            out["cores"] = [round(sum(v) / len(v), 1)
                            for _, v in sorted(threads.items())]
        return out

    def _net_rates(self):
        if not PSUTIL_OK:
            return 0.0, 0.0, 0, 0
        now = time.monotonic()
        if self.iface_age <= 0:
            self.iface = active_interface() or self.iface
            self.iface_age = 10
            self.prev_net = None
        self.iface_age -= 1
        try:
            per = psutil.net_io_counters(pernic=True)
            nic = per.get(self.iface) if self.iface else None
            if nic is None and per:
                nic = max(per.values(), key=lambda c: c.bytes_recv + c.bytes_sent)
            if nic is None:
                return 0.0, 0.0, 0, 0
            if self.prev_net is None or self.prev_net_t is None:
                self.prev_net = nic
                self.prev_net_t = now
                return 0.0, 0.0, nic.bytes_sent, nic.bytes_recv
            dt = max(0.25, now - self.prev_net_t)
            down = (nic.bytes_recv - self.prev_net.bytes_recv) / dt
            up = (nic.bytes_sent - self.prev_net.bytes_sent) / dt
            self.prev_net = nic
            self.prev_net_t = now
            return (max(0.0, down), max(0.0, up),
                    nic.bytes_sent, nic.bytes_recv)
        except Exception:
            return 0.0, 0.0, 0, 0

    def _link_speed(self):
        if not (PSUTIL_OK and self.iface):
            return ""
        try:
            st = psutil.net_if_stats().get(self.iface)
            if st and st.speed:
                if st.speed >= 1000:
                    return f"{st.speed / 1000:.0f} Gbps"
                return f"{st.speed} Mbps"
        except Exception:
            pass
        return ""

    # ------------------------------------------------------------ discos
    @staticmethod
    def _volume_label(mountpoint):
        try:
            name = ctypes.create_unicode_buffer(261)
            fs = ctypes.create_unicode_buffer(261)
            ok = ctypes.windll.kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(mountpoint), name, 261,
                None, None, None, fs, 261)
            return name.value.strip() if ok else ""
        except Exception:
            return ""

    def _refresh_volumes(self):
        vols = []
        if not PSUTIL_OK:
            return vols
        try:
            parts = psutil.disk_partitions(all=False)
        except Exception:
            return vols
        for part in parts:
            try:
                opts = (part.opts or "").lower()
                if "fixed" not in opts:
                    continue
                if (part.fstype or "").lower() in ("cdrom", ""):
                    continue
                usage = psutil.disk_usage(part.mountpoint)
            except Exception:
                continue
            letter = part.mountpoint[:2]
            vols.append({
                "key": part.mountpoint,
                "letter": letter,
                "label": self._volume_label(part.mountpoint),
                "used": usage.used,
                "total": usage.total,
                "free": usage.free,
                "pct": usage.percent,
            })
        return vols

    def set_disk_target(self, key):
        self.disk_target = key or "total"

    @staticmethod
    def _gb(value):
        return fmt_num(value / 1024 ** 3, 0)

    def _disk_data(self):
        if not self.disk_volumes:
            self.disk_volumes = self._refresh_volumes()
            self.disk_vol_t = time.monotonic()
        if not self.disk_volumes:
            # ultimo recurso: unidad del sistema
            try:
                usage = psutil.disk_usage(self.disk_path)
                return {
                    "pct": usage.percent,
                    "detail": f"{self.disk_path[0]}: "
                              f"{usage.used / 1024 ** 3:.0f} / "
                              f"{usage.total / 1024 ** 3:.0f} GB",
                    "target": "total",
                    "options": [],
                }
            except Exception:
                return {"pct": 0, "detail": "", "target": "total",
                        "options": []}

        used = sum(v["used"] for v in self.disk_volumes)
        total = sum(v["total"] for v in self.disk_volumes)
        free = sum(v["free"] for v in self.disk_volumes)
        letters = " + ".join(v["letter"] for v in self.disk_volumes)

        options = [{
            "key": "total",
            "title": "Uso total",
            "sub": f"{letters} · {self._gb(used)} / {self._gb(total)} GB",
            "pct": round(used / total * 100, 1) if total else 0,
        }]
        for v in self.disk_volumes:
            title = f"{v['letter']} {v['label']}".strip()
            options.append({
                "key": v["key"],
                "title": title,
                "sub": f"{self._gb(v['used'])} / {self._gb(v['total'])} GB"
                       f" · {self._gb(v['free'])} GB libres",
                "pct": v["pct"],
            })

        target = self.disk_target
        chosen = None
        if target != "total":
            chosen = next((v for v in self.disk_volumes
                           if v["key"].lower() == str(target).lower()), None)
            if chosen is None:
                target = "total"
        if chosen is None:
            chosen = {
                "key": "total",
                "letter": letters,
                "used": used,
                "total": total,
                "free": free,
                "pct": (used / total * 100) if total else 0.0,
            }
            detail = (f"{letters} · {self._gb(used)} / "
                      f"{self._gb(total)} GB")
        else:
            detail = (f"{chosen['letter']} {self._gb(chosen['used'])} / "
                      f"{self._gb(chosen['total'])} GB")

        return {
            "pct": chosen["pct"],
            "detail": detail,
            "target": target,
            "options": options,
        }

    # ------------------------------------------------------------------ loop
    def run(self):
        counters_ready = PSUTIL_OK
        while not self.stop_flag:
            started = time.monotonic()
            snap = {}
            try:
                if counters_ready:
                    cpu = psutil.cpu_percent(None)
                    try:
                        percpu = psutil.cpu_percent(percpu=True)
                    except Exception:
                        percpu = []
                    freq_current = None
                    try:
                        freq = psutil.cpu_freq()
                        freq_current = freq.current if freq else None
                        freq_txt = (f"{fmt_num(freq.current / 1000, 2)} GHz"
                                    if freq else "")
                    except Exception:
                        freq_txt = ""
                    try:
                        threads = psutil.cpu_count(logical=True) or 0
                    except Exception:
                        threads = 0
                    parts = [p for p in (freq_txt,
                                         f"{threads} hilos" if threads else "") if p]
                    snap["cpu"] = {"pct": cpu, "detail": " · ".join(parts),
                                   "freq": freq_current}
                    snap["cores"] = percpu

                    vm = psutil.virtual_memory()
                    swap = {}
                    try:
                        sw = psutil.swap_memory()
                        swap = {"swap_used": sw.used, "swap_total": sw.total,
                                "swap_pct": sw.percent}
                    except Exception:
                        pass
                    snap["ram"] = {
                        "pct": vm.percent,
                        "detail": f"{fmt_num(vm.used / 1024 ** 3)} / "
                                  f"{fmt_num(vm.total / 1024 ** 3)} GB",
                        "used": vm.used,
                        "avail": vm.available,
                        "total": vm.total,
                    }
                    snap["ram"].update(swap)
                    snap["sys"] = {
                        "uptime": (max(0.0, time.time() - self.boot_time)
                                   if self.boot_time else None),
                        "processes": len(psutil.pids()),
                    }

                    if (time.monotonic() - self.disk_vol_t) > 2.0:
                        self.disk_volumes = self._refresh_volumes()
                        self.disk_vol_t = time.monotonic()
                    snap["disk"] = self._disk_data()
                    raw = self.disk_pdh.read()
                    idle = raw.get("idle")
                    activity = (max(0.0, min(100.0, 100.0 - idle))
                                if idle is not None else None)
                    r_sec = raw.get("read_sec")
                    w_sec = raw.get("write_sec")
                    r_ios = raw.get("reads") or 0.0
                    w_ios = raw.get("writes") or 0.0
                    weighted = 0.0
                    weight = 0.0
                    if r_sec is not None and r_ios > 0:
                        weighted += max(0.0, r_sec) * r_ios
                        weight += r_ios
                    if w_sec is not None and w_ios > 0:
                        weighted += max(0.0, w_sec) * w_ios
                        weight += w_ios
                    response_ms = (weighted / weight * 1000.0
                                   if weight > 0 else None)
                    snap["disk_io"] = {
                        "activity": activity,
                        "queue": raw.get("queue"),
                        "response_ms": response_ms,
                        "read_bps": raw.get("read_bps"),
                        "write_bps": raw.get("write_bps"),
                    }

                    down, up, up_total, down_total = self._net_rates()
                    link = self._link_speed()
                    if not self.iface:
                        detail = "Sin conexión"
                    else:
                        detail = f"↑ {fmt_bytes_speed(up)} · {link or self.iface}"
                        if len(detail) > 30:
                            detail = detail[:29] + "…"
                    rate = down + up
                    net_pct = min(100.0, math.sqrt(rate / 1e6) * 25.0)
                    net_info = self.net_info or {}
                    snap["net"] = {"pct": net_pct,
                                   "value": fmt_bytes_speed(down),
                                   "detail": detail,
                                   "up": up, "down": down,
                                   "up_total": up_total,
                                   "down_total": down_total,
                                   "ip": net_info.get("ip", ""),
                                   "gateway": net_info.get("gateway", ""),
                                   "latency_ms": net_info.get("latency_ms")}

                    util = None
                    if self.nvidia:
                        util = self._nvidia_read()
                        if util is None:
                            util = self.gpu_pdh.read()
                        if util is not None:
                            detail = self.gpu_name
                            if self.gpu_mem:
                                detail += f" · {self.gpu_mem}"
                        else:
                            detail = self.gpu_name
                    else:
                        util = self.gpu_pdh.read()
                        detail = self.gpu_name
                    snap["gpu"] = {"pct": util if util is not None else 0.0,
                                   "pct_known": util is not None,
                                   "detail": detail}

                    snap["temp"] = {"cpu": self.temp_cpu,
                                    "gpu": self.gpu_temp}
                else:
                    snap = {"cpu": {"pct": 0, "detail": ""},
                            "ram": {"pct": 0, "detail": ""},
                            "disk": {"pct": 0, "detail": ""},
                            "net": {"pct": 0, "value": "0 B/s", "detail": ""},
                            "gpu": {"pct": 0, "pct_known": False,
                                    "detail": "psutil no disponible"}}
            except Exception:
                pass
            if not snap:
                # conservar la ultima lectura valida
                snap = self.snapshot()
            if snap:
                with self.lock:
                    self.seq += 1
                    snap["seq"] = self.seq
                    self.state = snap
            elapsed = time.monotonic() - started
            time.sleep(max(0.15, 1.0 - elapsed))

    def snapshot(self):
        with self.lock:
            return dict(self.state)


# --------------------------------------------------------------------- widget
class MonitorWidget:
    def __init__(self):
        self.cfg = self._load_config()
        self.view = self.cfg.get("view", "normal")
        if self.view not in VIEWS:
            self.view = "normal"
        self.h = VIEWS[self.view]["h"]
        self.sampler = Sampler()
        self.sampler.set_disk_target(self.cfg.get("disk", "total"))
        self.sampler.start()

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Monitor de sistema")
        self.root.overrideredirect(True)
        self.root.configure(bg=TRANSPARENT)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT)
            self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
            self.root.attributes("-alpha", float(self.cfg.get("opacity", 1.0)))
        except Exception:
            pass

        x, y = self._initial_position()
        self.root.geometry(f"{W}x{self.h}+{x}+{y}")
        self.root.resizable(False, False)

        self.canvas = tk.Canvas(self.root, width=W, height=self.h,
                                bg=TRANSPARENT,
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.import_fonts()
        self.hover = False
        self.close_visible = False
        self.drag = None
        self.hist = {k: deque() for k in
                     ("cpu", "ram", "disk", "net", "gpu")}
        self.last_seq = -1
        self._graph_tick = 0
        self.tip_win = None
        self.tip_after = None
        self.tip_key = None
        self.tip_value_ids = []
        self._tip_pending = None
        self.pins = {}
        self._pin_drag_state = None
        self._press_at = (0, 0)
        self._press_block = None
        self._maybe_drag = False
        self._build()
        self._bind_events()
        self._make_toolwindow()

        self.root.after(60, self._tick)
        self.root.attributes("-topmost", bool(self.cfg.get("topmost", True)))
        self.root.deiconify()

    # ------------------------------------------------------------- config
    def _load_config(self):
        defaults = {"x": None, "y": 24, "topmost": True, "opacity": 1.0,
                    "disk": "total", "view": "normal",
                    "thresholds": dict(DEFAULT_THRESHOLDS)}
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                th = dict(DEFAULT_THRESHOLDS)
                raw_th = loaded.get("thresholds")
                if isinstance(raw_th, dict):
                    for key, value in raw_th.items():
                        if (key in th and isinstance(value, (int, float))
                                and not isinstance(value, bool)):
                            th[key] = float(value)
                defaults.update(loaded)
                defaults["thresholds"] = th
        except Exception:
            pass
        return defaults

    def _save_config(self):
        try:
            data = {
                "x": self.root.winfo_x(),
                "y": self.root.winfo_y(),
                "topmost": bool(self.cfg.get("topmost", True)),
                "opacity": float(self.cfg.get("opacity", 1.0)),
                "disk": str(self.cfg.get("disk", "total")),
                "view": str(self.cfg.get("view", "normal")),
                "thresholds": self.cfg.get("thresholds",
                                           dict(DEFAULT_THRESHOLDS)),
            }
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _initial_position(self):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = self.cfg.get("x")
        y = self.cfg.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            x = max(0, (sw - W) // 2)
            y = 24
        # mantener dentro de la pantalla
        x = min(max(x, -W + 80), sw - 80)
        y = min(max(y, 0), sh - 60)
        return x, y

    # ------------------------------------------------------------ dibujado
    def import_fonts(self):
        from tkinter import font as tkfont
        spec = VIEWS[self.view]
        self.f_label = tkfont.Font(family=FONT_LABEL[0], size=FONT_LABEL[1])
        self.f_value = tkfont.Font(family=FONT_VALUE[0], size=spec["value_font"])
        self.f_unit = tkfont.Font(family=FONT_UNIT[0], size=spec["unit_font"])
        self.f_detail = tkfont.Font(family=FONT_DETAIL[0],
                                    size=spec["detail_font"])
        self.f_menu = tkfont.Font(family="Segoe UI", size=9)
        self.f_section = tkfont.Font(family="Segoe UI Semibold", size=7)
        self.f_small = tkfont.Font(family="Segoe UI", size=8)
        self.f_disk_pct = tkfont.Font(family="Segoe UI Semibold", size=11)
        self.f_tip = tkfont.Font(family="Segoe UI", size=8)
        self.f_tipv = tkfont.Font(family="Segoe UI Semibold", size=8)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.canvas.create_polygon(pts, smooth=True, splinesteps=32, **kw)

    def _draw_card(self):
        """Tarjeta con degradado vertical suave y borde redondeado."""
        c = self.canvas
        h = self.h
        top, bottom = "#151e29", "#0a0f15"
        r = VIEWS[self.view]["radius"]
        for y in range(1, h):
            light = 1.0 - (y - 1) / float(h - 2)
            color = blend(top, bottom, light)
            if y < r:
                dx = r - math.sqrt(max(0.0, r * r - (r - y) ** 2))
            elif y > h - 1 - r:
                dy = y - (h - 1 - r)
                dx = r - math.sqrt(max(0.0, r * r - dy * dy))
            else:
                dx = 0
            c.create_line(1 + dx, y, W - 1 - dx, y, fill=color, width=1)
        self.card = self._round_rect(1, 1, W - 1, h - 1, r,
                                     fill="", outline=CARD_EDGE, width=1)

    def _build(self):
        c = self.canvas
        spec = VIEWS[self.view]
        r = spec["radius"]
        self._alerts = {}
        self._draw_card()
        self.top_line = c.create_line(PAD_X + r, 2, W - PAD_X - r, 2,
                                      fill=CARD_TOP_HIGHLIGHT, width=1)

        cw = (W - 2 * PAD_X) / 5.0
        self.cols = {}
        self.separators = []
        for i in range(1, 5):
            x = PAD_X + i * cw
            self.separators.append(
                c.create_line(x, spec["sep_top"], x, spec["sep_bot"],
                              fill=DIVIDER, width=1))

        specs = [("cpu", "CPU"), ("ram", "MEMORIA"), ("disk", "DISCO"),
                 ("net", "ETHERNET"), ("gpu", "GPU")]
        for i, (key, label) in enumerate(specs):
            x0 = PAD_X + i * cw + 14
            cy_label = spec["label_y"]
            accent = ACCENTS[key]
            c.create_oval(x0, cy_label - 3, x0 + 6, cy_label + 3,
                          fill=accent, outline="")
            c.create_text(x0 + 12, cy_label, text=label, anchor="w",
                          fill=TEXT_LABEL, font=self.f_label)
            bw = cw - 28
            temp_id = c.create_text(x0 + bw, cy_label, text="", anchor="e",
                                    fill=accent, font=self.f_small)
            value_id = c.create_text(x0, spec["value_y"], text="0", anchor="w",
                                     fill=TEXT, font=self.f_value)
            unit_id = c.create_text(x0, spec["unit_y"], text="", anchor="w",
                                    fill=accent, font=self.f_unit)

            # grafico de historial (area + linea + punto actual)
            c.create_line(x0, spec["graph_bot"] + 1, x0 + bw,
                          spec["graph_bot"] + 1, fill=TRACK, width=1)
            area_id = c.create_polygon(
                0, 0, 0, 0, 0, 0, fill=blend(accent, "#0d1219", 0.24),
                outline="", smooth=True, splinesteps=10)
            line_id = c.create_line(
                0, 0, 0, 0, fill=accent, width=1.5, smooth=True,
                splinesteps=10, capstyle="round", joinstyle="round")
            dot_id = c.create_oval(0, 0, 0, 0, fill=accent, outline="")

            detail_id = c.create_text(x0, spec["detail_y"], text="—",
                                      anchor="w", fill=TEXT_DETAIL,
                                      font=self.f_detail)
            self.cols[key] = {
                "x0": x0, "bw": bw, "accent": accent,
                "value": value_id, "unit": unit_id, "detail": detail_id,
                "temp": temp_id, "area": area_id, "line": line_id,
                "dot": dot_id,
            }

        # puntos de agarre
        self.grip = []
        for dx in (-8, 0, 8):
            self.grip.append(c.create_oval(W / 2 + dx - 1.5, 6.5,
                                           W / 2 + dx + 1.5, 9.5,
                                           fill=GRIP, outline=""))
        # flecha del selector de disco (junto al detalle)
        self.disk_caret = c.create_polygon(0, 0, 0, 0, 0, 0,
                                           fill=ACCENTS["disk"], outline="")
        # botones de la esquina (ocultos hasta hover)
        cy = spec["close_y"]
        self.view_btn = c.create_text(W - 48, cy - 3,
                                      text="▴" if self.view == "normal"
                                      else "▾",
                                      anchor="center", fill="#8b99a9",
                                      font=("Segoe UI", 8), state="hidden")
        self.close_id = c.create_text(W - 20, cy, text="✕", anchor="center",
                                      fill="#8b99a9", font=("Segoe UI", 9),
                                      state="hidden")

        self._apply_static_frame()

    def _apply_static_frame(self):
        c = self.canvas
        c.itemconfigure(self.card, outline=CARD_EDGE)
        c.itemconfigure(self.top_line, state="normal")

    # ------------------------------------------------------------- eventos
    def _bind_events(self):
        c = self.canvas
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Button-3>", self._on_menu)
        c.bind("<Enter>", self._on_enter)
        c.bind("<Leave>", lambda e: self._set_hover(False))
        c.bind("<Motion>", self._on_motion)
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self.menu_win = None

    def _on_enter(self, event):
        self._set_hover(True)
        self._on_motion(event)

    def _set_hover(self, on):
        self.hover = on
        self.canvas.itemconfigure(self.card,
                                  outline=CARD_EDGE_HOVER if on else CARD_EDGE)
        if on and not self.close_visible:
            self.canvas.itemconfigure(self.close_id, state="normal")
            self.canvas.itemconfigure(self.view_btn, state="normal")
            self.close_visible = True
        elif not on and self.close_visible:
            self.canvas.itemconfigure(self.close_id, state="hidden")
            self.canvas.itemconfigure(self.view_btn, state="hidden")
            self.close_visible = False
        if not on:
            self.canvas.configure(cursor="arrow")
            self._cancel_tip()
            self._hide_tip()
            self._tip_pending = None
            self._view_hover = False
            self.canvas.itemconfigure(self.view_btn, fill="#8b99a9")
            if getattr(self, "_disk_hover", False):
                self._disk_hover = False
                self.canvas.itemconfigure(self.cols["disk"]["detail"],
                                          fill=TEXT_DETAIL)

    def _on_motion(self, event):
        near_close = event.x > W - 36 and event.y < 28
        near_view = W - 64 <= event.x <= W - 36 and event.y < 28
        over_disk = (not near_close and not near_view) and \
            self._disk_hotspot(event.x, event.y)
        self.canvas.configure(
            cursor="hand2" if (near_close or near_view or over_disk)
            else "arrow")
        if near_close != getattr(self, "_near_close", False):
            self._near_close = near_close
            self.canvas.itemconfigure(self.close_id,
                                      fill="#ffffff" if near_close else "#8b99a9")
        if near_view != getattr(self, "_view_hover", False):
            self._view_hover = near_view
            self.canvas.itemconfigure(self.view_btn,
                                      fill="#ffffff" if near_view else "#8b99a9")
        if over_disk != getattr(self, "_disk_hover", False):
            self._disk_hover = over_disk
            self.canvas.itemconfigure(
                self.cols["disk"]["detail"],
                fill=ACCENTS["disk"] if over_disk else TEXT_DETAIL)
        if self.drag:
            return
        key = None if (near_close or near_view) else \
            self._block_at(event.x, event.y)
        if key in self.pins:
            key = None
        if key != getattr(self, "_tip_pending", None):
            self._tip_pending = key
            self._cancel_tip()
            self._hide_tip()
            if key:
                self.tip_after = self.root.after(
                    320, lambda k=key: self._show_tip(k))

    def _block_at(self, x, y):
        if y < 16 or y > self.h - 6:
            return None
        for key in ("cpu", "ram", "disk", "net", "gpu"):
            col = self.cols[key]
            if col["x0"] - 10 <= x <= col["x0"] + col["bw"] + 6:
                return key
        return None

    def _disk_hotspot(self, x, y):
        col = self.cols["disk"]
        detail_y = VIEWS[self.view]["detail_y"]
        return (col["x0"] - 2 <= x <= col["x0"] + col["bw"] + 2
                and detail_y - 9 <= y <= detail_y + 9)

    def _on_press(self, event):
        self._cancel_tip()
        self._hide_tip()
        self._tip_pending = None
        if event.x > W - 36 and event.y < 28:
            self._quit()
            return
        if W - 64 <= event.x <= W - 36 and event.y < 28:
            self._toggle_view()
            return
        if self._disk_hotspot(event.x, event.y):
            self._show_disk_menu(event.x_root, event.y_root)
            return
        self._set_hover(True)
        self._press_at = (event.x_root, event.y_root)
        self._press_block = self._block_at(event.x, event.y)
        self.drag = None
        self._maybe_drag = True

    def _on_drag(self, event):
        if not self._maybe_drag:
            return
        if self.drag is None:
            dx = abs(event.x_root - self._press_at[0])
            dy = abs(event.y_root - self._press_at[1])
            if dx < 5 and dy < 5:
                return
            self.drag = (self._press_at[0] - self.root.winfo_x(),
                         self._press_at[1] - self.root.winfo_y())
            self._close_pin()
        x = event.x_root - self.drag[0]
        y = event.y_root - self.drag[1]
        self.root.geometry(f"+{x}+{y}")

    def _on_release(self, _event):
        moved = self.drag is not None
        self._maybe_drag = False
        if moved:
            self.drag = None
            self._save_config()
            return
        key = self._press_block
        self._press_block = None
        if key:
            self._open_pin(key)

    def _on_menu(self, event):
        self._set_hover(True)
        self._cancel_tip()
        self._hide_tip()
        self._show_menu(event.x_root, event.y_root)

    # ------------------------------------------------------- globo de sensores
    @staticmethod
    def _tip_num(value, unit="", dec=0):
        if value is None:
            return "—"
        return f"{fmt_num(float(value), dec)} {unit}".strip()

    @staticmethod
    def _tip_gb(value):
        if value is None:
            return "—"
        return f"{fmt_num(value / 1024 ** 3, 1)} GB"

    @staticmethod
    def _fmt_latency(value):
        if value is None:
            return "—"
        if value <= 0:
            return "0 ms"
        if value <= 0.5:
            return "<1 ms"
        return f"{fmt_num(value, 0)} ms"

    def _tip_content(self, key):
        snap = self.sampler.snapshot()
        lhm = self.sampler.sensors or {}
        if key == "cpu":
            cpu = snap.get("cpu", {})
            rows = [("Temperatura", self._tip_num(self.sampler.temp_cpu, "°C")),
                    ("Consumo", self._tip_num(lhm.get("cpu_power"), "W", 1)),
                    ("Frecuencia", self._tip_num(
                        (cpu.get("freq") or 0) / 1000 if cpu.get("freq")
                        else None, "GHz", 2))]
            cores = lhm.get("cores") or snap.get("cores") or []
            if len(cores) > 2 and len(cores) % 2 == 0:
                cores = [round((cores[i] + cores[i + 1]) / 2, 1)
                         for i in range(0, len(cores), 2)]
            for i, value in enumerate(cores):
                rows.append((f"Núcleo {i + 1}", self._tip_num(value, "%", 0)))
            sysinfo = snap.get("sys", {})
            rows.append(("Encendido",
                         fmt_uptime(sysinfo.get("uptime"))))
            rows.append(("Procesos",
                         self._tip_num(sysinfo.get("processes"), "", 0)))
            return "CPU", ACCENTS["cpu"], rows

        if key == "ram":
            ram = snap.get("ram", {})
            rows = [("Usada", self._tip_gb(ram.get("used"))),
                    ("Disponible", self._tip_gb(ram.get("avail"))),
                    ("Total", self._tip_gb(ram.get("total"))),
                    ("Memoria virtual", self._tip_num(
                        lhm.get("vmem_used"), "GB", 1))]
            swap_used = ram.get("swap_used")
            swap_total = ram.get("swap_total")
            swap_pct = ram.get("swap_pct")
            if swap_used is not None and swap_total:
                swap_txt = (f"{fmt_num(swap_pct, 0)} % · "
                            f"{fmt_num(swap_used / 1024 ** 3, 1)} / "
                            f"{fmt_num(swap_total / 1024 ** 3, 1)} GB")
            else:
                swap_txt = "—"
            rows.append(("Paginación", swap_txt))
            return "MEMORIA", ACCENTS["ram"], rows

        if key == "disk":
            dio = snap.get("disk_io", {})
            read = lhm.get("hdd_read")
            if read is None:
                read = dio.get("read_bps")
            write = lhm.get("hdd_write")
            if write is None:
                write = dio.get("write_bps")
            activity = dio.get("activity")
            if activity is None:
                activity = lhm.get("hdd_activity")
            response = dio.get("response_ms")
            rows = [("Temperatura HDD",
                     self._tip_num(lhm.get("hdd_temp"), "°C")),
                    ("Actividad", self._tip_num(activity, "%", 1)),
                    ("Lectura", fmt_bytes_speed(read)
                     if read is not None else "—"),
                    ("Escritura", fmt_bytes_speed(write)
                     if write is not None else "—"),
                    ("Cola de disco",
                     self._tip_num(dio.get("queue"), "", 1)),
                    ("Respuesta",
                     f"{fmt_num(response, 1)} ms"
                     if response is not None else "—"),
                    ("Libre en HDD", self._tip_num(
                        lhm.get("hdd_free_gb"), "GB", 0))]
            return "DISCO", ACCENTS["disk"], rows

        if key == "net":
            net = snap.get("net", {})
            rows = [("Subida", fmt_bytes_speed(net.get("up") or 0)),
                    ("Bajada", fmt_bytes_speed(net.get("down") or 0)),
                    ("Total subido", self._tip_gb(net.get("up_total"))),
                    ("Total bajado", self._tip_gb(net.get("down_total"))),
                    ("IP local", net.get("ip") or "—"),
                    ("Puerta de enlace", net.get("gateway") or "—"),
                    ("Latencia", self._fmt_latency(net.get("latency_ms")))]
            return "ETHERNET", ACCENTS["net"], rows

        rows = [("Consumo", self._tip_num(lhm.get("gpu_power"), "W", 1)),
                ("Carga D3D", self._tip_num(lhm.get("gpu_load"), "%", 1))]
        temp = self.sampler.gpu_temp
        if temp is not None:
            rows.insert(0, ("Temperatura", self._tip_num(temp, "°C")))
        vram_used = self.sampler.gpu_vram_used
        vram_total = self.sampler.gpu_vram_total
        if vram_used is None:
            vram_used = lhm.get("vram_used")
            vram_total = lhm.get("vram_total")
        used = lhm.get("gpu_mem_used")
        total = lhm.get("gpu_mem_total")
        has_dedicated = vram_used is not None
        has_shared = used is not None and total is not None
        if has_dedicated:
            if vram_total:
                vram_txt = (f"{fmt_num(vram_used, 0)} / "
                            f"{fmt_num(vram_total, 0)} MB")
            else:
                vram_txt = f"{fmt_num(vram_used, 0)} MB"
        elif has_shared:
            # GPU integrada: no hay VRAM dedicada, la memoria de video es la compartida.
            vram_txt = f"{fmt_num(used, 0)} / {fmt_num(total, 0)} MB"
        else:
            vram_txt = "—"
        rows.append(("VRAM", vram_txt))
        if has_dedicated and has_shared:
            rows.append(("Mem. compartida",
                         f"{fmt_num(used, 0)} / {fmt_num(total, 0)} MB"))
        fan = lhm.get("gpu_fan")
        if fan is not None:
            fan_unit = lhm.get("gpu_fan_unit", "")
            rows.append(("Ventilador",
                         f"{fmt_num(fan, 0)} {fan_unit}".strip()))
        return "GPU", ACCENTS["gpu"], rows

    def _ensure_tip_window(self):
        if self.tip_win is not None:
            return
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=TRANSPARENT)
        win.withdraw()
        try:
            win.attributes("-transparentcolor", TRANSPARENT)
            win.attributes("-topmost", True)
        except Exception:
            pass
        cv = tk.Canvas(win, bg=TRANSPARENT, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        self.tip_win = win
        self.tip_canvas = cv
        self._make_click_through(win)

    @staticmethod
    def _make_click_through(win):
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            user32 = ctypes.windll.user32
            get = getattr(user32, "GetWindowLongPtrW",
                          user32.GetWindowLongW)
            put = getattr(user32, "SetWindowLongPtrW",
                          user32.SetWindowLongW)
            gwl_exstyle = -20
            style = get(hwnd, gwl_exstyle)
            style |= 0x00000020      # WS_EX_TRANSPARENT (clic atraviesa)
            style |= 0x08000000      # WS_EX_NOACTIVATE
            style |= 0x00000080      # WS_EX_TOOLWINDOW
            put(hwnd, gwl_exstyle, style)
        except Exception:
            pass

    def _show_tip(self, key):
        self.tip_after = None
        if key in self.pins or self.menu_win is not None:
            return
        title, accent, rows = self._tip_content(key)
        if not rows:
            return
        mw, row_h, header, pad = 250, 18, 32, 8
        mh = header + row_h * len(rows) + pad
        col = self.cols[key]
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = int(self.root.winfo_x() + col["x0"] - 6)
        x = min(max(6, x), sw - mw - 8)
        y = self.root.winfo_y() + self.h + 8
        for _ in range(6):
            hit = self._pin_overlaps(x, y, mw, mh, None)
            if hit is None:
                break
            y = hit[1] + hit[3] + 8
        if y + mh > sh - 44:
            y = max(6, self.root.winfo_y() - mh - 8)
        x, y = int(x), int(y)
        self._ensure_tip_window()
        win, cv = self.tip_win, self.tip_canvas
        win.geometry(f"{mw}x{mh}+{x}+{y}")
        cv.configure(width=mw, height=mh)
        cv.delete("all")
        self._menu_round(cv, 1, 1, mw - 1, mh - 1, 10, fill="#0e141d",
                         outline="#2a3646", width=1)
        cv.create_oval(14, 16, 20, 22, fill=accent, outline="")
        cv.create_text(26, 19, text=title, anchor="w", fill=TEXT_LABEL,
                       font=self.f_label)
        cv.create_line(12, 31, mw - 12, 31, fill="#202b39")
        self.tip_value_ids = []
        for i, (label, value) in enumerate(rows):
            yy = header + i * row_h + 9
            cv.create_text(14, yy, text=label, anchor="w", fill="#8794a5",
                           font=self.f_tip)
            vid = cv.create_text(mw - 14, yy, text=value, anchor="e",
                                 fill=TEXT, font=self.f_tipv)
            self.tip_value_ids.append(vid)
        win.deiconify()
        win.lift()
        self.tip_key = key

    def _refresh_tip(self):
        if self.tip_win is None or not self.tip_key:
            return
        try:
            _, _, rows = self._tip_content(self.tip_key)
            if len(rows) != len(self.tip_value_ids):
                return
            for vid, (_, value) in zip(self.tip_value_ids, rows):
                self.tip_canvas.itemconfigure(vid, text=value)
        except Exception:
            pass

    def _hide_tip(self):
        self.tip_key = None
        self.tip_value_ids = []
        if self.tip_win is not None:
            try:
                self.tip_win.withdraw()
            except Exception:
                pass

    def _cancel_tip(self):
        if self.tip_after is not None:
            try:
                self.root.after_cancel(self.tip_after)
            except Exception:
                pass
            self.tip_after = None

    # ------------------------------------------- ventanita fija (al hacer clic)
    @staticmethod
    def _mark_tool_window(win):
        try:
            hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
            user32 = ctypes.windll.user32
            get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            put = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            style = get(hwnd, -20)
            style |= 0x00000080      # WS_EX_TOOLWINDOW
            style |= 0x08000000      # WS_EX_NOACTIVATE
            put(hwnd, -20, style)
        except Exception:
            pass

    def _open_pin(self, key):
        if key not in self.cols:
            return
        self._cancel_tip()
        self._hide_tip()
        self._tip_pending = None
        if key in self.pins:
            self._close_pin(key)
            return
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=TRANSPARENT)
        try:
            win.attributes("-transparentcolor", TRANSPARENT)
            win.attributes("-topmost", True)
        except Exception:
            pass
        cv = tk.Canvas(win, bg=TRANSPARENT, highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        cv.bind("<ButtonPress-1>", lambda e, k=key: self._pin_press(e, k))
        cv.bind("<B1-Motion>", lambda e, k=key: self._pin_drag(e, k))
        cv.bind("<ButtonRelease-1>", lambda e, k=key: self._pin_release(e, k))
        self._mark_tool_window(win)
        self.pins[key] = {"win": win, "canvas": cv, "values": [],
                          "size": (260, 110)}
        self._render_pin(key)

    def _pin_press(self, event, key):
        pin = self.pins.get(key)
        if not pin:
            return
        if event.x > pin["size"][0] - 30 and event.y < 34:
            self._close_pin(key)
            return
        win = pin["win"]
        self._pin_drag_state = (key, event.x_root - win.winfo_x(),
                                event.y_root - win.winfo_y())

    def _pin_drag(self, event, key):
        state = self._pin_drag_state
        if not state or state[0] != key or key not in self.pins:
            return
        _, off_x, off_y = state
        win = self.pins[key]["win"]
        win.geometry(f"+{event.x_root - off_x}+{event.y_root - off_y}")

    def _pin_release(self, _event, _key=None):
        self._pin_drag_state = None

    def _pin_overlaps(self, x, y, mw, mh, exclude):
        for key, pin in self.pins.items():
            if key == exclude:
                continue
            win = pin["win"]
            try:
                px, py = win.winfo_x(), win.winfo_y()
            except Exception:
                continue
            pw, ph = pin["size"]
            if (x < px + pw and x + mw > px
                    and y < py + ph and y + mh > py):
                return (px, py, pw, ph)
        return None

    def _pin_position(self, key, mw, mh):
        col = self.cols[key]
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        base_x = int(self.root.winfo_x() + col["x0"] - 6)
        base_x = min(max(6, base_x), sw - mw - 8)
        top = self.root.winfo_y() + self.h + 8
        x, y = base_x, top
        for _ in range(8):
            if y + mh > sh - 44:
                break
            hit = self._pin_overlaps(x, y, mw, mh, key)
            if hit is None:
                return x, y
            y = hit[1] + hit[3] + 10
        y = self.root.winfo_y() - mh - 8
        for _ in range(6):
            if y < 6:
                break
            hit = self._pin_overlaps(x, y, mw, mh, key)
            if hit is None:
                return x, y
            y = hit[1] - mh - 10
        for i in range(1, 10):
            x = min(max(6, base_x + i * 24), sw - mw - 8)
            y = top + i * 16
            if (y + mh <= sh - 44
                    and self._pin_overlaps(x, y, mw, mh, key) is None):
                return x, y
        return base_x, top

    def _render_pin(self, key, reposition=True):
        pin = self.pins.get(key)
        if not pin:
            return
        title, accent, rows = self._tip_content(key)
        mw, row_h, header, pad = 260, 19, 34, 10
        mh = header + row_h * len(rows) + pad
        win, cv = pin["win"], pin["canvas"]
        if reposition:
            x, y = self._pin_position(key, mw, mh)
        else:
            try:
                x, y = win.winfo_x(), win.winfo_y()
            except Exception:
                x, y = self._pin_position(key, mw, mh)
        win.geometry(f"{mw}x{mh}+{int(x)}+{int(y)}")
        cv.configure(width=mw, height=mh)
        cv.delete("all")
        self._menu_round(cv, 1, 1, mw - 1, mh - 1, 10, fill="#0e141d",
                         outline="#33445a", width=1)
        cv.create_oval(14, 17, 20, 23, fill=accent, outline="")
        cv.create_text(26, 20, text=title, anchor="w", fill=TEXT_LABEL,
                       font=self.f_label)
        close = cv.create_text(mw - 18, 18, text="✕", anchor="center",
                               fill="#8b99a9", font=("Segoe UI", 9))

        def enter_close(_e):
            cv.itemconfigure(close, fill="#ffffff")
            cv.configure(cursor="hand2")

        def leave_close(_e):
            cv.itemconfigure(close, fill="#8b99a9")
            cv.configure(cursor="arrow")

        cv.tag_bind(close, "<Button-1>", lambda e, k=key: self._close_pin(k))
        cv.tag_bind(close, "<Enter>", enter_close)
        cv.tag_bind(close, "<Leave>", leave_close)
        cv.create_line(12, 33, mw - 12, 33, fill="#202b39")
        values = []
        for i, (label, value) in enumerate(rows):
            yy = header + i * row_h + 9
            cv.create_text(14, yy, text=label, anchor="w", fill="#8794a5",
                           font=self.f_tip)
            vid = cv.create_text(mw - 14, yy, text=value, anchor="e",
                                 fill=TEXT, font=self.f_tipv)
            values.append(vid)
        pin["values"] = values
        pin["size"] = (mw, mh)
        win.deiconify()
        win.lift()

    def _refresh_pin(self):
        for key in list(self.pins):
            pin = self.pins[key]
            try:
                _, _, rows = self._tip_content(key)
                if len(rows) != len(pin["values"]):
                    self._render_pin(key, reposition=False)
                    continue
                for vid, (_, value) in zip(pin["values"], rows):
                    pin["canvas"].itemconfigure(vid, text=value)
            except Exception:
                pass

    def _close_pin(self, key=None):
        if key is None:
            keys = list(self.pins)
        else:
            keys = [key] if key in self.pins else []
        for k in keys:
            pin = self.pins.pop(k)
            try:
                pin["win"].destroy()
            except Exception:
                pass
        if not self.pins:
            self._pin_drag_state = None

    # ------------------------------------------------------- menu contextual
    def _menu_round(self, cv, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return cv.create_polygon(pts, smooth=True, splinesteps=24, **kw)

    def _menu_hover_bind(self, items, color):
        cv = self.menu_canvas
        rect = items[0]
        for it in items:
            cv.tag_bind(it, "<Enter>",
                        lambda e, r=rect: cv.itemconfigure(r, fill=color))
            cv.tag_bind(it, "<Leave>",
                        lambda e, r=rect: cv.itemconfigure(r, fill=""))

    def _menu_row(self, cv, y0, label, action, danger=False, close=True):
        mw = self.menu_size[0]
        row = self._menu_round(cv, 6, y0, mw - 6, y0 + 32, 8,
                               fill="", outline="")
        txt = cv.create_text(16, y0 + 16, text=label, anchor="w",
                             fill="#ff8080" if danger else "#dbe5f0",
                             font=self.f_menu)
        self._menu_hover_bind((row, txt), "#1b2532")
        for it in (row, txt):
            cv.tag_bind(it, "<Button-1>",
                        lambda e, a=action, c=close: self._menu_run(a, c))
        cv.tag_bind(row, "<Enter>", lambda e: cv.configure(cursor="hand2"))
        cv.tag_bind(row, "<Leave>", lambda e: cv.configure(cursor="arrow"))
        return row, txt

    def _menu_run(self, action, close=True):
        try:
            action()
        finally:
            if close:
                self._close_menu()

    def _make_popup(self, px, py, mw, mh):
        self._close_menu()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = max(6, min(px, sw - mw - 8))
        y = max(6, min(py, sh - mh - 48))
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=TRANSPARENT)
        try:
            win.attributes("-transparentcolor", TRANSPARENT)
            win.attributes("-topmost", True)
        except Exception:
            pass
        win.geometry(f"{mw}x{mh}+{x}+{y}")
        cv = tk.Canvas(win, width=mw, height=mh, bg=TRANSPARENT,
                       highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)
        self.menu_win = win
        self.menu_canvas = cv
        self.menu_size = (mw, mh)
        return win, cv

    def _finish_popup(self, win, cv):
        cv.bind("<Button-1>", self._menu_click_out)
        win.bind("<Button-1>", self._menu_click_out)
        win.bind("<Button-3>", lambda e: self._close_menu())
        win.bind("<Escape>", lambda e: self._close_menu())
        win.bind("<FocusOut>", self._menu_focus_out)
        try:
            win.update()
            win.focus_force()
        except Exception:
            pass
        self._menu_poll_id = self.root.after(50, self._menu_poll)

    def _show_menu(self, px, py):
        self._close_pin()
        self._menu_pos = (px, py)
        mw, mh = 248, 280
        win, cv = self._make_popup(px, py, mw, mh)

        self._menu_round(cv, 1, 1, mw - 1, mh - 1, 12, fill="#121923",
                         outline="#2c3949", width=1)

        topmost = bool(self.cfg.get("topmost", True))
        self.chk_row = self._menu_round(cv, 6, 8, mw - 6, 40, 8,
                                        fill="", outline="")
        self.chk_box = self._menu_round(
            cv, 16, 16, 32, 32, 4,
            fill="#2f6db3" if topmost else "#161f2b",
            outline="#4b82bd" if topmost else "#3a495c", width=1)
        self.chk_mark = cv.create_text(24, 24, text="✓" if topmost else "",
                                       fill="#ffffff",
                                       font=("Segoe UI", 8, "bold"))
        chk_txt = cv.create_text(40, 24, text="Siempre visible", anchor="w",
                                 fill="#dbe5f0", font=self.f_menu)
        self._menu_hover_bind((self.chk_row, chk_txt, self.chk_box,
                               self.chk_mark), "#1b2532")
        for it in (self.chk_row, chk_txt, self.chk_box, self.chk_mark):
            cv.tag_bind(it, "<Button-1>",
                        lambda e: self._toggle_topmost())
        cv.tag_bind(self.chk_row, "<Enter>",
                    lambda e: cv.configure(cursor="hand2"))
        cv.tag_bind(self.chk_row, "<Leave>",
                    lambda e: cv.configure(cursor="arrow"))

        cv.create_text(16, 52, text="OPACIDAD", anchor="w", fill="#6f7d8d",
                       font=self.f_section)
        self.opacity_chips = []
        current = int(round(float(self.cfg.get("opacity", 1.0)) * 100))
        for i, pct in enumerate((100, 90, 80, 70)):
            cx = 14 + i * 56
            chip = self._menu_round(cv, cx, 60, cx + 50, 84, 6, fill="",
                                    outline="", width=1)
            label = cv.create_text(cx + 25, 72, text=f"{pct}%",
                                   fill="#8a97a8", font=self.f_small)
            self.opacity_chips.append((chip, label, pct))
            for it in (chip, label):
                cv.tag_bind(it, "<Button-1>",
                            lambda e, p=pct: self._menu_set_opacity(p))
            cv.tag_bind(chip, "<Enter>",
                        lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind(chip, "<Leave>",
                        lambda e: cv.configure(cursor="arrow"))
        self._paint_chips(current)

        cv.create_line(14, 94, mw - 14, 94, fill="#242f3d")
        self._menu_row(cv, 100, "Elegir disco…",
                       lambda: self._show_disk_menu(*self._menu_pos),
                       close=False)
        vista = ("Vista normal (108 px)" if self.view == "bar"
                 else "Vista de barra (96 px)")
        self._menu_row(cv, 132, vista, self._toggle_view)
        self._menu_row(cv, 164, "Restablecer posición",
                       self._reset_position)
        self._menu_row(cv, 196, "Abrir carpeta",
                       lambda: os.startfile(APP_DIR))
        cv.create_line(14, 234, mw - 14, 234, fill="#242f3d")
        self._menu_row(cv, 240, "Salir", self._quit, danger=True)

        self._finish_popup(win, cv)

    def _show_disk_menu(self, px, py):
        self._close_pin()
        snap = self.sampler.snapshot()
        disk = snap.get("disk", {})
        options = disk.get("options") or []
        if not options:
            return
        mw = 300
        row_h = 46
        top = 34
        mh = top + row_h * len(options) + 10
        win, cv = self._make_popup(px, py, mw, mh)
        self._menu_round(cv, 1, 1, mw - 1, mh - 1, 12, fill="#121923",
                         outline="#2c3949", width=1)
        cv.create_text(16, 19, text="SELECCIONAR DISCO", anchor="w",
                       fill="#6f7d8d", font=self.f_section)
        target = disk.get("target", "total")
        for i, opt in enumerate(options):
            y0 = top + i * row_h
            active = opt.get("key") == target
            row = self._menu_round(
                cv, 8, y0, mw - 8, y0 + row_h - 6, 8,
                fill="#182635" if active else "",
                outline="#31577f" if active else "", width=1)
            title = cv.create_text(
                20, y0 + 14, text=opt.get("title", ""), anchor="w",
                fill="#e6eef8" if active else "#dbe5f0", font=self.f_menu)
            pct = cv.create_text(
                mw - 20, y0 + 14, text=f"{opt.get('pct', 0):.0f} %",
                anchor="e", fill=ACCENTS["disk"], font=self.f_disk_pct)
            sub = cv.create_text(
                20, y0 + 31, text=opt.get("sub", ""), anchor="w",
                fill="#7d8a9a", font=self.f_small)

            def enter(e, r=row, a=active):
                if not a:
                    cv.itemconfigure(r, fill="#1b2532")
                cv.configure(cursor="hand2")

            def leave(e, r=row, a=active):
                if not a:
                    cv.itemconfigure(r, fill="")

            for it in (row, title, pct, sub):
                cv.tag_bind(it, "<Enter>", enter)
                cv.tag_bind(it, "<Leave>", leave)
                cv.tag_bind(it, "<Button-1>",
                            lambda e, k=opt.get("key"):
                            self._menu_run(lambda: self._select_disk(k)))
        self._finish_popup(win, cv)

    def _select_disk(self, key):
        self.cfg["disk"] = key
        self.sampler.set_disk_target(key)
        self._save_config()

    def _menu_focus_out(self, event):
        if event.widget is not self.menu_win:
            return
        self.root.after(80, self._menu_focus_check)

    def _menu_focus_check(self):
        win = getattr(self, "menu_win", None)
        if not win:
            return
        try:
            focused = win.focus_displayof()
            if focused is None or not str(focused).startswith(str(win)):
                self._close_menu()
        except Exception:
            pass

    def _menu_poll(self):
        if not getattr(self, "menu_win", None):
            return
        try:
            class _PT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = _PT()
            user32 = ctypes.windll.user32
            user32.GetCursorPos(ctypes.byref(pt))
            pressed = any(user32.GetAsyncKeyState(k) & 0x8000
                          for k in (0x01, 0x02))
            x = self.menu_win.winfo_rootx()
            y = self.menu_win.winfo_rooty()
            w, h = self.menu_size
            inside = x <= pt.x < x + w and y <= pt.y < y + h
            if pressed and not inside:
                self._close_menu()
                return
        except Exception:
            pass
        self._menu_poll_id = self.root.after(50, self._menu_poll)

    def _paint_chips(self, current):
        cv = self.menu_canvas
        for chip, label, pct in self.opacity_chips:
            active = abs(pct - current) < 5
            cv.itemconfigure(chip,
                             fill="#1d2f44" if active else "",
                             outline="#3f6d9e" if active else "#26313f")
            cv.itemconfigure(label,
                             fill="#8cc4ff" if active else "#8a97a8")

    def _menu_set_opacity(self, pct):
        self._set_opacity(pct / 100.0)
        self._paint_chips(pct)

    def _menu_click_out(self, event):
        mw, mh = self.menu_size
        if event.x < 0 or event.y < 0 or event.x >= mw or event.y >= mh:
            self._close_menu()

    def _close_menu(self):
        win = getattr(self, "menu_win", None)
        if not win:
            return
        self.menu_win = None
        try:
            win.grab_release()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass

    def _toggle_topmost(self):
        value = not bool(self.cfg.get("topmost", True))
        self.root.attributes("-topmost", value)
        self.cfg["topmost"] = value
        self._save_config()
        if getattr(self, "menu_win", None):
            self.menu_canvas.itemconfigure(
                self.chk_box,
                fill="#2f6db3" if value else "#161f2b",
                outline="#4b82bd" if value else "#3a495c")
            self.menu_canvas.itemconfigure(
                self.chk_mark, text="✓" if value else "")

    def _set_opacity(self, value):
        self.root.attributes("-alpha", value)
        self.cfg["opacity"] = value
        self._save_config()

    def _reset_position(self):
        self._close_pin()
        self._cancel_tip()
        self._hide_tip()
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{max(0, (sw - W) // 2)}+24")
        self.root.update_idletasks()
        self._save_config()

    def _toggle_view(self):
        self.view = "bar" if self.view == "normal" else "normal"
        self.cfg["view"] = self.view
        self._save_config()
        self._close_menu()
        self._close_pin()
        self._cancel_tip()
        self._hide_tip()
        self._apply_view()

    def _apply_view(self):
        self.h = VIEWS[self.view]["h"]
        self.import_fonts()
        x, y = self.root.winfo_x(), self.root.winfo_y()
        self.root.geometry(f"{W}x{self.h}+{x}+{y}")
        self.canvas.configure(width=W, height=self.h)
        self.canvas.delete("all")
        self.close_visible = False
        self._build()
        self._draw_graphs()
        snap = self.sampler.snapshot()
        if snap:
            self._apply(snap)
        if self.hover:
            self._set_hover(True)

    def _quit(self):
        self._save_config()
        self.sampler.stop_flag = True
        self._close_menu()
        try:
            self.root.destroy()
        except Exception:
            pass

    # --------------------------------------------------------------- update
    def _place_unit(self, key, value_text):
        col = self.cols[key]
        x0, value_id, unit_id = col["x0"], col["value"], col["unit"]
        width = self.f_value.measure(value_text)
        self.canvas.coords(unit_id, x0 + width + 4,
                           VIEWS[self.view]["unit_y"])

    def _apply(self, snap):
        for key in ("cpu", "ram"):
            data = snap.get(key, {})
            pct = int(round(data.get("pct", 0)))
            text = str(pct)
            col = self.cols[key]
            self.canvas.itemconfigure(col["value"], text=text)
            self.canvas.itemconfigure(col["unit"], text="%")
            self._place_unit(key, text)
            detail = self._fit(data.get("detail", ""), self.f_detail,
                               col["bw"])
            self.canvas.itemconfigure(col["detail"], text=detail)

        disk = snap.get("disk", {})
        pct = int(round(disk.get("pct", 0)))
        text = str(pct)
        col = self.cols["disk"]
        self.canvas.itemconfigure(col["value"], text=text)
        self.canvas.itemconfigure(col["unit"], text="%")
        self._place_unit("disk", text)
        detail_text = self._fit(disk.get("detail", ""), self.f_detail,
                                col["bw"] - 16)
        self.canvas.itemconfigure(col["detail"], text=detail_text)
        caret_x = col["x0"] + self.f_detail.measure(detail_text) + 7
        detail_y = VIEWS[self.view]["detail_y"]
        self.canvas.coords(self.disk_caret, caret_x, detail_y - 4,
                           caret_x + 8, detail_y - 4,
                           caret_x + 4, detail_y)

        net = snap.get("net", {})
        col = self.cols["net"]
        value = net.get("value", "0 B/s")
        num, _, unit = value.partition(" ")
        self.canvas.itemconfigure(col["value"], text=num)
        self.canvas.itemconfigure(col["unit"], text=unit)
        self._place_unit("net", num)
        detail = self._fit(net.get("detail", ""), self.f_detail, col["bw"])
        self.canvas.itemconfigure(col["detail"], text=detail)

        gpu = snap.get("gpu", {})
        col = self.cols["gpu"]
        if gpu.get("pct_known", True):
            text = str(int(round(gpu.get("pct", 0))))
            self.canvas.itemconfigure(col["value"], text=text)
            self.canvas.itemconfigure(col["unit"], text="%")
            self._place_unit("gpu", text)
        else:
            self.canvas.itemconfigure(col["value"], text="—")
            self.canvas.itemconfigure(col["unit"], text="")
        detail = gpu.get("detail", "")
        detail = self._fit(detail, self.f_detail, col["bw"])
        self.canvas.itemconfigure(col["detail"], text=detail)

        temp = snap.get("temp", {})
        self._set_temp("cpu", temp.get("cpu"))
        self._set_temp("gpu", temp.get("gpu"))

        th = self.cfg.get("thresholds", DEFAULT_THRESHOLDS)
        cpu_temp = temp.get("cpu")
        gpu_temp = temp.get("gpu")
        hdd_temp = (self.sampler.sensors or {}).get("hdd_temp")
        self._set_alert(
            "cpu",
            snap.get("cpu", {}).get("pct", 0) >= th.get("cpu", 90)
            or (cpu_temp is not None
                and cpu_temp >= th.get("temp_cpu", 80)))
        self._set_alert(
            "ram", snap.get("ram", {}).get("pct", 0) >= th.get("ram", 90))
        self._set_alert(
            "disk",
            disk.get("pct", 0) >= th.get("disk", 90)
            or (hdd_temp is not None
                and hdd_temp >= th.get("temp_hdd", 75)))
        gpu_known = gpu.get("pct_known", True)
        self._set_alert(
            "gpu",
            (gpu_known and gpu.get("pct", 0) >= th.get("gpu", 90))
            or (gpu_temp is not None
                and gpu_temp >= th.get("temp_gpu", 80)))

    def _set_alert(self, key, active):
        active = bool(active)
        alerts = getattr(self, "_alerts", None)
        if alerts is None:
            alerts = self._alerts = {}
        if alerts.get(key) == active:
            return
        alerts[key] = active
        col = self.cols.get(key)
        if not col:
            return
        color = TEMP_HOT if active else col["accent"]
        text_color = TEMP_HOT if active else TEXT
        self.canvas.itemconfigure(col["value"], fill=text_color)
        self.canvas.itemconfigure(col["unit"], fill=color)
        self.canvas.itemconfigure(col["line"], fill=color)
        self.canvas.itemconfigure(col["dot"], fill=color)
        self.canvas.itemconfigure(
            col["area"], fill=blend(color, "#0d1219", 0.24))

    def _set_temp(self, key, value):
        col = self.cols[key]
        if value is None:
            self.canvas.itemconfigure(col["temp"], text="")
            return
        th = self.cfg.get("thresholds", DEFAULT_THRESHOLDS)
        hot = float(th.get("temp_cpu" if key == "cpu" else "temp_gpu", 80))
        warm = hot - 15.0
        t = int(round(value))
        if t >= hot:
            color = TEMP_HOT
        elif t >= warm:
            color = TEMP_WARM
        else:
            color = col["accent"]
        self.canvas.itemconfigure(col["temp"], text=f"{t}°", fill=color)

    def _push_history(self, snap):
        now = time.monotonic()

        def val(key, known=True):
            if not known:
                return 0.0
            return float(snap.get(key, {}).get("pct", 0)) / 100.0

        gpu = snap.get("gpu", {})
        values = {
            "cpu": val("cpu"),
            "ram": val("ram"),
            "disk": val("disk"),
            "net": val("net"),
            "gpu": val("gpu", gpu.get("pct_known", True)),
        }
        for key, v in values.items():
            self.hist[key].append((now, max(0.0, min(1.0, v))))

    def _draw_graphs(self):
        now = time.monotonic()
        t0 = now - HIST_SECONDS
        spec = VIEWS[self.view]
        y1, y2 = spec["graph_top"], spec["graph_bot"]
        span = float(y2 - y1)
        for key in ("cpu", "ram", "disk", "net", "gpu"):
            col = self.cols[key]
            x0, bw = col["x0"], col["bw"]
            pts = self.hist[key]
            while pts and pts[0][0] < t0 - 2:
                pts.popleft()
            if not pts:
                continue

            scale = 1.0
            if key == "net":
                peak = max(v for _, v in pts)
                scale = max(0.08, min(1.0, peak * 1.3))

            coords = []
            last = 0.0
            for t, v in pts:
                if t < t0:
                    continue
                x = x0 + (t - t0) / HIST_SECONDS * bw
                last = max(0.0, min(1.0, v / scale))
                coords.extend((x, y2 - last * span))
            if not coords:
                continue
            # prolongar hasta el borde derecho con el ultimo valor
            coords.extend((x0 + bw, y2 - last * span))

            self.canvas.coords(col["line"], *coords)
            self.canvas.coords(col["area"], *(coords + [
                x0 + bw, y2 + 1, coords[0], y2 + 1]))
            lx, ly = coords[-2], coords[-1]
            self.canvas.coords(col["dot"], lx - 1.7, ly - 1.7,
                               lx + 1.7, ly + 1.7)

    def _fit(self, text, font, width):
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def _tick(self):
        snap = self.sampler.snapshot()
        if snap.get("seq") != self.last_seq:
            self.last_seq = snap.get("seq")
            if snap:
                self._push_history(snap)
                self._apply(snap)
        # graficos: refresco algo mas lento que la animacion general
        self._graph_tick += 1
        if self._graph_tick % 2 == 0:
            self._draw_graphs()
        if self._graph_tick % 20 == 0:
            self._refresh_tip()
            self._refresh_pin()
        self.root.after(60, self._tick)

    # --------------------------------------------------- integracion windows
    def _make_toolwindow(self):
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            gwl_exstyle = -20
            ws_ex_toolwindow = 0x00000080
            ws_ex_appwindow = 0x00040000
            user32 = ctypes.windll.user32
            try:
                style = user32.GetWindowLongPtrW(hwnd, gwl_exstyle)
            except Exception:
                style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            style = (style | ws_ex_toolwindow) & ~ws_ex_appwindow
            try:
                user32.SetWindowLongPtrW(hwnd, gwl_exstyle, style)
            except Exception:
                user32.SetWindowLongW(hwnd, gwl_exstyle, style)
        except Exception:
            pass


def main():
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
    if not PSUTIL_OK:
        try:
            ctypes.windll.user32.MessageBoxW(
                None, "Falta el modulo 'psutil'.\n\nInstalalo con:\n"
                      "pip install psutil", "Monitor de sistema", 0x10)
        except Exception:
            pass
        return
    global _MUTEX
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool,
                                          ctypes.c_wchar_p]
        _MUTEX = kernel32.CreateMutexW(None, False,
                                       "Local\\MonitorSistemaFlotante")
        if kernel32.GetLastError() == 183:       # ERROR_ALREADY_EXISTS
            return
    except Exception:
        pass
    MonitorWidget().root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("\n===== %Y-%m-%d %H:%M:%S =====\n"))
            fh.write(traceback.format_exc())
        raise
