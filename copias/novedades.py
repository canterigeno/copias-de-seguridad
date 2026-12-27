"""
novedades.py — NOVEDADES DEL NAS → PC.

Si desde el móvil (con la app, cifrado) se mete, cambia, borra o mueve algo DENTRO de la copia de este PC sin encender
el PC, al pulsar «Copia de seguridad» en el PC (ya con el volumen VeraCrypt montado) se mira, ANTES de copiar:

    previa  = lo que había en el NAS tras la última copia buena de ESTE PC (lista local del catálogo, catalogo.Escritor)
    nas     = lo que hay HOY en el NAS en la carpeta de ese trabajo (lsjson descifrado, mismos filtros)
    pc      = lo que hay HOY en el PC (origen del trabajo)

y se clasifica cada ruta (lo que el propio PC dejó a medias en una copia cortada NO cuenta: si el PC ya tiene lo
mismo que el NAS, no es novedad):
    nuevo       está en el NAS y no estaba                               → traer al PC (a su carpeta equivalente)
    cambiado    cambió en el NAS y en el PC sigue como estaba            → PREGUNTAR antes de sustituir; el del PC
                                                                           va a _versiones del NAS (nunca se pierde)
    conflicto   cambió en los dos lados (o borrado en uno y cambiado en el otro) → PREGUNTAR
    borrado     se quitó del NAS y en el PC sigue igual                  → marcado «borrado en el NAS»; PREGUNTAR (nunca
                                                                           se borra solo; si se borra, va a _versiones y a
                                                                           la papelera de Windows)
    movido      desapareció de un sitio y apareció igual (tamaño y fecha) en otro → PROPONER mover en el PC, sin bajar
Lo que se deja «Ahora no» se EXCLUYE de esta copia: el NAS lo conserva tal cual y se vuelve a preguntar la próxima vez.
La copia automática (sin nadie delante) no trae nada: lo excluye todo y avisa con una notificación de Windows.
"""
import datetime
import gzip
import types
import json
import os
import re

import catalogo

TIPOS = ("nuevo", "cambiado", "conflicto", "borrado", "movido")
NOMBRE_TIPO = {"nuevo": "Nuevo en el NAS", "cambiado": "Cambiado en el NAS", "conflicto": "CONFLICTO",
               "borrado": "BORRADO EN EL NAS", "movido": "Movido en el NAS"}
OPCIONES = {
    "nuevo": [("traer", "Traer al PC"),
              ("ahora_no", "Ahora no (se queda solo en el NAS; te lo vuelvo a preguntar)"),
              ("descartar", "No lo quiero (la copia lo quitará del NAS; queda en versiones)")],
    "cambiado": [("sustituir", "Sustituir el del PC (el del PC queda guardado en versiones)"),
                 ("ahora_no", "Ahora no (no se toca ninguno de los dos)"),
                 ("mantener_pc", "Quedarme con el del PC (el del NAS queda en versiones)")],
    "conflicto": [("ahora_no", "Ahora no (no se toca ninguno de los dos)"),
                  ("mantener_pc", "Quedarme con el del PC (el del NAS queda en versiones)"),
                  ("traer_nas", "Quedarme con el del NAS (el del PC queda en versiones)"),
                  ("ambos", "Quedarme con los dos (el del NAS se trae con otro nombre)")],
    "borrado": [("ahora_no", "Ahora no (sigue en el PC y no se vuelve a subir)"),
                ("mantener_pc", "Mantenerlo en el PC (se vuelve a subir al NAS)"),
                ("borrar_pc", "Borrarlo también del PC (queda en versiones y en la papelera)")],
    "movido": [("mover", "Moverlo igual en el PC (sin volver a bajarlo)"),
               ("ahora_no", "Ahora no (no se toca nada)")],
}
DEFECTO = {"nuevo": "traer", "cambiado": "sustituir", "conflicto": "ahora_no", "borrado": "ahora_no", "movido": "mover"}
TOLERANCIA_S = 2.0
_RE_FECHA = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)?$")


# ---------------------------------------------------------------- fechas y comparación
def fecha_local(m):
    """Fecha de rclone (con zona o sin ella, con nanosegundos) → datetime LOCAL sin zona (o None)."""
    if not m:
        return None
    x = _RE_FECHA.match(m.strip())
    if not x:
        try:
            return datetime.datetime.fromisoformat(m[:19])
        except ValueError:
            return None
    base = datetime.datetime.fromisoformat(x.group(1))
    zona = x.group(2)
    if not zona:
        return base   # ya es hora local (como guarda el catálogo: los 19 primeros caracteres)
    if zona == "Z":
        aw = base.replace(tzinfo=datetime.timezone.utc)
    else:
        signo = 1 if zona[0] == "+" else -1
        hh, mm = int(zona[1:3]), int(zona[4:6])
        aw = base.replace(tzinfo=datetime.timezone(signo * datetime.timedelta(hours=hh, minutes=mm)))
    return aw.astimezone().replace(tzinfo=None)


