"""
veracrypt.py — Volúmenes VeraCrypt.

Cada volumen se describe en config.json, lista «volumenes_veracrypt» (se edita en Ajustes):
  "nombre":   "MiVolumen"          nombre claro (y etiqueta esperada del disco ya montado)
  "origen":   "ID:8F7DA195…"        ID de VeraCrypt,
              "\\Device\\Harddisk1\\Partition2" o la ruta de un CONTENEDOR (un contenedor)
  "letra":    "E"                   letra donde se monta
  "etiqueta": "MiVolumen"          (opcional) etiqueta que debe tener al montarse; si no coincide, la app no copia

Reglas:
- NUNCA se monta por la letra que Windows le da a la partición cifrada (p. ej. D:): por ID o por \\Device.
- Si la letra de montaje está ocupada por OTRA unidad que no es VeraCrypt, no se monta (no se confunden discos).
- Desmontar: NUNCA con /force. Si hay archivos abiertos, VeraCrypt no desmonta y se avisa.
- La contraseña: o la guarda Windows (DPAPI, ver automatico.py) o la pide VeraCrypt en SU propia ventana (la
  app no la ve). Nota honesta: si está guardada, VeraCrypt solo la acepta por la línea de órdenes (/password);
  la ve un instante el propio usuario de Windows (no otros usuarios sin permisos de administrador). Nunca se
  escribe en registros: las órdenes que se apuntan llevan «****».
- También detecta discos con letra que Windows no sabe leer (típico de una partición VeraCrypt con letra
  asignada: Windows ofrece «Debe formatear el disco»). La app avisa y explica cómo QUITAR esa letra; no lo hace ella.
"""
import ctypes
import os
import shutil
import string
import subprocess
import time

ES_WINDOWS = os.name == "nt"
if ES_WINDOWS:
    from ctypes import wintypes as _wt
    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _K32.CreateFileW.restype = _wt.HANDLE
    _K32.CreateFileW.argtypes = [_wt.LPCWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, _wt.DWORD, _wt.HANDLE]
    _K32.DeviceIoControl.argtypes = [_wt.HANDLE, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, ctypes.c_void_p, _wt.DWORD,
                                     ctypes.POINTER(_wt.DWORD), ctypes.c_void_p]
    _K32.CloseHandle.argtypes = [_wt.HANDLE]


def ruta_veracrypt():
    for c in (r"C:\Program Files\VeraCrypt\VeraCrypt.exe", r"C:\Program Files (x86)\VeraCrypt\VeraCrypt.exe",
              shutil.which("VeraCrypt.exe") or ""):
        if c and os.path.isfile(c):
            return c
    raise FileNotFoundError("VeraCrypt no está instalado en este equipo (no encuentro VeraCrypt.exe). "
                            "Instálalo desde veracrypt.fr y vuelve a probar.")


def instalado():
    try:
        ruta_veracrypt()
        return True
    except FileNotFoundError:
        return False


def _letra(letra):
    return (letra or "").strip().rstrip(":\\/").upper()[:1]


def dispositivo(letra):
    """Lo que hay detrás de una letra según Windows (p. ej. '\\Device\\VeraCryptVolumeE'). '' si nada."""
    L = _letra(letra)
    if not ES_WINDOWS or not L:
        return ""
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.QueryDosDeviceW(L + ":", buf, 1024):
        return buf.value
    return ""


def es_veracrypt(letra):
    return "veracrypt" in dispositivo(letra).lower()


def montado(letra):
    """¿Hay un volumen VeraCrypt montado y legible en esa letra?"""
    L = _letra(letra)
    return bool(L) and es_veracrypt(L) and os.path.isdir(L + ":\\")


def letra_ocupada(letra):
    L = _letra(letra)
    if not L:
        return False
    if ES_WINDOWS:
        return bool(ctypes.windll.kernel32.GetLogicalDrives() & (1 << (ord(L) - 65)))
    return os.path.exists(L + ":\\")


