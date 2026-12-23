"""
buscar_vc.py — v2.8: «Buscar volúmenes VeraCrypt» en ESTE PC,
sin que nadie teclee IDs.

  * particiones(): particiones o discos enteros con un sistema de archivos que Windows NO reconoce (lo típico de
    una partición cifrada con VeraCrypt). Se describen por disco (modelo y nº de serie), partición, tamaño y letra
    (si Windows le puso una). Origen para VeraCrypt: \\Device\\HarddiskN\\PartitionP, más una HUELLA (serie del
    disco, desplazamiento y tamaño) para volver a encontrarla aunque cambie el número de disco. No hace falta ser administrador: solo se piden datos del disco, no se lee su contenido.
  * contenedores(): archivos contenedor en los discos y pens enchufados (.hc/.tc, o archivos grandes, múltiplos de
    512 bytes, que por dentro parecen AL AZAR y no tienen la cabecera de ningún formato conocido). Solo se leen
    32 KB del principio. No se mira en la red ni en unidades de Google Drive/OneDrive (se bajarían los archivos), ni
    los archivos «solo en la nube».
  * relocalizar(vol): con la huella, dónde está HOY la partición guardada (o None si no aparece).
"""
import ctypes
import math
import os
import string
import time

ES_WINDOWS = os.name == "nt"
MIN_CONTENEDOR = 1024 * 1024
EXT_SI = (".hc", ".tc", ".vc")
CABECERAS = (b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf", b"Rar!", b"\x1f\x8b", b"\xff\xd8\xff", b"\x89PNG", b"%PDF",
             b"MZ", b"ID3", b"RIFF", b"OggS", b"fLaC", b"BZh", b"\xfd7zXZ", b"\x28\xb5\x2f\xfd", b"SQLite format",
             b"\x1a\x45\xdf\xa3", b"GIF8", b"II*\x00", b"MM\x00*", b"\xd0\xcf\x11\xe0", b"MSCF", b"conectix",
             b"vhdxfile", b"KDMV", b"QFI\xfb", b"\x00\x00\x01\xba", b"ITSF", b"LZIP", b"\x04\x22\x4d\x18")
SALTAR_DIRS = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "recovery",
               "system volume information", "appdata", "$windows.~bt", "$windows.~ws", "msocache", "perflogs",
               "node_modules", ".git", "__pycache__"}

if ES_WINDOWS:
    from ctypes import wintypes as _wt
    _K = ctypes.WinDLL("kernel32", use_last_error=True)
    _K.CreateFileW.restype = _wt.HANDLE
    _K.CreateFileW.argtypes = [_wt.LPCWSTR, _wt.DWORD, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, _wt.DWORD, _wt.HANDLE]
    _K.DeviceIoControl.argtypes = [_wt.HANDLE, _wt.DWORD, ctypes.c_void_p, _wt.DWORD, ctypes.c_void_p, _wt.DWORD,
                                   ctypes.POINTER(_wt.DWORD), ctypes.c_void_p]
    _K.CloseHandle.argtypes = [_wt.HANDLE]
    _K.FindFirstVolumeW.restype = _wt.HANDLE
    _K.FindFirstVolumeW.argtypes = [_wt.LPWSTR, _wt.DWORD]
    _K.FindNextVolumeW.argtypes = [_wt.HANDLE, _wt.LPWSTR, _wt.DWORD]
    _K.FindVolumeClose.argtypes = [_wt.HANDLE]
    _K.GetVolumeInformationW.argtypes = [_wt.LPCWSTR, _wt.LPWSTR, _wt.DWORD, ctypes.POINTER(_wt.DWORD),
                                         ctypes.POINTER(_wt.DWORD), ctypes.POINTER(_wt.DWORD), _wt.LPWSTR, _wt.DWORD]
    _K.GetVolumePathNamesForVolumeNameW.argtypes = [_wt.LPCWSTR, _wt.LPWSTR, _wt.DWORD, ctypes.POINTER(_wt.DWORD)]
    _K.GetDriveTypeW.argtypes = [_wt.LPCWSTR]
    _INVALIDO = ctypes.c_void_p(-1).value


def tam_texto(b):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}".replace(".", ",")
        b /= 1024.0


# ------------------------------------------------------------------ particiones
def _abrir(ruta):
    h = _K.CreateFileW(ruta, 0, 3, None, 3, 0, None)
    return None if (not h or h == _INVALIDO) else h


def _ioctl(h, codigo, entrada=None, tam_salida=4096):
    salida = ctypes.create_string_buffer(tam_salida)
    ret = _wt.DWORD(0)
    pin = ctypes.byref(entrada) if entrada is not None else None
    lin = ctypes.sizeof(entrada) if entrada is not None else 0
    if _K.DeviceIoControl(h, codigo, pin, lin, salida, tam_salida, ctypes.byref(ret), None):
        return salida.raw[:ret.value]
    return None


def _numero(h):
    """(disco, partición) con IOCTL_STORAGE_GET_DEVICE_NUMBER."""
    r = _ioctl(h, 0x2D1080, tam_salida=12)
    if not r or len(r) < 12:
        return None
    import struct
    _tipo, disco, part = struct.unpack("<III", r[:12])
    return disco, part