def iguales(a, b):
    """Mismo tamaño y misma fecha (± 2 s)."""
    if not a or not b or int(a.get("t", -1)) != int(b.get("t", -2)):
        return False
    fa, fb = fecha_local(a.get("m")), fecha_local(b.get("m"))
    if fa is None or fb is None:
        return False
    return abs((fa - fb).total_seconds()) <= TOLERANCIA_S


def lista_lsjson(texto):
    """Salida de «rclone lsjson -R --files-only» → {ruta: {"t", "m"}} con la fecha COMPLETA (con zona)."""
    i = texto.find("[")
    lista = json.loads(texto[i:]) if i >= 0 else []
    return {x["Path"]: {"t": int(x.get("Size") or 0), "m": x.get("ModTime") or ""} for x in lista if not x.get("IsDir")}


# ---------------------------------------------------------------- clasificación (pura)
def clasificar(previa, nas, pc):
    """previa/nas/pc: {ruta: {"t", "m"}}. Devuelve la lista de novedades (dicts) ordenada por ruta."""
    res = []
    nuevos, borrados = {}, {}
    for r in sorted(set(nas) | set(previa)):
        n, p, l = nas.get(r), previa.get(r), pc.get(r)
        if n is not None and p is None:
            if l is not None and iguales(l, n):
                continue                      # lo puso el propio PC (p. ej. copia cortada a medias)
            if l is not None:
                res.append({"tipo": "conflicto", "r": r, "nas": n, "pc": l,
                            "detalle": "Nuevo en el NAS y también en el PC, distinto"})
            else:
                nuevos[r] = n
        elif n is not None and p is not None:
            if iguales(n, p):
                continue                      # el NAS no ha cambiado
            if l is not None and iguales(l, n):
                continue
            if l is not None and iguales(l, p):
                res.append({"tipo": "cambiado", "r": r, "nas": n, "pc": l, "prev": p, "detalle": "Cambiado en el NAS"})
            elif l is None:
                res.append({"tipo": "conflicto", "r": r, "nas": n, "pc": None, "prev": p,
                            "detalle": "Cambiado en el NAS y borrado en el PC"})
            else:
                res.append({"tipo": "conflicto", "r": r, "nas": n, "pc": l, "prev": p,
                            "detalle": "Cambiado en los dos lados"})
        elif n is None and p is not None:
            if l is None:
                continue                      # tampoco está en el PC: nada que hacer
            if iguales(l, p):
                borrados[r] = p
            else:
                res.append({"tipo": "conflicto", "r": r, "nas": None, "pc": l, "prev": p,
                            "detalle": "Borrado en el NAS y cambiado en el PC"})
    # movidos: desaparece de un sitio y aparece en otro con el mismo tamaño y fecha (y nombre libre en el PC)
    por_clave = {}
    for r, p in borrados.items():
        if int(p.get("t", 0)) > 0:
            por_clave.setdefault(_clave(p), []).append(r)
    usados = set()
    for r, n in sorted(nuevos.items()):
        cand = [x for x in por_clave.get(_clave(n), []) if x not in usados]
        if int(n.get("t", 0)) > 0 and len(cand) == 1 and len([y for y, m in nuevos.items() if _clave(m) == _clave(n)]) == 1:
            x = cand[0]
            usados.add(x)
            res.append({"tipo": "movido", "r": x, "r2": r, "nas": n, "pc": pc.get(x), "prev": borrados[x],
                        "detalle": f"Movido en el NAS a «{r}»"})
        else:
            res.append({"tipo": "nuevo", "r": r, "nas": n, "pc": None, "detalle": "Nuevo en el NAS"})
    for r, p in borrados.items():
        if r not in usados:
            res.append({"tipo": "borrado", "r": r, "nas": None, "pc": pc.get(r), "prev": p,
                        "detalle": "Borrado en el NAS"})
    for d in res:
        d["decision"] = DEFECTO[d["tipo"]]
    res.sort(key=lambda d: (TIPOS.index(d["tipo"]), d["r"]))
    return res


def _clave(x):
    f = fecha_local(x.get("m"))
    return int(x.get("t", 0)), (f.replace(microsecond=0).isoformat() if f else "")


