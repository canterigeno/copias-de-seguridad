"""
boveda.py — La «bóveda»: un archivo cifrado con la contraseña maestra donde se guardan
las contraseñas de los volúmenes VeraCrypt (E:, el pen…) si son distintas de la maestra.

  * Clave = scrypt(contraseña maestra, sal aleatoria)  ->  AES-256-GCM.
  * Si la contraseña maestra es incorrecta, no se puede abrir (y se avisa).
  * El archivo vive en %LOCALAPPDATA%\\CopiasRafael\\boveda.bin. Sin la maestra no sirve de nada.
  * Nada de esto se guarda nunca en claro en disco.
"""
import json
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

VERSION = 1


def _clave(contrasena, sal):
    return Scrypt(salt=sal, length=32, n=2 ** 15, r=8, p=1).derive(contrasena.encode("utf-8"))


class ContrasenaIncorrecta(Exception):
    pass


def carpeta_datos():
    """v2.1: %LOCALAPPDATA%\\CopiasSeguridad (genérica, para repartir). Si ya existe la de la v2.0 se sigue usando esa, para no perder la bóveda ni el estado."""
    raiz = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    vieja = os.path.join(raiz, "CopiasRafael")
    base = vieja if os.path.isdir(vieja) else os.path.join(raiz, "CopiasSeguridad")
    os.makedirs(base, exist_ok=True)
    return base


def ruta_por_defecto():
    return os.path.join(carpeta_datos(), "boveda.bin")


def existe(ruta=None):
    return os.path.isfile(ruta or ruta_por_defecto())


def crear(contrasena, ruta=None, datos=None):
    guardar(contrasena, datos or {"volumenes": {}}, ruta)


def abrir(contrasena, ruta=None):
    ruta = ruta or ruta_por_defecto()
    with open(ruta, "rb") as fh:
        bruto = fh.read()
    if len(bruto) < 1 + 16 + 12 + 16 or bruto[0] != VERSION:
        raise ValueError("La bóveda está dañada o es de otra versión.")
    sal, nonce, cifrado = bruto[1:17], bruto[17:29], bruto[29:]
    try:
        claro = AESGCM(_clave(contrasena, sal)).decrypt(nonce, cifrado, b"copias-e129")
    except Exception:
        raise ContrasenaIncorrecta("Contraseña maestra incorrecta.")
    return json.loads(claro.decode("utf-8"))


def guardar(contrasena, datos, ruta=None):
    ruta = ruta or ruta_por_defecto()
    sal, nonce = os.urandom(16), os.urandom(12)
    cifrado = AESGCM(_clave(contrasena, sal)).encrypt(
        nonce, json.dumps(datos, ensure_ascii=False).encode("utf-8"), b"copias-e129")
    tmp = ruta + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(bytes([VERSION]) + sal + nonce + cifrado)
    os.replace(tmp, ruta)


def contrasena_volumen(boveda, nombre, maestra):
    """La contraseña de un volumen: la de la bóveda si existe; si no, la propia maestra."""
    return (boveda or {}).get("volumenes", {}).get(nombre) or maestra
