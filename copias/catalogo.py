"""
catalogo.py — CATÁLOGO COMÚN CIFRADO.

Cada copia deja, DENTRO de la carpeta cifrada de su aparato (el «centro»), una lista de lo que hay y de lo que cambió:
    _catalogo/aparato.json                         nombre visible, tipo (pc/móvil), modelo, última pasada OK
    _catalogo/<carpeta del trabajo>/foto_<sello>.jsonl.gz     foto COMPLETA (la 1.ª vez y luego cada 30 pasadas)
    _catalogo/<carpeta del trabajo>/cambios_<sello>.jsonl.gz  lo añadido / cambiado / borrado en ESA pasada
Líneas de la foto:    {"r": ruta, "t": tamaño, "m": fecha ISO, "h": sha1 (si se calculó)}
Líneas de cambios:    lo mismo + "e": "a"|"c"|"b" (añadido/cambiado/borrado) y "v": sello de _versiones donde quedó
                      lo ANTERIOR (en «c» y «b»). El <sello> es el mismo de _versiones/<sello>/… de esa pasada.
Todo va cifrado igual que la copia (rclone crypt, misma contraseña): el TrueNAS no ve ni nombres ni contenido.
El móvil (v0.6) escribe y lee EXACTAMENTE el mismo formato (gzip + una línea JSON por archivo, UTF-8).

Se sube solo si la copia terminó Y se verificó. Lo lee cualquier aparato con la contraseña de cifrado: buscador por
nombre en todos los aparatos, «últimos añadidos» y «últimos borrados/cambiados» (y, en la parte 2, la barra de tiempo).
"""
import datetime
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile

CARPETA = "_catalogo"
NOMBRE_VERSIONES = "_versiones"      # igual que motor.NOMBRE_VERSIONES (el móvil usa el mismo nombre)
FOTO_CADA = 30                       # una foto completa cada 30 pasadas
MAX_HASH_MB = 2048                   # por pasada: sha1 solo de nuevos/cambiados y hasta este total
RE_FICHERO = re.compile(r"^(?:(.*)/)?(foto|cambios)_(\d{4}-\d\d-\d\d_\d{6})\.jsonl\.gz$")
# v2.6 (parte 3): _catalogo/eliminado_<sello>.jsonl.gz en la RAÍZ del catálogo (las apps viejas no lo leen y no les
# estorba). Líneas: {"tipo": "manual", "trabajo": carpeta, "r": ruta, "dir": bool, "fecha": ISO}  («Borrar de la copia»)
#                   {"tipo": "caducado", "v": sello de _versiones, "fecha": ISO}            (plazo de versiones elegido)
#                   {"tipo": "fusionado", "v": sello quitado, "a": sello donde se juntó, "fecha": ISO}   (v2.16, escalonado)
RE_ELIMINADO = re.compile(r"^eliminado_(\d{4}-\d\d-\d\d_\d{6})\.jsonl\.gz$")


def coincide(r, ruta):
    """¿La ruta «r» es «ruta» o está dentro de la carpeta «ruta»?"""
    ruta = ruta.strip("/")
    return r == ruta or r.startswith(ruta + "/")