def resumen(novs):
    n = {t: sum(1 for d in novs if d["tipo"] == t) for t in TIPOS}
    nombres = {"nuevo": "nuevo(s) en el NAS", "cambiado": "cambiado(s) en el NAS", "conflicto": "conflicto(s)",
               "borrado": "borrado(s) en el NAS", "movido": "movido(s) en el NAS"}
    partes = [f"{n[t]} {nombres[t]}" for t in TIPOS if n[t]]
    return ", ".join(partes) if partes else "ninguna"


# ---------------------------------------------------------------- exclusiones para la copia
def escapar_filtro(r):
    return "/" + re.sub(r"([\\*?\[\]{}])", r"\\\1", r)


def exclusiones(novs):
    """Reglas (sin el «- ») para excluir de la copia lo que se deja «Ahora no»."""
    res = []
    for d in novs:
        if d.get("decision") != "ahora_no":
            continue
        res.append(escapar_filtro(d["r"]))
        if d["tipo"] == "movido" and d.get("r2"):
            res.append(escapar_filtro(d["r2"]))
    return res


def conservar(novs):
    """{ruta: entrada de la lista anterior} de lo que se deja «Ahora no» y ya estaba: el catálogo de esta copia lo
    sigue apuntando como estaba (si no, lo daría por borrado y la próxima vez saldría como otra cosa)."""
    return {d["r"]: {k: v for k, v in d["prev"].items() if k in ("t", "m", "h")}
            for d in novs if d.get("decision") == "ahora_no" and d.get("prev")}


def todo_ahora_no(novs):
    for d in novs:
        d["decision"] = "ahora_no"
    return novs


# ---------------------------------------------------------------- leer las tres listas
def ruta_previa(mot, trabajo):
    carpeta = trabajo.get("carpeta_centro", trabajo["nombre"]).strip("/")
    return carpeta, os.path.join(mot.dir_estado, "catalogo", re.sub(r"[^\w.-]+", "_", carpeta) + ".json.gz")


def leer_previa(mot, trabajo):
    _c, p = ruta_previa(mot, trabajo)
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return (json.load(f) or {}).get("archivos")
    except Exception:
        return None


def revisar(mot, trabajo, origen, registro=print):
    """Devuelve la lista de novedades del NAS para ese trabajo (o [] si no hay o no se puede saber)."""
    if trabajo.get("tipo", "copia") not in ("copia",) or not mot.config.get("novedades_nas", True):
        return []
    previa = leer_previa(mot, trabajo)
    if not previa:
        registro("Novedades del NAS: sin lista de la última copia de este PC (se mira desde la próxima).")
        return []
    carpeta, _p = ruta_previa(mot, trabajo)
    filtros = mot._filtros(trabajo)
    try:
        c, out, err = mot.rclone_simple(["lsjson", "-R", "--files-only", "--no-mimetype", f"centro:{carpeta}",
                                         "--filter-from", filtros])
        if c == 3:   # la carpeta aún no existe en el NAS
            return []
        if c != 0:
            registro("AVISO: no pude mirar las novedades del NAS: " + (err.strip().splitlines() or ["?"])[-1][:200])
            return []
        nas = lista_lsjson(out)
        c, out, err = mot.rclone_simple(["lsjson", "-R", "--files-only", "--no-mimetype", origen,
                                         "--filter-from", filtros])
        if c != 0:
            registro("AVISO: no pude listar el PC para las novedades: " + (err.strip().splitlines() or ["?"])[-1][:200])
            return []
        pc = lista_lsjson(out)
    finally:
        try:
            os.unlink(filtros)
        except OSError:
            pass
    # Lo quitado con «Borrar de la copia» después de la última copia no es un borrado hecho en el NAS:
    # se saca de la lista anterior (como hace el catálogo) y esta pasada lo vuelve a copiar.
    _c, ruta_lista = ruta_previa(mot, trabajo)
    with gzip.open(ruta_lista, "rt", encoding="utf-8") as f:
        sello = json.load(f).get("sello", "")
    quitar = catalogo.Escritor._borrados_a_mano_desde(types.SimpleNamespace(m=mot, carpeta=carpeta.strip("/")), sello)
    previa = {r: x for r, x in previa.items() if not any(catalogo.coincide(r, q) for q in quitar)}
    novs = clasificar(previa, nas, pc)
    for d in novs:
        d["trabajo"] = trabajo["nombre"]
        d["carpeta"] = carpeta
    registro(f"Novedades del NAS en «{trabajo['nombre']}»: {resumen(novs)}.")
    return novs


