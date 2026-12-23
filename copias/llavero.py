"""
llavero.py — Dónde se guarda la contraseña de VeraCrypt.


  (a) La contraseña de VeraCrypt se guarda EN EL TRUENAS, en la carpeta de copias de este equipo
      (_llavero/veracrypt_<equipo>.bin), cifrada con una llave al azar (AES-256-GCM). Además viaja por dentro del
      cifrado de las copias, como todo lo demás: en el TrueNAS no se ve ni su nombre.
  (b) La LLAVE se queda en este PC, en la carpeta de datos de la app, pero no en claro: protegida por Windows con tu
      usuario (DPAPI). Copiar ese archivo a otro equipo u otro usuario no sirve.
  (c) La llave NUNCA se copia (está excluida de todas las copias: ver EXCLUSIONES_BASICAS en motor.py), así que ni el
      TrueNAS ni su réplica tienen las dos mitades.
  (d) Sin conexión con el TrueNAS, o si se pierde la llave (Windows reinstalado, otro PC), la app pide la contraseña
      a mano; al guardarla otra vez se hacen llave y archivo nuevos. No es una copia de seguridad de la contraseña.
  (e) Lo que las versiones 2.7 y 2.8 guardaban en el PC (veracrypt.bin) se pasa a este esquema y se borra del PC
      (lo hace app.py en cuanto hay conexión).

Lo que NO cambia: los volúmenes VeraCrypt y las copias se cifran igual que antes. Sin este PC basta con saberse las
contraseñas de siempre (la de VeraCrypt, la del TrueNAS y la de cifrado): la llave solo sirve para que ESTE equipo no
pregunte.
"""
import base64
import json
import os
import subprocess
import tempfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import automatico
import boveda
import conexion

CARPETA = "_llavero"
ARCHIVO_LLAVE = "llave_veracrypt.bin"   # ojo: este nombre está en las exclusiones de motor.py
_AAD = b"copias-e129-veracrypt-v1"


class SinConexion(Exception):
    """No se llega al TrueNAS ahora (fuera de casa sin VPN, apagado…)."""


class NoEsta(Exception):
    """No hay contraseña guardada (falta la llave de este PC o el archivo del TrueNAS)."""


def _proteger(datos):
    return automatico._dpapi(datos, True)


def _desproteger(datos):
    return automatico._dpapi(datos, False)


def ruta_llave():
    return os.path.join(boveda.carpeta_datos(), ARCHIVO_LLAVE)


def hay_llave():
    return os.path.isfile(ruta_llave())


def borrar_llave():
    try:
        os.remove(ruta_llave())
    except FileNotFoundError:
        pass


def _equipo():
    n = os.environ.get("COMPUTERNAME") or "equipo"
    return "".join(c for c in n if c.isalnum() or c in "-_") or "equipo"


def remoto():
    return f"centro:{CARPETA}/veracrypt_{_equipo()}.bin"


def _conectar(motor):
    """Deja el motor conectado al TrueNAS, sin esperas largas si no está a mano."""
    if motor is None:
        raise SinConexion("la app no está abierta del todo")
    if getattr(motor, "ruta_centro", None) and getattr(motor, "crudo", None):
        return
    c = motor.config.get("centro") or {}
    dirs = c.get("direcciones") or []
    if c.get("recurso") and dirs and not any(conexion.responde(d, 445, 2.0) for d in dirs):
        raise SinConexion("no llego al TrueNAS por " + " ni por ".join(dirs))
    try:
        motor.conectar()
    except ConnectionError as e:
        raise SinConexion(str(e))