def identidad(letra):
    """{'etiqueta', 'serie', 'sistema', 'veracrypt'} del disco montado en 'letra' (o None si no hay nada legible)."""
    L = _letra(letra)
    if not ES_WINDOWS or not L:
        return None
    nombre = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    serie = ctypes.c_uint32(0)
    if not ctypes.windll.kernel32.GetVolumeInformationW(L + ":\\", nombre, 261, ctypes.byref(serie), None, None, fs, 261):
        return None
    s = serie.value
    return {"etiqueta": nombre.value, "serie": f"{s >> 16:04X}-{s & 0xFFFF:04X}", "sistema": fs.value,
            "veracrypt": es_veracrypt(L)}


def es_contenedor(origen):
    o = (origen or "").strip()
    return bool(o) and not o.upper().startswith("ID:") and not o.startswith("\\Device") and not o.startswith("\\\\?\\")


def origen_presente(origen):
    """None = no se puede saber antes de probar (ID o partición); True/False para contenedores (archivo)."""
    if es_contenedor(origen):
        return os.path.isfile(origen)
    return None


def _ejecutar(args, espera=300):
    r = subprocess.run([ruta_veracrypt()] + args, capture_output=True, text=True, timeout=espera,
                       creationflags=0x08000000 if ES_WINDOWS else 0)
    return r.returncode


def orden_texto(args):
    """La orden para el registro, con la contraseña tachada."""
    res, tapar = [], False
    for a in args:
        res.append("****" if tapar else a)
        tapar = a.lower() in ("/password", "/p")
    return "VeraCrypt " + " ".join(res)


def argumentos_montar(origen, letra, contrasena=None, solo_lectura=False):
    args = ["/volume", origen, "/letter", _letra(letra), "/cache", "n", "/quit"]
    if contrasena:
        args += ["/password", contrasena, "/silent", "/nowaitdlg", "y"]
    if solo_lectura:
        args += ["/mountoption", "ro"]
    return args


def montar(origen, letra, contrasena=None, solo_lectura=False, registro=None, espera=300):
    """Monta y devuelve (ok, motivo). Sin contraseña, VeraCrypt la pide en su propia ventana."""
    L = _letra(letra)
    if not origen:
        return False, "No está configurado de dónde montar (ID, partición o contenedor): ponlo en Ajustes › Volúmenes."
    if not instalado():
        return False, "VeraCrypt no está instalado en este equipo."
    if montado(L):
        return True, f"{L}: ya estaba montado."
    if letra_ocupada(L):
        return False, (f"La letra {L}: la está usando OTRA unidad que no es VeraCrypt. No se monta encima para no "
                       f"confundir discos (si se copiase, se copiaría el disco equivocado). Libera la letra {L}: o "
                       "elige otra en Ajustes › Volúmenes.")
    if origen_presente(origen) is False:
        return False, f"No está conectado: no encuentro «{origen}» (¿disco o pen sin enchufar?)."
    if es_contenedor(origen):
        origen = os.path.abspath(origen)  # VeraCrypt necesita la ruta completa del contenedor
    args = argumentos_montar(origen, L, contrasena, solo_lectura)
    if registro:
        registro(orden_texto(args))
    try:
        codigo = _ejecutar(args, espera)
    except subprocess.TimeoutExpired:
        return False, "VeraCrypt no ha contestado a tiempo (¿se quedó abierta su ventana de contraseña?)."
    for _ in range(20):
        if montado(L):
            break
        time.sleep(0.5)
    if montado(L):
        return True, f"{L}: montado" + (" en SOLO LECTURA." if solo_lectura else ".")
    if codigo != 0 and origen_presente(origen) is None:
        return False, ("No se pudo montar: contraseña incorrecta, o el disco/pen no está conectado, o el ID no "
                       "es el de este equipo.")
    return False, "No se pudo montar (contraseña incorrecta o volumen dañado)."


def desmontar(letra, registro=None):
    """Desmonta UNA letra SIN forzar. Devuelve (ok, motivo)."""
    L = _letra(letra)
    if not montado(L):
        if letra_ocupada(L) and not es_veracrypt(L):
            return False, f"{L}: no es un volumen VeraCrypt: no se toca."
        return True, f"{L}: no estaba montado."
    args = ["/dismount", L, "/quit", "/silent"]  # NUNCA /force
    if registro:
        registro(orden_texto(args))
    try:
        _ejecutar(args, 120)
    except subprocess.TimeoutExpired:
        pass
    for _ in range(10):
        if not montado(L):
            return True, f"{L}: desmontado."
        time.sleep(0.5)
    return False, (f"{L}: NO se ha desmontado porque hay archivos o carpetas abiertos en {L}: (o una ventana del "
                   f"Explorador). Ciérralos y vuelve a pulsar «Desmontar». No se fuerza para no estropear nada.")