# ---------------------------------------------------------------- formato
def a_gz(lineas):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as g:
        for d in lineas:
            g.write((json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    return buf.getvalue()


def de_gz(datos):
    res = []
    for l in gzip.decompress(datos).decode("utf-8").splitlines():
        l = l.strip()
        if l:
            res.append(json.loads(l))
    return res


def fecha_de_sello(sello):
    return datetime.datetime.strptime(sello, "%Y-%m-%d_%H%M%S")


def _m(x):
    """Fecha de rclone lsjson → ISO a segundos (los nanosegundos y la zona sobran para comparar)."""
    return (x or "")[:19]


# ---------------------------------------------------------------- cálculo de una pasada
def leer_origen(lsjson_texto):
    """Salida de «rclone lsjson -R --files-only» → {ruta: {"t":…, "m":…}}."""
    i = lsjson_texto.find("[")
    lista = json.loads(lsjson_texto[i:]) if i >= 0 else []
    return {x["Path"]: {"t": int(x.get("Size") or 0), "m": _m(x.get("ModTime"))} for x in lista if not x.get("IsDir")}


def sha1_archivo(ruta):
    h = hashlib.sha1()
    with open(ruta, "rb") as f:
        for trozo in iter(lambda: f.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def comparar(previa, actual, sello):
    """previa/actual: {ruta: {"t","m",["h"]}} → lista de cambios (sin hash todavía)."""
    cambios = []
    for r, x in actual.items():
        p = previa.get(r)
        if p is None:
            cambios.append({"r": r, "t": x["t"], "m": x["m"], "e": "a"})
        elif p["t"] != x["t"] or p["m"] != x["m"]:
            cambios.append({"r": r, "t": x["t"], "m": x["m"], "e": "c", "v": sello})
    for r, p in previa.items():
        if r not in actual:
            d = {"r": r, "t": p["t"], "m": p["m"], "e": "b", "v": sello}
            if p.get("h"):
                d["h"] = p["h"]
            cambios.append(d)
    cambios.sort(key=lambda d: d["r"])
    return cambios


def poner_hashes(cambios, actual, origen, max_mb=MAX_HASH_MB, previa=None):
    """sha1 de lo añadido/cambiado (hasta max_mb por pasada); lo que no cambia conserva el hash anterior."""
    previa = previa or {}
    for r, x in actual.items():
        if r in previa and previa[r].get("h") and previa[r]["t"] == x["t"] and previa[r]["m"] == x["m"]:
            x["h"] = previa[r]["h"]
    resto = max_mb * 1024 * 1024
    for d in cambios:
        if d["e"] == "b" or d["t"] > resto:
            continue
        try:
            h = sha1_archivo(os.path.join(origen, d["r"].replace("/", os.sep)))
        except OSError:
            continue
        resto -= d["t"]
        d["h"] = h
        actual[d["r"]]["h"] = h


# ---------------------------------------------------------------- reconstruir el estado
def estado_desde(foto, lista_cambios, hasta=None):
    """foto: (sello, líneas) o None; lista_cambios: [(sello, líneas)] ordenada. Aplica los cambios POSTERIORES a la
    foto y hasta «hasta» (sello incluido). Devuelve {ruta: dict}."""
    estado, base = {}, ""
    if foto:
        base = foto[0]
        estado = {d["r"]: dict({k: d[k] for k in ("t", "m", "h") if k in d}, _s=base) for d in foto[1]}
    for sello, lineas in lista_cambios:
        if sello <= base or (hasta and sello > hasta):
            continue
        for d in lineas:
            if d["e"] == "b":
                estado.pop(d["r"], None)
            else:
                estado[d["r"]] = dict({k: d[k] for k in ("t", "m", "h") if k in d}, _s=sello)
    return estado   # «_s» = pasada en que se escribió ese contenido (para «Borrar de la copia»)


class Lector:
    """Lee el catálogo de UN aparato. «rc(args) -> (código, salida, error)» habla con un remoto crypt «X:» cuya raíz es
    la carpeta cifrada del aparato. Cachea los .gz en «cache» (solo baja lo nuevo)."""

    def __init__(self, rc, remoto, cache, nombre=""):
        self.rc, self.remoto, self.cache, self.nombre = rc, remoto.rstrip(":/") + ":", cache, nombre
        self.trabajos = {}      # carpeta -> {"fotos": [sello], "cambios": [sello]}
        self.aparato = {}

    def actualizar(self):
        os.makedirs(self.cache, exist_ok=True)
        c, out, err = self.rc(["copy", self.remoto + CARPETA, self.cache])
        if c not in (0, 3):
            raise RuntimeError("No pude bajar el catálogo: " + (err.strip().splitlines() or ["?"])[-1][:200])
        self.trabajos = {}
        self.manuales, self.caducadas = [], set()   # v2.6
        self.fusionadas, self._tocado = {}, {}      # v2.16
        for raiz, _d, fs in os.walk(self.cache):
            for f in fs:
                rel = os.path.relpath(os.path.join(raiz, f), self.cache).replace("\\", "/")
                if rel == "aparato.json":
                    try:
                        self.aparato = json.load(open(os.path.join(raiz, f), encoding="utf-8"))
                    except Exception:
                        self.aparato = {}
                    continue
                me = RE_ELIMINADO.match(rel)
                if me:
                    try:
                        lineas = de_gz(open(os.path.join(raiz, f), "rb").read())
                    except Exception:
                        lineas = []
                    for d in lineas:
                        if d.get("tipo") == "manual" and d.get("r"):
                            self.manuales.append((me.group(1), (d.get("trabajo") or "").strip("/"), d["r"].strip("/")))
                        elif d.get("tipo") == "caducado" and d.get("v"):
                            self.caducadas.add(d["v"])
                        elif d.get("tipo") == "fusionado" and d.get("v") and d.get("a"):
                            self.fusionadas[d["v"]] = d["a"]
                    continue
                m = RE_FICHERO.match(rel)
                if m:
                    t = self.trabajos.setdefault(m.group(1) or "", {"fotos": [], "cambios": []})
                    t["fotos" if m.group(2) == "foto" else "cambios"].append(m.group(3))
        self.caducadas -= set(self.fusionadas)      # las fusionadas se resuelven con «donde_esta_version»
        for t in self.trabajos.values():
            t["fotos"].sort()
            t["cambios"].sort()
        return self

    def _leer(self, trabajo, tipo, sello):
        p = os.path.join(self.cache, *([x for x in trabajo.split("/") if x] + [f"{tipo}_{sello}.jsonl.gz"]))
        with open(p, "rb") as f:
            return de_gz(f.read())

    def pasadas(self, trabajo):
        t = self.trabajos.get(trabajo) or {"fotos": [], "cambios": []}
        return sorted(set(t["fotos"]) | set(t["cambios"]))

    def borrado_a_mano(self, trabajo, r, sello):
        """v2.6: ¿«r» (escrito en la pasada «sello») se quitó después con «Borrar de la copia»? Lo que se volvió a
        copiar DESPUÉS del borrado (seguía en el aparato) no cuenta como borrado."""
        for s_e, t, ruta in getattr(self, "manuales", ()):
            if t == trabajo and sello <= s_e and coincide(r, ruta):
                return True
        return False

    def estado(self, trabajo, hasta=None, con_sello=False):
        t = self.trabajos.get(trabajo)
        if not t:
            return {}
        fotos = [s for s in t["fotos"] if not hasta or s <= hasta]
        foto = (fotos[-1], self._leer(trabajo, "foto", fotos[-1])) if fotos else None
        base = foto[0] if foto else ""
        cambios = [(s, self._leer(trabajo, "cambios", s)) for s in t["cambios"]
                   if s > base and (not hasta or s <= hasta)]
        est = estado_desde(foto, cambios, hasta)
        if getattr(self, "manuales", None):
            est = {r: x for r, x in est.items() if not self.borrado_a_mano(trabajo, r, x.get("_s", ""))}
        if not con_sello:
            for x in est.values():
                x.pop("_s", None)
        return est

    def donde_esta_version(self, trabajo, r, v):
        """v2.16: en qué _versiones/<sello> está HOY lo que la pasada «v» guardó de «r», o None si ya no existe. Al
        juntar varias pasadas en una, de cada archivo se queda solo lo de la más antigua."""
        fus = getattr(self, "fusionadas", {})

        def raiz(s):
            vistos = set()
            while s in fus and s not in vistos:
                vistos.add(s)
                s = fus[s]
            return s
        if v in getattr(self, "caducadas", ()):
            return None
        if v not in fus:
            return v
        fin = raiz(v)
        for s in (self.trabajos.get(trabajo) or {"cambios": []})["cambios"]:
            if s < v and (s == fin or (s in fus and raiz(s) == fin)):
                if (trabajo, s) not in self._tocado:
                    self._tocado[(trabajo, s)] = {d["r"] for d in self._leer(trabajo, "cambios", s) if d.get("e") in "cb"}
                if r in self._tocado[(trabajo, s)]:
                    return None
        return None if fin in self.caducadas else fin

    def ubicaciones(self, trabajo, hasta):
        """v2.5 BARRA DE TIEMPO: el aparato tal como estaba en la pasada «hasta» y DÓNDE está hoy cada archivo con
        el contenido de ese día. Si después de «hasta» el archivo se cambió o se borró, la copia movió esa versión a
        _versiones/<v>/<trabajo>/<ruta> en la PRIMERA pasada que lo tocó; si no, sigue en la copia actual.
        Devuelve {ruta: dict(t, m, h, donde, version)} con «donde» relativo a la carpeta cifrada del aparato."""
        est = self.estado(trabajo, hasta)
        t = self.trabajos.get(trabajo) or {"cambios": []}
        res = {r: dict(x, donde=f"{trabajo}/{r}", version="") for r, x in est.items()}
        pendientes, perdidos = set(res), []
        for s in t["cambios"]:
            if s <= hasta or not pendientes:
                continue
            for d in self._leer(trabajo, "cambios", s):
                r = d["r"]
                if r in pendientes and d.get("e") in ("c", "b"):
                    v0 = d.get("v") or s
                    v = self.donde_esta_version(trabajo, r, v0)
                    if v is None:
                        perdidos.append(r)
                        v = v0
                    res[r]["donde"] = f"{NOMBRE_VERSIONES}/{v}/{trabajo}/{r}"
                    res[r]["version"] = v
                    pendientes.discard(r)
        # v2.6: si esa versión ya caducó (plazo de versiones elegido en Ajustes), ese contenido ya no existe
        self.ultimos_caducados = perdidos
        for r in self.ultimos_caducados:
            del res[r]
        return res

    def eventos(self, trabajo):
        t = self.trabajos.get(trabajo) or {"cambios": []}
        for s in t["cambios"]:
            for d in self._leer(trabajo, "cambios", s):
                if getattr(self, "manuales", None) and self.borrado_a_mano(trabajo, d["r"], s):
                    continue   # v2.6: borrado a mano de la copia → fuera también del historial
                if d.get("v") and d["v"] in getattr(self, "fusionadas", {}):
                    v = self.donde_esta_version(trabajo, d["r"], d["v"])
                    d = dict(d, v=v or d["v"], perdida=v is None)
                yield s, d


def buscar(lectores, texto, limite=500):
    """Busca por nombre (sin distinguir mayúsculas ni tildes) en el estado ACTUAL de todos los aparatos."""
    clave = _plano(texto)
    res = []
    for lec in lectores:
        for trabajo in sorted(lec.trabajos):
            for r, x in lec.estado(trabajo).items():
                if clave in _plano(r.rsplit("/", 1)[-1]) or (("/" in clave) and clave in _plano(r)):
                    res.append({"aparato": lec.nombre, "trabajo": trabajo, "r": r, **x})
                    if len(res) >= limite:
                        return res
    res.sort(key=lambda d: (d["aparato"], d["trabajo"], d["r"]))
    return res


def ultimos(lectores, tipos=("a",), n=200):
    """Últimos eventos de los tipos dados (a = añadidos; c, b = cambiados/borrados), del más nuevo al más viejo."""
    res = []
    for lec in lectores:
        for trabajo in lec.trabajos:
            for s, d in lec.eventos(trabajo):
                if d["e"] in tipos:
                    res.append({"aparato": lec.nombre, "trabajo": trabajo, "sello": s, **d})
    res.sort(key=lambda d: (d["sello"], d["r"]), reverse=True)
    return res[:n]


def _plano(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if unicodedata.category(c) != "Mn")


# ---------------------------------------------------------------- escritura (lo usa motor.Motor)
class Escritor:
    """Una pasada de UN trabajo: antes de copiar se toma la lista del origen; si la copia termina y verifica, se sube."""

    def __init__(self, motor, trabajo, origen, filtros, sello):
        self.m, self.origen, self.filtros, self.sello = motor, origen, filtros, sello
        self.carpeta = trabajo.get("carpeta_centro", trabajo["nombre"]).strip("/")
        self.local = os.path.join(motor.dir_estado, "catalogo",
                                  re.sub(r"[^\w.-]+", "_", self.carpeta) + ".json.gz")
        self.actual = None
        # v2.13: lo que el usuario dejó «Ahora no» en las novedades del NAS se apunta como estaba (ver novedades.py)
        self.conservar = dict(trabajo.get("_conservar") or {})

    # --- estado local de la última pasada OK ---
    def _previa(self):
        try:
            with gzip.open(self.local, "rt", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _previa_del_truenas(self):
        """Si este PC no tiene la lista de la última pasada (reinstalado, otro PC con la misma carpeta), se rehace
        con lo que hay en el TrueNAS."""
        cache = tempfile.mkdtemp(prefix="catalogo_")
        try:
            lec = Lector(self.m.rclone_simple, "centro:", cache).actualizar()
            pas = lec.pasadas(self.carpeta)
            if not pas:
                return None
            t = lec.trabajos[self.carpeta]
            ult_foto = t["fotos"][-1] if t["fotos"] else ""
            return {"sello": pas[-1], "desde_foto": sum(1 for s in t["cambios"] if s > ult_foto),
                    "archivos": lec.estado(self.carpeta)}
        except Exception as e:
            self.m.registro(f"  (catálogo: no pude leer el anterior del TrueNAS: {e})")
            return None
        finally:
            shutil.rmtree(cache, ignore_errors=True)

    def _borrados_a_mano_desde(self, sello):
        """v2.6: rutas de ESTE trabajo quitadas con «Borrar de la copia» (desde cualquier aparato) después de «sello»."""
        c, out, _e = self.m.rclone_simple(["lsf", f"centro:{CARPETA}", "--files-only", "--max-depth", "1"])
        if c != 0:
            return []
        nombres = [l.strip() for l in out.splitlines() if RE_ELIMINADO.match(l.strip() or "-")
                   and RE_ELIMINADO.match(l.strip()).group(1) > sello]
        if not nombres:
            return []
        rutas = []
        d = tempfile.mkdtemp(prefix="catalogo_")
        try:
            for n in nombres:
                p = os.path.join(d, n)
                self.m.rclone_simple(["copyto", f"centro:{CARPETA}/{n}", p])
                try:
                    for x in de_gz(open(p, "rb").read()):
                        if x.get("tipo") == "manual" and (x.get("trabajo") or "").strip("/") == self.carpeta and x.get("r"):
                            rutas.append(x["r"].strip("/"))
                except Exception:
                    continue
        finally:
            shutil.rmtree(d, ignore_errors=True)
        if rutas:
            self.m.registro(f"Catálogo: {len(rutas)} ruta(s) borradas a mano de la copia desde la última pasada.")
        return rutas

    def antes(self):
        c, out, err = self.m.rclone_simple(["lsjson", "-R", "--files-only", "--no-mimetype", self.origen,
                                            "--filter-from", self.filtros])
        if c != 0:
            raise RuntimeError("catálogo: no pude listar el origen: " + (err.strip().splitlines() or ["?"])[-1][:200])
        self.actual = leer_origen(out)
        for r, x in self.conservar.items():
            self.actual.setdefault(r, dict(x))
        return len(self.actual)

    def despues(self):
        """Llamar SOLO con la copia hecha y verificada. Devuelve (añadidos, cambiados, borrados)."""
        previa = self._previa() or self._previa_del_truenas()
        archivos_previos = (previa or {}).get("archivos", {})
        if previa and archivos_previos:
            quitar = self._borrados_a_mano_desde(previa.get("sello", ""))
            if quitar:
                # lo borrado a mano de la copia que SIGUE en el aparato se acaba de volver a copiar: va como añadido
                archivos_previos = {r: x for r, x in archivos_previos.items()
                                    if not any(coincide(r, ruta) for ruta in quitar)}
        cambios = comparar(archivos_previos, self.actual, self.sello)
        poner_hashes(cambios, self.actual, self.origen, int(self.m.config.get("catalogo_max_hash_mb", MAX_HASH_MB)),
                     archivos_previos)
        desde_foto = (previa or {}).get("desde_foto", 0) + 1
        hace_foto = previa is None or desde_foto >= int(self.m.config.get("catalogo_foto_cada", FOTO_CADA))
        d = tempfile.mkdtemp(prefix="catalogo_")
        try:
            subir = []
            if cambios or previa is None:
                p = os.path.join(d, f"cambios_{self.sello}.jsonl.gz")
                open(p, "wb").write(a_gz(cambios))
                subir.append(p)
            if hace_foto:
                p = os.path.join(d, f"foto_{self.sello}.jsonl.gz")
                open(p, "wb").write(a_gz([{"r": r, **x} for r, x in sorted(self.actual.items())]))
                subir.append(p)
                desde_foto = 0
            for p in subir:
                remoto = f"centro:{CARPETA}/{self.carpeta}/{os.path.basename(p)}"
                self.m._rclone(["copyto", p, remoto, "-q"])
                self.m._verificar_un(p, remoto)
        finally:
            shutil.rmtree(d, ignore_errors=True)
        os.makedirs(os.path.dirname(self.local), exist_ok=True)
        tmp = self.local + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump({"sello": self.sello, "desde_foto": desde_foto, "archivos": self.actual}, f, ensure_ascii=False)
        os.replace(tmp, self.local)
        n = {k: sum(1 for c in cambios if c["e"] == k) for k in "acb"}
        self.m.registro(f"Catálogo: {len(self.actual)} archivos · {n['a']} añadidos, {n['c']} cambiados, "
                        f"{n['b']} borrados" + (" · foto completa" if hace_foto else ""))
        return n["a"], n["c"], n["b"]


def escribir_eliminado(copyto, remoto_catalogo, lineas, sello=None):
    """v2.6: sube _catalogo/eliminado_<sello>.jsonl.gz. «copyto(local, remoto)» la pone el que llama (motor o
    navegador); «remoto_catalogo» = «centro:_catalogo» o «copia:_catalogo». Devuelve el nombre subido."""
    sello = sello or datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    fecha = datetime.datetime.now().isoformat(timespec="seconds")
    nombre = f"eliminado_{sello}.jsonl.gz"
    d = tempfile.mkdtemp(prefix="catalogo_")
    try:
        p = os.path.join(d, nombre)
        open(p, "wb").write(a_gz([dict(x, fecha=x.get("fecha") or fecha) for x in lineas]))
        copyto(p, f"{remoto_catalogo}/{nombre}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return nombre


def escribir_aparato(motor, version_app, trabajos_ok):
    """_catalogo/aparato.json: lo que el buscador enseña como nombre del aparato."""
    c = motor.config.get("centro") or {}
    datos = {"nombre": motor.config.get("nombre_aparato") or c.get("carpeta") or platform.node(),
             "tipo": "pc", "modelo": f"{platform.node()} · {platform.system()} {platform.release()}",
             "app": f"escritorio {version_app}", "formato": 1,
             "ultima_pasada_ok": datetime.datetime.now().isoformat(timespec="seconds"),
             "trabajos": sorted(trabajos_ok)}
    d = tempfile.mkdtemp(prefix="catalogo_")
    try:
        p = os.path.join(d, "aparato.json")
        json.dump(datos, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        motor._rclone(["copyto", p, f"centro:{CARPETA}/aparato.json", "-q"])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return datos
