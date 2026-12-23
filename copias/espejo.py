"""
espejo.py — Copias LOCALES entre discos y carpetas.

Tres modos:
  * «copiar»       Copiar sin borrar: lo nuevo o cambiado del origen pasa al destino. En el destino no se quita nada.
  * «espejo»       El destino queda IGUAL que el origen, pero NUNCA se borra de verdad: lo que se quitaría o se
                   sustituiría va a <destino>\\_versiones_copias\\<fecha>\\ (misma ruta dentro).
  * «dos_sentidos» Sincronizar dos carpetas (p. ej. E:\\cifrar ↔ pen L:\\cifrar): lo más nuevo de cada lado pasa al
                   otro; si un archivo cambió en LOS DOS lados desde la última vez es un CONFLICTO: gana el más
                   nuevo y el otro se guarda en versiones (y se avisa). Lo borrado en un lado NO se borra en el otro
                   (vuelve): para quitar algo, bórralo en los dos.

Siempre: primero un PLAN (vista previa: qué se copia, qué se sustituye y qué se quitaría, con tamaños) y FRENOS:
  - duros (no deja seguir): origen que no existe o no está montado, origen VACÍO, origen y destino iguales o uno
    dentro del otro, no cabe en el destino;
  - con confirmación expresa: quitaría más de un % del destino (configurable), el disco no es el de la última vez
    (número de serie distinto), etiqueta distinta de la esperada.
Comparación por tamaño y fecha (2 s de margen, por los discos FAT/exFAT). Después de copiar se comprueba cada archivo
(tamaño y fecha; y contenido byte a byte en los de hasta 50 MB).
"""
import datetime
import hashlib
import json
import os
import shutil

CARPETA_VERSIONES = "_versiones_copias"
IGNORAR_RAIZ = {"$recycle.bin", "system volume information", CARPETA_VERSIONES.lower(), ".versiones_copias",
                "recycler", "$windows.~bt", "$windows.~ws"}
IGNORAR_NOMBRES = {"thumbs.db", "desktop.ini"}
MARGEN_FECHA = 2.0
COMPROBAR_CONTENIDO_HASTA = 50 * 1024 * 1024
SUFIJO_TEMPORAL = ".copiando~"


class Freno(Exception):
    pass


def largo(p):
    """Ruta con prefijo \\\\?\\ para pasar de 260 caracteres en Windows."""
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    p = os.path.abspath(p)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def unir(raiz, rel):
    return os.path.join(raiz, *rel.split("/"))


def inventario(raiz, errores=None):
    """{ruta_relativa_con_/: (tamaño, fecha)} de todos los archivos bajo raiz (sin versiones ni papelera)."""
    res = {}
    pila = [("", largo(raiz))]
    while pila:
        rel, ruta = pila.pop()
        try:
            with os.scandir(ruta) as it:
                for e in it:
                    nombre = e.name
                    if not rel and nombre.lower() in IGNORAR_RAIZ:
                        continue
                    if nombre.lower() in IGNORAR_NOMBRES or nombre.endswith(SUFIJO_TEMPORAL):
                        continue
                    r = (rel + "/" + nombre) if rel else nombre
                    try:
                        if e.is_dir(follow_symlinks=False):
                            pila.append((r, e.path))
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            res[r] = (st.st_size, st.st_mtime)
                    except OSError as ex:
                        if errores is not None:
                            errores.append(f"{r}: {ex}")
        except OSError as ex:
            if errores is not None:
                errores.append(f"{rel or '(raíz)'}: {ex}")
    return res


def igual(a, b):
    return a is not None and b is not None and a[0] == b[0] and abs(a[1] - b[1]) <= MARGEN_FECHA


def _dentro(a, b):
    a = os.path.normcase(os.path.abspath(a)).rstrip("\\/") + os.sep
    b = os.path.normcase(os.path.abspath(b)).rstrip("\\/") + os.sep
    return a.startswith(b) or b.startswith(a)