def _extension(h):
    """(disco, desplazamiento, longitud) con IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS."""
    r = _ioctl(h, 0x560000, tam_salida=256)
    if not r or len(r) < 32:
        return None
    import struct
    n = struct.unpack("<I", r[:4])[0]
    if n < 1:
        return None
    disco, _pad, off, lon = struct.unpack("<IIqq", r[8:32])
    return disco, off, lon


def info_disco(n):
    """{'modelo', 'serie', 'extraible', 'bus'} del disco físico n (sin permisos de administrador)."""
    res = {"modelo": "", "serie": "", "extraible": False, "bus": 0}
    if not ES_WINDOWS:
        return res
    h = _abrir(f"\\\\.\\PhysicalDrive{n}")
    if not h:
        return res
    try:
        import struct
        q = (ctypes.c_uint32 * 3)(0, 0, 0)  # StorageDeviceProperty, PropertyStandardQuery
        r = _ioctl(h, 0x2D1400, q, 1024)
        if not r or len(r) < 32:
            return res

        def cad(off):
            if not off or off >= len(r):
                return ""
            fin = r.find(b"\x00", off)
            return r[off:fin if fin >= 0 else None].decode("ascii", "replace").strip()
        _v, _s, _t, _m, extr, _c, ov, op, _or, os_, bus = struct.unpack("<IIBBBBIIIII", r[:32])
        res.update(modelo=" ".join(x for x in (cad(ov), cad(op)) if x), serie=cad(os_), extraible=bool(extr), bus=bus)
    finally:
        _K.CloseHandle(h)
    return res


def _letras_de(volguid):
    buf = ctypes.create_unicode_buffer(1024)
    n = _wt.DWORD(0)
    if _K.GetVolumePathNamesForVolumeNameW(volguid, buf, 1024, ctypes.byref(n)):
        return [x[:1].upper() for x in buf[:n.value].split("\x00") if len(x) >= 2 and x[1] == ":"]
    return []


def particiones(falsas=None):
    """Lista de particiones SIN sistema de archivos reconocible (posible VeraCrypt).
    'falsas' (pruebas): lista de dicts ya hechos, se devuelve tal cual (filtrando las reconocidas)."""
    if falsas is not None:
        return [dict(p) for p in falsas if not p.get("reconocida")]
    if not ES_WINDOWS:
        return []
    res = []
    buf = ctypes.create_unicode_buffer(260)
    h = _K.FindFirstVolumeW(buf, 260)
    if not h or h == _INVALIDO:
        return res
    viejo = _K.SetErrorMode(1)
    try:
        while True:
            vg = buf.value  # \\?\Volume{...}\
            try:
                p = _mirar_volumen(vg)
                if p:
                    res.append(p)
            except Exception:
                pass
            if not _K.FindNextVolumeW(h, buf, 260):
                break
    finally:
        _K.FindVolumeClose(h)
        _K.SetErrorMode(viejo)
    discos = {}
    for p in res:
        d = discos.setdefault(p["disco"], info_disco(p["disco"]))
        p["modelo"], p["huella"]["serie"] = d["modelo"], d["serie"]
        p["extraible"] = d["extraible"]
        p["nombre"] = (f"Disco {p['disco']}" + (f" ({d['modelo']})" if d["modelo"] else "") +
                       (f", partición {p['particion']}" if p["particion"] else ", disco entero") +
                       (f" — Windows le pone {', '.join(L + ':' for L in p['letras'])}" if p["letras"] else ""))
    return sorted(res, key=lambda p: (p["disco"], p["particion"]))


def _mirar_volumen(vg):
    tipo = _K.GetDriveTypeW(vg)
    if tipo not in (2, 3):  # solo fijos y extraíbles (no CD, no red, no RAM)
        return None
    fs = ctypes.create_unicode_buffer(64)
    if _K.GetVolumeInformationW(vg, None, 0, None, None, None, fs, 64):
        return None  # Windows lo entiende (NTFS, FAT…): no es VeraCrypt
    err = ctypes.get_last_error()
    if err not in (1005, 1785, 87, 0):  # 21 = no hay disco (lector vacío), 5 = acceso denegado: no es candidato
        return None
    h = _abrir(vg.rstrip("\\"))
    if not h:
        return None
    try:
        num = _numero(h)
        ext = _extension(h)
    finally:
        _K.CloseHandle(h)
    if not num or not ext:
        return None
    disco, part = num
    _d, off, lon = ext
    if lon < MIN_CONTENEDOR:
        return None
    return {"tipo": "particion", "origen": f"\\Device\\Harddisk{disco}\\Partition{part}", "disco": disco,
            "particion": part, "tam": lon, "letras": _letras_de(vg), "volumen": vg,
            "huella": {"serie": "", "desplazamiento": off, "tam": lon}}