def necesita_escribir(novs):
    """¿Alguna decisión escribe en el PC? (entonces el volumen tiene que estar montado con escritura)."""
    return any(d["decision"] in ("traer", "sustituir", "traer_nas", "ambos", "borrar_pc", "mover") for d in novs)


# ---------------------------------------------------------------- aplicar lo decidido
def _local(origen, r):
    return os.path.join(origen, *r.split("/"))


def nombre_ambos(r, cuando=None):
    cuando = cuando or datetime.date.today()
    carpeta, _, nombre = r.rpartition("/")
    base, punto, ext = nombre.rpartition(".")
    if not punto or not base:
        base, ext, punto = nombre, "", ""
    nuevo = f"{base} (del NAS {cuando:%Y-%m-%d}){punto}{ext}"
    return f"{carpeta}/{nuevo}" if carpeta else nuevo


def a_la_papelera(ruta):
    """Manda un archivo a la papelera de reciclaje de Windows. True si fue bien."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3                     # FO_DELETE
    op.pFrom = os.path.abspath(ruta) + "\0"
    op.fFlags = 0x40 | 0x10 | 0x400 | 0x4   # ALLOWUNDO | NOCONFIRMATION | NOERRORUI | SILENT
    r = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return r == 0 and not op.fAnyOperationsAborted and not os.path.exists(ruta)


def se_puede_escribir(origen):
    try:
        p = os.path.join(origen, f".prueba_escritura_copias_{os.getpid()}")
        with open(p, "wb") as f:
            f.write(b"x")
        os.remove(p)
        return True
    except OSError:
        return False


def aplicar(mot, origen, novs, registro=print):
    """Hace lo decidido. Devuelve (hechos, problemas: [texto]). Lo que falla se pasa a «Ahora no» (se excluye)."""
    sello = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    hechos, problemas = 0, []

    def a_versiones(d, r):
        local = _local(origen, r)
        destino = f"centro:{catalogo.NOMBRE_VERSIONES}/{sello}/{d['carpeta']}/{r}"
        mot._rclone(["copyto", local, destino, "-q"])
        c, out, _e = mot.rclone_simple(["lsjson", destino])
        lst = lista_lsjson(out) if c == 0 else {}
        t = next(iter(lst.values()), {}).get("t")
        if t != os.path.getsize(local):
            raise RuntimeError(f"no se pudo guardar en versiones «{r}»")
        return destino

    def traer(d, r_nas, r_pc):
        local = _local(origen, r_pc)
        os.makedirs(os.path.dirname(local), exist_ok=True)
        mot._rclone(["copyto", f"centro:{d['carpeta']}/{r_nas}", local, "-q"])

    for d in novs:
        dec, r = d.get("decision"), d["r"]
        try:
            if dec == "traer":
                if os.path.exists(_local(origen, r)):
                    raise RuntimeError("ya hay un archivo con ese nombre en el PC (no se sustituye sin preguntar)")
                traer(d, r, r)
                registro(f"  Traído del NAS: {r}")
            elif dec in ("sustituir", "traer_nas"):
                if os.path.exists(_local(origen, r)):
                    v = a_versiones(d, r)
                    registro(f"  El del PC guardado en versiones: {v}")
                traer(d, r, r)
                registro(f"  Sustituido por el del NAS: {r}")
            elif dec == "ambos":
                r2 = nombre_ambos(r)
                if os.path.exists(_local(origen, r2)):
                    raise RuntimeError(f"ya existe «{r2}» en el PC")
                traer(d, r, r2)
                d["r_traido"] = r2
                registro(f"  Traído el del NAS como: {r2}")
            elif dec == "borrar_pc":
                v = a_versiones(d, r)
                registro(f"  Guardado en versiones antes de borrar: {v}")
                local = _local(origen, r)
                if not a_la_papelera(local):
                    os.remove(local)
                    registro(f"  Borrado del PC (no había papelera en esa unidad; queda en versiones): {r}")
                else:
                    registro(f"  Borrado del PC (a la papelera de Windows): {r}")
            elif dec == "mover":
                de, a = _local(origen, r), _local(origen, d["r2"])
                if os.path.exists(a):
                    raise RuntimeError(f"ya hay un archivo en «{d['r2']}»")
                os.makedirs(os.path.dirname(a), exist_ok=True)
                os.rename(de, a)
                registro(f"  Movido en el PC: {r} → {d['r2']}")
            else:
                continue
            hechos += 1
        except Exception as e:
            if getattr(mot, "cancelado", False):
                raise
            problemas.append(f"{r}: {e}")
            registro(f"  NO SE PUDO ({dec}) {r}: {e} — se deja como «Ahora no».")
            d["decision"] = "ahora_no"
    return hechos, problemas