def libre(ruta):
    p = ruta
    while p and not os.path.exists(p):
        q = os.path.dirname(p)
        if q == p:
            break
        p = q
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def tam_texto(b):
    b = float(b or 0)
    for u in ("bytes", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return f"{b:.0f} {u}" if u == "bytes" else f"{b:.1f} {u}".replace(".", ",")
        b /= 1024


class Plan:
    def __init__(self, modo, origen, destino):
        self.modo, self.origen, self.destino = modo, origen, destino
        self.ops = []        # (accion, rel, de_raiz, a_raiz, tamaño, conflicto)  accion: nuevo / sustituye / quita
        self.frenos = []     # (texto, duro)
        self.avisos = []
        self.errores_lectura = []
        self.total_origen = 0
        self.archivos_destino = 0
        self.inv = {}        # inventarios (para guardar el estado de dos_sentidos)

    def cuenta(self, accion=None, hacia=None):
        sel = [o for o in self.ops if (accion is None or o[0] == accion) and (hacia is None or o[3] == hacia)]
        return len(sel), sum(o[4] for o in sel)

    @property
    def duro(self):
        return any(d for _, d in self.frenos)

    @property
    def necesita_permiso(self):
        return any(not d for _, d in self.frenos)

    @property
    def conflictos(self):
        return [o for o in self.ops if o[5]]

    def resumen(self, nombre_o="origen", nombre_d="destino"):
        lineas = []
        if self.modo == "dos_sentidos":
            for de, a, nde, na in ((self.origen, self.destino, nombre_o, nombre_d), (self.destino, self.origen, nombre_d, nombre_o)):
                n1, b1 = self.cuenta("nuevo", a)
                n2, b2 = self.cuenta("sustituye", a)
                lineas.append(f"{nde} → {na}: {n1} nuevos ({tam_texto(b1)}), {n2} sustituidos ({tam_texto(b2)}; "
                              f"lo viejo va a versiones)")
            if self.conflictos:
                lineas.append(f"⚠ {len(self.conflictos)} CONFLICTOS (cambiados en los dos lados): gana el más nuevo, "
                              "el otro se guarda en versiones.")
        else:
            n1, b1 = self.cuenta("nuevo")
            n2, b2 = self.cuenta("sustituye")
            lineas.append(f"Copia {n1} archivos nuevos ({tam_texto(b1)}) y sustituye {n2} ({tam_texto(b2)}; lo viejo va a "
                          f"{CARPETA_VERSIONES}).")
            if self.modo == "espejo":
                n3, b3 = self.cuenta("quita")
                lineas.append(f"Quitaría del destino {n3} archivos ({tam_texto(b3)}) que ya no están en el origen: NO se "
                              f"borran, se mueven a {CARPETA_VERSIONES}\\<fecha>.")
            else:
                lineas.append("No se quita nada del destino.")
        if not self.ops:
            lineas.append("Ya está todo igual: no hay nada que copiar.")
        return lineas


def planificar(origen, destino, modo="copiar", max_quitar_pct=10, minimo_archivos=20, estado_previo=None):
    """Hace el plan (no toca nada). En dos_sentidos, 'origen' y 'destino' son los dos lados."""
    p = Plan(modo, origen, destino)
    if not origen or not os.path.isdir(origen):
        p.frenos.append((f"El origen «{origen}» no existe o no está montado. No se hace nada.", True))
        return p
    if modo == "dos_sentidos" and (not destino or not os.path.isdir(destino)):
        p.frenos.append((f"El otro lado «{destino}» no existe o no está montado (¿pen sin enchufar?). No se hace nada.", True))
        return p
    if not destino:
        p.frenos.append(("Falta el destino.", True))
        return p
    if _dentro(origen, destino):
        p.frenos.append(("Origen y destino son el mismo sitio o uno está dentro del otro. No se hace nada.", True))
        return p
    if modo != "dos_sentidos" and not os.path.isdir(os.path.splitdrive(os.path.abspath(destino))[0] + "\\"):
        p.frenos.append((f"El disco del destino «{destino}» no está conectado.", True))
        return p
    inv_o = inventario(origen, p.errores_lectura)
    inv_d = inventario(destino, p.errores_lectura) if os.path.isdir(destino) else {}
    p.inv = {"a": inv_o, "b": inv_d}
    p.total_origen = len(inv_o)
    p.archivos_destino = len(inv_d)
    if modo == "dos_sentidos":
        _plan_dos(p, inv_o, inv_d, estado_previo)
        if not inv_o and inv_d:
            p.frenos.append((f"El lado «{origen}» está VACÍO: se copiaría TODO desde «{destino}». ¿Es el disco correcto?", False))
        if not inv_d and inv_o:
            p.frenos.append((f"El lado «{destino}» está VACÍO: se copiaría TODO desde «{origen}». ¿Es el disco correcto?", False))
        if not inv_o and not inv_d:
            p.frenos.append(("Los dos lados están vacíos: no hay nada que sincronizar.", True))
    else:
        if not inv_o:
            p.frenos.append((f"El origen «{origen}» está VACÍO. No se copia nada" +
                             (" (un espejo vaciaría el destino)." if modo == "espejo" else "."), True))
            return p
        for rel, a in sorted(inv_o.items()):
            b = inv_d.get(rel)
            if b is None:
                p.ops.append(("nuevo", rel, origen, destino, a[0], False))
            elif not igual(a, b):
                p.ops.append(("sustituye", rel, origen, destino, a[0], False))
        if modo == "espejo":
            for rel, b in sorted(inv_d.items()):
                if rel not in inv_o:
                    p.ops.append(("quita", rel, destino, destino, b[0], False))
            n_quita = p.cuenta("quita")[0]
            if inv_d and n_quita >= minimo_archivos and n_quita * 100.0 / len(inv_d) > max_quitar_pct:
                p.frenos.append((f"El espejo quitaría {n_quita} de {len(inv_d)} archivos del destino "
                                 f"({n_quita * 100.0 / len(inv_d):.0f} %, más del {max_quitar_pct} % permitido). "
                                 "¿Origen equivocado o casi vacío? No se borra nada (va a versiones), pero confírmalo.", False))
    # ¿cabe?
    hacen_falta = {}
    for o in p.ops:
        if o[0] in ("nuevo", "sustituye"):
            hacen_falta[o[3]] = hacen_falta.get(o[3], 0) + o[4]
    for raiz, b in hacen_falta.items():
        lib = libre(raiz)
        if lib is not None and b > lib:
            p.frenos.append((f"No cabe: hacen falta {tam_texto(b)} en «{raiz}» y solo hay {tam_texto(lib)} libres.", True))
    if p.errores_lectura:
        p.avisos.append(f"{len(p.errores_lectura)} archivos o carpetas no se pudieron leer (se saltan): "
                        + "; ".join(p.errores_lectura[:3]))
    return p


def _plan_dos(p, inv_a, inv_b, previo):
    a_raiz, b_raiz = p.origen, p.destino
    previo = previo or {}
    for rel in sorted(set(inv_a) | set(inv_b)):
        a, b = inv_a.get(rel), inv_b.get(rel)
        ant = previo.get(rel)
        ant = tuple(ant) if ant else None
        if a is not None and b is None:
            p.ops.append(("nuevo", rel, a_raiz, b_raiz, a[0], False))
        elif b is not None and a is None:
            p.ops.append(("nuevo", rel, b_raiz, a_raiz, b[0], False))
        elif not igual(a, b):
            cambia_a = ant is None or not igual(a, ant)
            cambia_b = ant is None or not igual(b, ant)
            if cambia_a and not cambia_b:
                p.ops.append(("sustituye", rel, a_raiz, b_raiz, a[0], False))
            elif cambia_b and not cambia_a:
                p.ops.append(("sustituye", rel, b_raiz, a_raiz, b[0], False))
            else:
                conflicto = ant is not None  # sin historia no se sabe: gana el más nuevo, sin llamarlo conflicto
                if a[1] >= b[1]:
                    p.ops.append(("sustituye", rel, a_raiz, b_raiz, a[0], conflicto))
                else:
                    p.ops.append(("sustituye", rel, b_raiz, a_raiz, b[0], conflicto))
    if not previo and any(o[0] == "sustituye" for o in p.ops):
        p.avisos.append("Primera sincronización entre estas dos carpetas: donde un archivo es distinto en los dos lados "
                        "gana el MÁS NUEVO y el otro se guarda en versiones.")


def _copiar_archivo(src, dst):
    os.makedirs(largo(os.path.dirname(dst)), exist_ok=True)
    tmp = dst + SUFIJO_TEMPORAL
    shutil.copy2(largo(src), largo(tmp))
    os.replace(largo(tmp), largo(dst))


def _apartar(raiz, rel, sello):
    """Mueve raiz/rel a raiz/_versiones_copias/<sello>/rel (mismo disco: instantáneo, no se copia)."""
    src = unir(raiz, rel)
    dst = unir(os.path.join(raiz, CARPETA_VERSIONES, sello), rel)
    os.makedirs(largo(os.path.dirname(dst)), exist_ok=True)
    if os.path.exists(largo(dst)):
        dst += "." + datetime.datetime.now().strftime("%H%M%S%f")
    os.replace(largo(src), largo(dst))
    return dst


def _hash(ruta):
    h = hashlib.sha256()
    with open(largo(ruta), "rb") as fh:
        for trozo in iter(lambda: fh.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def ejecutar(plan, progreso=None, cancelado=lambda: False, registro=print):
    """Hace el plan. Devuelve dict con números. Lanza Freno si el plan tiene frenos sin permiso."""
    if plan.duro:
        raise Freno("; ".join(t for t, d in plan.frenos if d))
    base = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    sello, n = base, 2
    while any(os.path.exists(os.path.join(r, CARPETA_VERSIONES, sello)) for r in (plan.origen, plan.destino) if r):
        sello, n = f"{base}_{n}", n + 1
    hechos, apartados, fallos = 0, 0, []
    total = sum(o[4] for o in plan.ops if o[0] != "quita") or 1
    hecho_b = 0
    copiados = []
    for accion, rel, de, a, tam, conflicto in plan.ops:
        if cancelado():
            registro("Cortado a mano: lo hecho hasta aquí queda bien; lo demás, en la próxima.")
            break
        try:
            if accion == "quita":
                _apartar(a, rel, sello)
                apartados += 1
                continue
            if accion == "sustituye" and os.path.exists(largo(unir(a, rel))):
                _apartar(a, rel, sello)
                apartados += 1
            _copiar_archivo(unir(de, rel), unir(a, rel))
            copiados.append((rel, de, a, tam))
            hechos += 1
            hecho_b += tam
            if progreso:
                progreso(hecho_b, total, rel)
        except OSError as e:
            fallos.append(f"{rel}: {e}")
            registro(f"No se pudo con «{rel}»: {e}")
    # comprobar
    mal = []
    for rel, de, a, tam in copiados:
        try:
            s1, s2 = os.stat(largo(unir(de, rel))), os.stat(largo(unir(a, rel)))
            if s1.st_size != s2.st_size or abs(s1.st_mtime - s2.st_mtime) > MARGEN_FECHA:
                mal.append(rel)
            elif tam <= COMPROBAR_CONTENIDO_HASTA and _hash(unir(de, rel)) != _hash(unir(a, rel)):
                mal.append(rel)
        except OSError:
            mal.append(rel)
    return {"copiados": hechos, "apartados": apartados, "fallos": fallos, "mal_comprobados": mal,
            "sello": sello, "ok": not fallos and not mal and not cancelado(),
            "versiones": [os.path.join(r, CARPETA_VERSIONES, sello) for r in {plan.destino, plan.origen}
                          if os.path.isdir(os.path.join(r, CARPETA_VERSIONES, sello))]}


def estado_despues(plan):
    """Lista común (rel -> (tamaño, fecha)) tras un dos_sentidos correcto, para detectar conflictos la próxima vez."""
    inv = inventario(plan.origen)
    return {k: list(v) for k, v in inv.items()}


# ---------------- estado de las copias locales (fechas, números de serie, historia de dos_sentidos) ----------------
def leer_estado(ruta):
    try:
        with open(ruta, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def guardar_estado(ruta, datos):
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False)
    os.replace(tmp, ruta)
