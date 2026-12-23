"""
conexion.py — Hablar con el TrueNAS ANTES de cifrar nada.

Sirve para el asistente de arranque:
  1) probar dirección + USUARIO + CONTRASEÑA del TrueNAS (los de quien usa el programa, nada fijo);
  2) enseñar el DIRECTORIO del TrueNAS: recursos compartidos a los que ese usuario tiene acceso y sus carpetas;
  3) crear una carpeta nueva donde el usuario elija.

Todo va por el backend «smb» de rclone (no hace falta «net use» ni letra de unidad).
La contraseña solo vive en memoria y se pasa a rclone por variables de entorno del proceso hijo.
"""
import json
import os
import socket
import subprocess

from motor import ofuscar, ruta_rclone, _sin_ventana


class ErrorConexion(Exception):
    pass


def responde(host, puerto=445, espera=4.0):
    try:
        with socket.create_connection((host, puerto), timeout=espera):
            return True
    except OSError:
        return False


def limpiar_direccion(texto):
    """'\\\\192.168.1.50\\copias' o 'smb://nas.local' -> '192.168.1.50' / 'nas.local'."""
    t = (texto or "").strip().replace("smb://", "").replace("/", "\\").strip("\\")
    return t.split("\\")[0]


class ConexionTrueNAS:
    def __init__(self, direcciones, usuario, contrasena, rclone=None, espera=4.0):
        self.direcciones = [limpiar_direccion(d) for d in direcciones if limpiar_direccion(d)]
        self.usuario = (usuario or "").strip()
        self.rclone = rclone or ruta_rclone()
        self._pass = ofuscar(self.rclone, contrasena) if contrasena else ""
        self.espera = espera
        self.host = None

    # ---------------- bajo nivel ----------------
    def _entorno(self):
        env = dict(os.environ)
        env.update({"RCLONE_CONFIG": "NUL" if os.name == "nt" else os.devnull,
                    "RCLONE_CONFIG_NAS_TYPE": "smb", "RCLONE_CONFIG_NAS_HOST": self.host or "",
                    "RCLONE_CONFIG_NAS_USER": self.usuario, "RCLONE_CONFIG_NAS_PASS": self._pass})
        return env

    def _rc(self, *args, tiempo=60):
        r = subprocess.run([self.rclone, *args, "--contimeout", "10s", "--timeout", "30s"], env=self._entorno(),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=tiempo, creationflags=_sin_ventana())
        return r.returncode, (r.stdout or ""), (r.stderr or "")

    @staticmethod
    def _explicar(err):
        e = err.lower()
        if any(k in e for k in ("logon failure", "logon_failure", "logon is invalid", "bad username",
                                "access denied", "access_denied", "account_disabled", "password_expired")):
            return "Usuario o contraseña del TrueNAS incorrectos (o ese usuario no tiene permiso)."
        if "bad network name" in e or "not found" in e:
            return "Ese recurso o carpeta no existe en el TrueNAS."
        if "timeout" in e or "i/o timeout" in e or "connection refused" in e:
            return "El TrueNAS no contesta."
        return err.strip().splitlines()[-1][:200] if err.strip() else "Error desconocido."

    # ---------------- 1) conectar ----------------
    def conectar(self):
        """Elige la primera dirección que responde (casa, luego VPN) y comprueba usuario y contraseña."""
        if not self.usuario:
            raise ErrorConexion("Falta el usuario del TrueNAS.")
        vivas = [d for d in self.direcciones if responde(d, 445, self.espera)]
        if not vivas:
            raise ErrorConexion("No llego al TrueNAS por ninguna dirección: " + ", ".join(self.direcciones))
        self.host = vivas[0]
        codigo, _out, err = self._rc("lsjson", "nas:", "--dirs-only")
        if codigo != 0:
            raise ErrorConexion(self._explicar(err))
        return self.host

    # ---------------- 2) explorar ----------------
    def recursos(self):
        """Recursos compartidos que ve este usuario (solo los que de verdad puede abrir)."""
        codigo, out, err = self._rc("lsjson", "nas:", "--dirs-only")
        if codigo != 0:
            raise ErrorConexion(self._explicar(err))
        nombres = [x["Name"] for x in json.loads(out or "[]") if not x["Name"].endswith("$")]
        accesibles = []
        for n in sorted(nombres, key=str.lower):
            c, _o, _e = self._rc("lsf", f"nas:{n}", "--max-depth", "1", "--dirs-only", tiempo=30)
            if c == 0:
                accesibles.append(n)
        return accesibles

    def carpetas(self, recurso, ruta=""):
        camino = f"nas:{recurso}" + (f"/{ruta.strip('/')}" if ruta.strip("/") else "")
        codigo, out, err = self._rc("lsf", camino, "--dirs-only")
        if codigo != 0:
            raise ErrorConexion(self._explicar(err))
        return sorted((l.strip().rstrip("/") for l in out.splitlines() if l.strip()), key=str.lower)

    def crear_carpeta(self, recurso, ruta):
        ruta = ruta.strip("/")
        if not ruta:
            raise ErrorConexion("Pon un nombre para la carpeta.")
        prohibidos = set('<>:"\\|?*')
        if any(c in prohibidos for c in ruta.split("/")[-1]):
            raise ErrorConexion('El nombre no puede llevar < > : " \\ | ? *')
        codigo, _o, err = self._rc("mkdir", f"nas:{recurso}/{ruta}")
        if codigo != 0:
            raise ErrorConexion(self._explicar(err))
        return ruta

    def espacio(self, recurso):
        """(libre, total) en bytes, o (None, None) si el TrueNAS no lo dice."""
        codigo, out, _e = self._rc("about", f"nas:{recurso}", "--json")
        if codigo != 0:
            return None, None
        try:
            d = json.loads(out)
            return d.get("free"), d.get("total")
        except ValueError:
            return None, None


def texto_tamano(n):
    if n is None:
        return "?"
    for unidad in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidad == "TB":
            return f"{n:,.1f} {unidad}".replace(",", "X").replace(".", ",").replace("X", ".")
        n /= 1024.0