def relocalizar(vol, falsas=None):
    """Con la huella guardada: el \\Device\\… de HOY de esa partición; None si no aparece; '' si no hay huella."""
    hu = (vol or {}).get("huella") or {}
    if not hu.get("tam"):
        return ""
    for p in particiones(falsas):
        h2 = p.get("huella") or {}
        if h2.get("desplazamiento") == hu.get("desplazamiento") and h2.get("tam") == hu.get("tam") and \
                (not hu.get("serie") or not h2.get("serie") or h2.get("serie") == hu.get("serie")):
            return p["origen"]
    return None


# ------------------------------------------------------------------ contenedores
def _entropia(datos):
    if not datos:
        return 0.0
    cuenta = [0] * 256
    for b in datos:
        cuenta[b] += 1
    n = float(len(datos))
    return -sum(c / n * math.log2(c / n) for c in cuenta if c)


def parece_contenedor(ruta, st=None):
    """(sí/no, motivo). Lee como mucho 32 KB del principio."""
    try:
        st = st or os.stat(ruta)
    except OSError:
        return False, "no se puede leer"
    atr = getattr(st, "st_file_attributes", 0)
    if atr & (0x1000 | 0x40000 | 0x400000):  # OFFLINE / RECALL_ON_OPEN / RECALL_ON_DATA_ACCESS: está en la nube
        return False, "solo en la nube"
    if st.st_size < MIN_CONTENEDOR or st.st_size % 512:
        return False, "tamaño"
    ext = os.path.splitext(ruta)[1].lower()
    if ext in EXT_SI:
        return True, "extensión de VeraCrypt"
    try:
        with open(ruta, "rb") as fh:
            datos = fh.read(32768)
    except OSError:
        return False, "no se puede leer"
    if any(datos.startswith(c) for c in CABECERAS) or datos[4:8] == b"ftyp":
        return False, "formato conocido"
    e = _entropia(datos)
    if e >= 7.97:
        return True, f"por dentro parece al azar ({e:.3f} bits/byte)"
    return False, "no parece cifrado"


def unidades_para_buscar():
    """Letras de discos fijos y extraíbles (no red, no Google Drive/OneDrive, no volúmenes VeraCrypt montados)."""
    res = []
    if not ES_WINDOWS:
        return res
    import veracrypt
    mascara = _K.GetLogicalDrives()
    viejo = _K.SetErrorMode(1)
    try:
        for i in range(26):
            if not mascara & (1 << i):
                continue
            L = string.ascii_uppercase[i]
            if _K.GetDriveTypeW(L + ":\\") not in (2, 3) or veracrypt.es_veracrypt(L):
                continue
            nombre = ctypes.create_unicode_buffer(261)
            fs = ctypes.create_unicode_buffer(64)
            if not _K.GetVolumeInformationW(L + ":\\", nombre, 261, None, None, None, fs, 64):
                continue
            t = (nombre.value + " " + fs.value).lower()
            if "google" in t or "onedrive" in t or "drivefs" in t:
                continue
            res.append(L)
    finally:
        _K.SetErrorMode(viejo)
    return res


def contenedores(raices=None, profundidad=2, tope_seg=20, cancelado=lambda: False):
    """Busca contenedores en 'raices' (por defecto, la raíz de cada disco y pen enchufado) hasta 'profundidad'
    carpetas por debajo. Devuelve lista de dicts {tipo, origen, tam, disco, nombre, motivo}."""
    if raices is None:
        raices = [L + ":\\" for L in unidades_para_buscar()]
    res, fin = [], time.time() + tope_seg
    sistema = (os.environ.get("SystemDrive", "C:")[:1] or "C").upper()
    for raiz in raices:
        pila = [(raiz, 0)]
        while pila and time.time() < fin and not cancelado():
            carpeta, nivel = pila.pop()
            try:
                entradas = list(os.scandir(carpeta))
            except OSError:
                continue
            for e in entradas:
                try:
                    if e.is_dir(follow_symlinks=False):
                        n = e.name.lower()
                        if nivel < profundidad and n not in SALTAR_DIRS and not n.startswith("$"):
                            pila.append((e.path, nivel + 1))
                        continue
                    if not e.is_file(follow_symlinks=False):
                        continue
                    st = e.stat(follow_symlinks=False)
                    if st.st_size < MIN_CONTENEDOR:
                        continue
                    if raiz[:1].upper() == sistema and nivel == 0:
                        continue  # pagefile, hiberfil… de la raíz del sistema
                    ok, motivo = parece_contenedor(e.path, st)
                    if ok:
                        res.append({"tipo": "contenedor", "origen": os.path.abspath(e.path), "tam": st.st_size,
                                    "disco": e.path[:2].upper(), "nombre": e.name, "motivo": motivo})
                except OSError:
                    continue
    return sorted(res, key=lambda c: c["origen"].lower())


def buscar_todo(raices=None, falsas=None, tope_seg=20):
    """Particiones + contenedores, para la lista de «Buscar volúmenes VeraCrypt»."""
    try:
        ps = particiones(falsas)
    except Exception:
        ps = []
    try:
        cs = contenedores(raices, tope_seg=tope_seg)
    except Exception:
        cs = []
    return ps + cs


def describir(c):
    """Texto corto de un candidato para la lista."""
    if c["tipo"] == "particion":
        return c.get("nombre") or c["origen"]
    return c["origen"]