# ---------------- discos que Windows no sabe leer (posible partición VeraCrypt con letra) ----------------
def discos_sin_formato(sistema_falso=None):
    """Letras de discos FIJOS o EXTRAÍBLES con letra pero sin un sistema de archivos que Windows entienda.
    Es lo que pasa con una partición cifrada con VeraCrypt que tiene letra (p. ej. D:): Windows ofrece
    formatearla y, si se acepta, SE BORRA TODO. 'sistema_falso' (pruebas): {letra: (tipo, legible)}."""
    res = []
    if sistema_falso is not None:
        for L, (tipo, legible) in sorted(sistema_falso.items()):
            if tipo in (2, 3) and not legible and not es_veracrypt(L):
                res.append(L)
        return res
    if not ES_WINDOWS:
        return res
    k32 = _K32
    mascara = k32.GetLogicalDrives()
    viejo = k32.SetErrorMode(1)  # sin cuadros de «inserte un disco»
    try:
        for i in range(26):
            if not mascara & (1 << i):
                continue
            L = string.ascii_uppercase[i]
            tipo = k32.GetDriveTypeW(L + ":\\")
            if tipo not in (2, 3) or es_veracrypt(L):
                continue
            if not k32.GetVolumeInformationW(L + ":\\", None, 0, None, None, None, None, 0):
                err = ctypes.get_last_error()
                if err in (1005, 1785, 87):  # no reconocido / formato no válido
                    res.append(L)
    finally:
        k32.SetErrorMode(viejo)
    return res


def aviso_sin_formato(letras):
    if not letras:
        return ""
    ls = ", ".join(L + ":" for L in letras)
    return (f"⚠ PELIGRO: Windows ve {ls} pero no sabe leerlo. Suele ser un disco CIFRADO con VeraCrypt que tiene letra. "
            "Si Windows dice «Debe formatear el disco», pulsa CANCELAR: formatear lo BORRA TODO. Para que no vuelva a "
            "salir, quítale la letra: botón derecho en Inicio › Administración de discos › botón derecho en ese disco › "
            "«Cambiar la letra y rutas de acceso de unidad…» › Quitar › Sí. Los datos no se tocan y se sigue montando "
            "con VeraCrypt por su ID (la app nunca lo monta por esa letra).")


def particion_de(letra):
    """'\\Device\\HarddiskN\\PartitionP' de una letra (para proponer el origen sin la letra). None si no se puede."""
    if not ES_WINDOWS:
        return None
    from ctypes import wintypes
    k32 = _K32
    h = k32.CreateFileW(f"\\\\.\\{_letra(letra)}:", 0, 3, None, 3, 0, None)
    if not h or h == ctypes.c_void_p(-1).value:
        return None
    try:
        class NUM(ctypes.Structure):
            _fields_ = [("tipo", wintypes.DWORD), ("disco", wintypes.DWORD), ("particion", wintypes.DWORD)]
        n, ret = NUM(), wintypes.DWORD(0)
        if k32.DeviceIoControl(h, 0x2D1080, None, 0, ctypes.byref(n), ctypes.sizeof(n), ctypes.byref(ret), None):
            return f"\\Device\\Harddisk{n.disco}\\Partition{n.particion}"
        return None
    finally:
        k32.CloseHandle(h)


# ---------------- compatibilidad con config de la v2.6 ----------------
def normalizar(v):
    """Acepta la forma vieja ({'nombre','volumen','letra'}) y devuelve la nueva."""
    v = dict(v)
    if not v.get("origen") and v.get("volumen"):
        v["origen"] = v["volumen"]
    v.setdefault("origen", "")
    v["letra"] = _letra(v.get("letra", ""))
    v.setdefault("etiqueta", "")
    return v