def _rc(motor, args, tiempo=90):
    """rclone corto y callado (no usa motor.proceso: no molesta a una copia en marcha)."""
    if getattr(motor, "_clave_ofuscada", None) is None:
        raise RuntimeError("Programa bloqueado: vuelve a abrirlo con la contraseña.")
    try:
        r = subprocess.run([motor.rclone] + args + ["--contimeout", "8s", "--timeout", "20s", "--retries", "1",
                                                    "--low-level-retries", "2"],
                           env=motor._entorno(), capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=tiempo, creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        raise SinConexion("el TrueNAS no contesta")
    return r.returncode, r.stdout or "", r.stderr or ""


def _ultimo(err):
    lineas = [l for l in (err or "").strip().splitlines() if l.strip()]
    return lineas[-1][:200] if lineas else "error desconocido"


def guardar(motor, clave):
    """Guarda la contraseña de VeraCrypt: archivo cifrado al TrueNAS (y releído para comprobar) y llave nueva al PC."""
    if not clave:
        raise ValueError("contraseña vacía")
    _conectar(motor)
    llave, nonce = os.urandom(32), os.urandom(12)
    cifrado = AESGCM(llave).encrypt(nonce, clave.encode("utf-8"), _AAD)
    texto = json.dumps({"v": 1, "equipo": _equipo(), "n": base64.b64encode(nonce).decode("ascii"),
                        "c": base64.b64encode(cifrado).decode("ascii")})
    d = tempfile.mkdtemp(prefix="copias_llv_")
    try:
        p = os.path.join(d, "v.bin")
        with open(p, "w", encoding="ascii") as fh:
            fh.write(texto)
        codigo, _o, err = _rc(motor, ["copyto", p, remoto(), "-q"])
        if codigo != 0:
            raise RuntimeError("no pude escribirla en el TrueNAS: " + _ultimo(err))
    finally:
        try:
            os.remove(os.path.join(d, "v.bin"))
            os.rmdir(d)
        except OSError:
            pass
    codigo, out, err = _rc(motor, ["cat", remoto()])
    if codigo != 0 or out.strip() != texto:
        raise RuntimeError("al releerla del TrueNAS no coincide: " + (_ultimo(err) if codigo else "contenido distinto"))
    # solo ahora la llave nueva sustituye a la anterior (si algo falló antes, lo que había sigue valiendo)
    protegida = _proteger(llave)
    tmp = ruta_llave() + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(protegida)
    os.replace(tmp, ruta_llave())
    return True


def leer(motor):
    """La contraseña de VeraCrypt guardada. Lanza NoEsta, SinConexion o RuntimeError (con el motivo)."""
    if not hay_llave():
        raise NoEsta("este equipo no tiene llave guardada")
    try:
        with open(ruta_llave(), "rb") as fh:
            llave = _desproteger(fh.read())
    except Exception as e:
        raise NoEsta(f"Windows no deja abrir la llave de este equipo ({e})")
    _conectar(motor)
    codigo, out, err = _rc(motor, ["cat", remoto()], tiempo=40)   # corto: a veces se llama desde la interfaz
    if codigo != 0:
        bajo = (err or "").lower()
        if codigo in (3, 4) or "not found" in bajo or "no such file" in bajo or "cannot find" in bajo:
            raise NoEsta("el archivo cifrado ya no está en el TrueNAS")
        raise RuntimeError("no pude leerla del TrueNAS: " + _ultimo(err))
    try:
        j = json.loads(out)
        return AESGCM(llave).decrypt(base64.b64decode(j["n"]), base64.b64decode(j["c"]), _AAD).decode("utf-8")
    except Exception:
        raise NoEsta("la llave de este equipo no abre el archivo del TrueNAS (¿se guardó desde otra instalación?)")


def borrar(motor):
    """Olvida la contraseña: borra el archivo del TrueNAS (si se llega) y la llave del PC. Devuelve avisos."""
    avisos = []
    try:
        _conectar(motor)
        codigo, _o, err = _rc(motor, ["deletefile", remoto(), "-q"])
        bajo = (err or "").lower()
        if codigo != 0 and not (codigo in (3, 4) or "not found" in bajo or "no such file" in bajo):
            avisos.append("El archivo cifrado del TrueNAS no se pudo borrar (" + _ultimo(err) + "); sin la llave de este "
                          "equipo no sirve de nada.")
    except SinConexion:
        avisos.append("Sin conexión con el TrueNAS: allí queda el archivo cifrado, que sin la llave de este equipo (ya "
                      "borrada) no sirve de nada. Se sustituye la próxima vez que la guardes.")
    except Exception as e:
        avisos.append(f"El archivo cifrado del TrueNAS no se pudo borrar ({e}); sin la llave de este equipo no sirve de nada.")
    borrar_llave()
    return avisos
