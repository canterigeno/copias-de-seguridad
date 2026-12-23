"""
unidad.py — v2.12: ver una copia cifrada del TrueNAS como una UNIDAD de
Windows (una letra en el Explorador) con todo DESCIFRADO al vuelo, para abrir, copiar, mover, renombrar y arrastrar
como en cualquier disco. En el TrueNAS todo sigue cifrado; lo descifrado solo existe mientras la unidad está abierta.

Usa «rclone mount» con WinFsp (controlador gratuito y firmado). Si WinFsp no está instalado, la app trae su instalador
oficial (winfsp-2.1.25156.msi, SHA-256 073a70e0…9f7a) y lo instala ella sola (Windows pide permiso de administrador
UNA vez).
"""
import ctypes
import os
import string
import subprocess
import time

MSI = "winfsp-2.1.25156.msi"
SHA_MSI = "073a70e00f77423e34bed98b86e600def93393ba5822204fac57a29324db9f7a"
_montadas = {}  # letra -> Popen


def _sin_ventana():
    return 0x08000000 if os.name == "nt" else 0


def winfsp_instalada():
    if os.name != "nt":
        return False
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files")):
        if os.path.isfile(os.path.join(base, "WinFsp", "bin", "winfsp-x64.dll")):
            return True
    try:
        import winreg
        for vista in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WinFsp", 0, winreg.KEY_READ | vista) as k:
                    d = winreg.QueryValueEx(k, "InstallDir")[0]
                    if d and os.path.isfile(os.path.join(d, "bin", "winfsp-x64.dll")):
                        return True
            except OSError:
                pass
    except ImportError:
        pass
    return False


def ruta_msi():
    import sys
    for base in (os.path.dirname(os.path.abspath(sys.executable)), os.path.dirname(os.path.abspath(__file__)),
                 os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "_internal")):
        p = os.path.join(base, MSI)
        if os.path.isfile(p):
            return p
    return None


def instalar_winfsp(espera=300):
    """Lanza el instalador oficial de WinFsp con permiso de administrador (sale el aviso de Windows) y espera."""
    import hashlib
    msi = ruta_msi()
    if not msi:
        raise RuntimeError(f"No encuentro {MSI} junto a la app.")
    if hashlib.sha256(open(msi, "rb").read()).hexdigest() != SHA_MSI:
        raise RuntimeError("El instalador de WinFsp que trae la app no es el oficial (la huella no coincide): no lo uso.")

    class SEI(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                    ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                    ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                    ("dwHotKey", ctypes.c_ulong), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]
    sei = SEI()
    sei.cbSize = ctypes.sizeof(SEI)
    sei.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "runas"
    sei.lpFile = "msiexec.exe"
    sei.lpParameters = f'/i "{msi}" /passive /norestart'
    sei.nShow = 1
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        raise RuntimeError("No se ha dado permiso para instalar WinFsp (o Windows lo ha impedido).")
    ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, int(espera * 1000))
    codigo = ctypes.c_ulong(0)
    ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(codigo))
    ctypes.windll.kernel32.CloseHandle(sei.hProcess)
    if codigo.value not in (0, 3010) or not winfsp_instalada():
        raise RuntimeError(f"La instalación de WinFsp no ha terminado bien (código {codigo.value}).")
    return True


def letra_libre(preferidas="RQPOXWV"):
    usadas = set()
    if os.name == "nt":
        mascara = ctypes.windll.kernel32.GetLogicalDrives()
        usadas = {string.ascii_uppercase[i] for i in range(26) if mascara >> i & 1}
    for l in preferidas + "ZYUTSNMLKJIHGF":
        if l not in usadas and l not in _montadas:
            return l
    raise RuntimeError("No queda ninguna letra de unidad libre.")


def montar(rclone, entorno, nombre, letra=None, espera=30, registro=lambda t: None):
    """Monta «copia:» (el remoto cifrado que define 'entorno') en una letra. Devuelve la letra."""
    if not winfsp_instalada():
        raise RuntimeError("Falta WinFsp.")
    letra = (letra or letra_libre()).upper()
    nombre_vol = "".join(c for c in (nombre or "Copia") if c.isalnum() or c in " -_")[:30] or "Copia"
    args = [rclone, "mount", "copia:", f"{letra}:", "--vfs-cache-mode", "writes", "--volname", f"Copia {nombre_vol}",
            "--contimeout", "10s", "--timeout", "60s", "--dir-cache-time", "30s", "--network-mode"]
    p = subprocess.Popen(args, env=entorno, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", creationflags=_sin_ventana())
    fin = time.time() + espera
    while time.time() < fin:
        if p.poll() is not None:
            err = (p.stderr.read() or "").strip().splitlines()
            raise RuntimeError("rclone no pudo abrir la unidad: " + (err[-1] if err else f"código {p.returncode}"))
        if os.path.isdir(f"{letra}:\\"):
            _montadas[letra] = p
            registro(f"Unidad {letra}: abierta (copia descifrada «{nombre}»).")
            return letra
        time.sleep(0.5)
    p.kill()
    raise RuntimeError("La unidad no ha aparecido a tiempo.")


def desmontar(letra, registro=lambda t: None):
    p = _montadas.pop(letra.upper(), None)
    if p is None:
        return False
    if p.poll() is None:
        try:  # cierre limpio: rclone recibe Ctrl+Break y sube lo pendiente; si no, a la fuerza
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T"], capture_output=True, creationflags=_sin_ventana())
            p.wait(timeout=15)
        except Exception:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=_sin_ventana())
    registro(f"Unidad {letra}: cerrada.")
    return True


def montadas():
    for l, p in list(_montadas.items()):
        if p.poll() is not None:
            _montadas.pop(l, None)
    return sorted(_montadas)


def desmontar_todo(registro=lambda t: None):
    for l in list(_montadas):
        desmontar(l, registro)
