"""actualizar.py — Botón «Actualizar»: mira la última versión publicada en GitHub y la trae.

No usa cuentas ni claves (el repositorio es público) y no toca la configuración: la instalada la guarda en
%LOCALAPPDATA% y el ZIP portable no lleva config.json.
"""
import hashlib
import json
import os
import re
import urllib.request

REPO = "canterigeno/copias-de-seguridad"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ORIGEN_DESCARGAS = f"https://github.com/{REPO}/releases/download/"
AGENTE = {"User-Agent": "CopiasDeSeguridad"}


def numeros(version):
    n = [int(x) for x in re.findall(r"\d+", version or "")[:3]]
    return tuple(n + [0] * (3 - len(n)))


def elegir(release, actual, instalada):
    """De la respuesta de GitHub: None si no hay nada más nuevo; si lo hay, (versión, nombre, url, sha256)."""
    version = str(release.get("tag_name", "")).lstrip("vV")
    if numeros(version) <= numeros(actual):
        return None
    final = ".exe" if instalada else "-portable.zip"
    for a in release.get("assets") or []:
        nombre, url = a.get("name", ""), a.get("browser_download_url", "")
        huella = a.get("digest") or ""
        if (nombre.endswith(final) and os.path.basename(nombre) == nombre and url.startswith(ORIGEN_DESCARGAS)
                and huella.startswith("sha256:")):
            return version, nombre, url, huella[7:].lower()
    raise RuntimeError(f"La versión {version} está publicada, pero le falta el archivo para este programa.")


def buscar(actual, instalada):
    pide = urllib.request.Request(API, headers=dict(AGENTE, Accept="application/vnd.github+json"))
    with urllib.request.urlopen(pide, timeout=20) as r:
        return elegir(json.load(r), actual, instalada)


def descargar(url, sha256, destino):
    """Baja a destino.parte y solo lo deja con su nombre si la huella coincide."""
    parte = destino + ".parte"
    h = hashlib.sha256()
    with urllib.request.urlopen(urllib.request.Request(url, headers=AGENTE), timeout=60) as r, open(parte, "wb") as f:
        while True:
            trozo = r.read(1 << 20)
            if not trozo:
                break
            h.update(trozo)
            f.write(trozo)
    if h.hexdigest() != sha256:
        os.remove(parte)
        raise RuntimeError("La descarga no coincide con lo publicado. No se ha instalado nada.")
    os.replace(parte, destino)
    return destino
