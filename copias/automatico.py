"""
automatico.py — Copia AUTOMÁTICA sin tocar nada (v2.13: cada cuánto, a elegir; ver periodo.py).

Para copiar sin que nadie escriba la contraseña maestra, hay que guardarla en el PC. Se guarda
PROTEGIDA POR WINDOWS (DPAPI, «CryptProtectData»): solo la puede abrir ESTE usuario de Windows en
ESTE PC; copiada a otro PC o a otro usuario no sirve. Es lo mismo que usan Chrome o Edge para sus
contraseñas. Es OPCIONAL: si no se activa, la maestra sigue sin tocar nunca el disco.

La tarea de Windows se crea con schtasks + XML: cada día a la hora elegida y, si el PC estaba apagado,
en cuanto se encienda; solo con red y (en portátiles) enchufado.
"""
import ctypes
import os
import subprocess
import tempfile
from ctypes import wintypes

import boveda

NOMBRE_TAREA = "Copias de seguridad (automática)"


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(datos):
    buf = ctypes.create_string_buffer(datos, len(datos))
    return _BLOB(len(datos), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(datos, proteger):
    entrada, _buf = _blob(datos)
    salida = _BLOB()
    entropia, _b2 = _blob(b"copias-e129-auto")
    f = ctypes.windll.crypt32.CryptProtectData if proteger else ctypes.windll.crypt32.CryptUnprotectData
    if proteger:
        ok = f(ctypes.byref(entrada), "Copias de seguridad", ctypes.byref(entropia), None, None, 0x1, ctypes.byref(salida))
    else:
        ok = f(ctypes.byref(entrada), None, ctypes.byref(entropia), None, None, 0x1, ctypes.byref(salida))
    if not ok:
        raise OSError("Windows no ha podido " + ("proteger" if proteger else "abrir") + " la contraseña guardada.")
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(salida.pbData)


def ruta_guardada():
    return os.path.join(boveda.carpeta_datos(), "automatica.bin")


def activa():
    return os.path.isfile(ruta_guardada())


def guardar_maestra(maestra):
    datos = _dpapi(maestra.encode("utf-8"), True)
    tmp = ruta_guardada() + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(datos)
    os.replace(tmp, ruta_guardada())


def leer_maestra():
    with open(ruta_guardada(), "rb") as fh:
        return _dpapi(fh.read(), False).decode("utf-8")


def olvidar_maestra():
    try:
        os.remove(ruta_guardada())
    except FileNotFoundError:
        pass


# ---- v2.2: «Recordar la contraseña de cifrado» en este equipo ----
# Igual que el Keystore del móvil: protegida por Windows (DPAPI), solo este usuario en este PC. Es distinta de
# la de la copia automática (automatica.bin) para que «olvidarla» no apague la automática sin avisar.
def ruta_recordada():
    return os.path.join(boveda.carpeta_datos(), "recordada.bin")


def recordada():
    return os.path.isfile(ruta_recordada())


def recordar_maestra(maestra):
    datos = _dpapi(maestra.encode("utf-8"), True)
    tmp = ruta_recordada() + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(datos)
    os.replace(tmp, ruta_recordada())


def leer_recordada():
    """La contraseña recordada (o la de la automática, que también está protegida por Windows), o None."""
    for r in (ruta_recordada(), ruta_guardada()):
        if os.path.isfile(r):
            try:
                with open(r, "rb") as fh:
                    return _dpapi(fh.read(), False).decode("utf-8")
            except OSError:
                continue
    return None


def olvidar_recordada():
    try:
        os.remove(ruta_recordada())
    except FileNotFoundError:
        pass


# ---- v2.7: contraseña de VeraCrypt (UNA para todos los volúmenes), protegida por Windows ----
# Opcional: si no se guarda, VeraCrypt la pide en su propia ventana cada vez (y la copia automática de esos
# volúmenes avisa en vez de copiar). Nunca va a ningún documento ni registro.
def ruta_veracrypt():
    return os.path.join(boveda.carpeta_datos(), "veracrypt.bin")


def veracrypt_guardada():
    return os.path.isfile(ruta_veracrypt())


def guardar_veracrypt(clave):
    datos = _dpapi(clave.encode("utf-8"), True)
    tmp = ruta_veracrypt() + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(datos)
    os.replace(tmp, ruta_veracrypt())


def leer_veracrypt():
    if not veracrypt_guardada():
        return None
    try:
        with open(ruta_veracrypt(), "rb") as fh:
            return _dpapi(fh.read(), False).decode("utf-8")
    except OSError:
        return None


def olvidar_veracrypt():
    try:
        os.remove(ruta_veracrypt())
    except FileNotFoundError:
        pass


def xml_tarea(orden, argumentos, hora="13:00", periodo=None):
    """XML de la tarea: según el periodo elegido (v2.13; sin periodo, diaria a «hora») + «en cuanto se pueda» si se
    saltó; solo con red; no con batería."""
    import periodo as _periodo
    disparador = _periodo.xml_disparador(_periodo.normalizar(periodo, hora))
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Copia automática al TrueNAS (Copias de seguridad)</Description></RegistrationInfo>
  <Triggers>
    {disparador}
  </Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT12H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{esc(orden)}</Command><Arguments>{esc(argumentos)}</Arguments></Exec></Actions>
</Task>
"""


def orden_programa():
    """(programa, argumentos) para lanzar este mismo programa en modo automático."""
    import sys
    if getattr(sys, "frozen", False):
        return sys.executable, "--automatico"
    app = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return pyw, f'"{app}" --automatico'


def programar(hora="13:00", ejecutar=subprocess.run, periodo=None, nombre_windows=NOMBRE_TAREA, tarea=None):
    """Sin «tarea»: la copia automática. v2.18: con «tarea», la primera de una cadena (lanza --tarea «nombre»)."""
    prog, args = orden_programa()
    if tarea:
        args = args.replace("--automatico", f'--tarea "{tarea}"')
    f = tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16")
    f.write(xml_tarea(prog, args, hora, periodo))
    f.close()
    try:
        r = ejecutar(["schtasks", "/create", "/f", "/tn", nombre_windows, "/xml", f.name],
                     capture_output=True, text=True, creationflags=0x08000000)
        if getattr(r, "returncode", 0) != 0:
            raise OSError("Windows no dejó crear la tarea: " + (getattr(r, "stderr", "") or "").strip()[:200])
    finally:
        os.unlink(f.name)


def programa_de_la_tarea(ejecutar=subprocess.run):
    """v2.14: ruta del .exe al que apunta la tarea de la copia automática, o None si no hay tarea.
    (Sirve para que la versión instalada encuentre la portable de antes y para reapuntar la tarea.)"""
    import html
    import re
    r = ejecutar(["schtasks", "/query", "/tn", NOMBRE_TAREA, "/xml"], capture_output=True,
                 creationflags=0x08000000)
    if getattr(r, "returncode", 1) != 0:
        return None
    crudo = r.stdout or b""
    if isinstance(crudo, str):
        texto = crudo
    elif crudo[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00<" in crudo[:64]:
        texto = crudo.decode("utf-16", "replace")
    else:
        texto = crudo.decode("mbcs" if os.name == "nt" else "utf-8", "replace")
    m = re.search(r"<Command>(.*?)</Command>", texto, re.S)
    if not m:
        return None
    return html.unescape(m.group(1)).strip().strip('"') or None


def desprogramar(ejecutar=subprocess.run, nombre_windows=NOMBRE_TAREA):
    ejecutar(["schtasks", "/delete", "/f", "/tn", nombre_windows], capture_output=True, text=True,
             creationflags=0x08000000)
