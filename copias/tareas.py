"""
tareas.py — TAREAS PROGRAMADAS y ENCADENADAS (v2.18).

Cada tarea: un origen (carpeta del PC o Google Drive), UNO o DOS destinos (carpeta/disco o NAS cifrado) y cuándo se
lanza: a una hora, «después de» otra tarea (solo si aquella acabó BIEN) o solo a mano.

  {"nombre": "Drive a D", "origen": {"tipo": "drive", "conf": "...\\drive.conf", "remoto": "drive"},
   "destinos": [{"tipo": "carpeta", "ruta": "D:\\Copia Drive"}, {"tipo": "nas", "carpeta": "Drive"}],
   "periodo": {...} | None, "despues_de": "otra" | None, "excluir": ["/privado/**"]}

Reglas:
- Nunca se borra nada del destino (rclone «copy»). Lo que se sustituye va a las versiones.
- Cada destino va por separado; la tarea solo está BIEN si van bien TODOS.
- Desde Drive, cada destino lee Drive por su cuenta: no hay copia intermedia en C:, y el fallo de uno no afecta al otro.
  La contrapartida: lo nuevo o cambiado se baja dos veces.
Aquí no hay ventanas: se prueba entero con carpetas.
"""
import datetime
import json
import os
import re
import shutil
import tempfile

import espejo
import motor

TIPOS_ORIGEN = ("carpeta", "drive")
TIPOS_DESTINO = ("carpeta", "nas")
VERSIONES = "_versiones_tareas"          # dentro del destino «carpeta»
NOMBRE_WINDOWS = "Copias de seguridad - "
FORMATOS_DRIVE = "docx,xlsx,pptx,svg"    # los documentos de Google se exportan
LIMITE_NOMBRE_NAS = 127                  # bytes: más largo no cabe cifrado en el NAS
MALOS = '\\/:*?"<>|'


class TareaError(Exception):
    pass


def lista(config):
    return list(config.get("tareas_programadas") or [])


def restaurables(config):
    """Las tareas para «Restaurar». Destino NAS: {"nombre", "carpeta_centro"}; destino en un disco o carpeta
    (p. ej. Drive → D:): {"nombre", "carpeta_local"}."""
    res = []
    for t in lista(config):
        for d in t.get("destinos", []):
            if d.get("tipo") == "nas" and (d.get("carpeta") or "").strip("\\/ "):
                res.append({"nombre": f"Tarea {t['nombre']}",
                            "carpeta_centro": d["carpeta"].strip("\\/ ").replace("\\", "/")})
            elif d.get("tipo") == "carpeta" and (d.get("ruta") or "").strip():
                res.append({"nombre": f"Tarea {t['nombre']} (en {d['ruta']})", "carpeta_local": d["ruta"]})
    return res


def versiones_carpeta(ruta):
    """Días anteriores guardados en un destino «carpeta», el más reciente primero."""
    if not os.path.isdir(ruta):
        raise TareaError(f"No encuentro {ruta}: ¿está conectado el disco?")
    base = os.path.join(ruta, VERSIONES)
    if not os.path.isdir(base):
        return []
    return sorted((n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))), reverse=True)


def restaurar_carpeta(mot, ruta, destino_local, version=None, ruta_dentro=""):
    """Copia de un destino «carpeta» a otra carpeta. No pisa nada de lo que ya haya allí."""
    if not os.path.isdir(ruta):
        raise TareaError(f"No encuentro {ruta}: ¿está conectado el disco?")
    copia, destino = (os.path.normcase(os.path.realpath(p)) for p in (ruta, destino_local))
    if destino == copia or destino.startswith(os.path.join(copia, "")):
        raise TareaError("Elige una carpeta que esté fuera de la propia copia.")
    origen = os.path.join(ruta, VERSIONES, version) if version else ruta
    if ruta_dentro.strip("/\\"):
        origen = os.path.join(origen, ruta_dentro.strip("/\\"))
    if not os.path.exists(origen):
        raise TareaError(f"En esa copia no está «{ruta_dentro or version}».")
    args = ["copy", origen, destino_local, "--ignore-existing", "-v"]
    if not version:
        args += ["--filter", "- /" + VERSIONES + "/**"]
    os.makedirs(destino_local, exist_ok=True)
    mot._rclone(args, fase="Restaurando")
    return destino_local


def buscar(tareas, nombre):
    return next((t for t in tareas if t["nombre"].lower() == (nombre or "").lower()), None)


def siguientes(tareas, nombre):
    return [t for t in tareas if (t.get("despues_de") or "").lower() == nombre.lower() and t.get("activa", True)]


def cabeza(tareas, tarea):
    """La primera tarea de su cadena (la que lleva el horario)."""
    vistos = set()
    while tarea.get("despues_de") and tarea["nombre"] not in vistos:
        vistos.add(tarea["nombre"])
        antes = buscar(tareas, tarea["despues_de"])
        if not antes:
            break
        tarea = antes
    return tarea


def cadena(tareas, nombre):
    """Nombres en el orden en que se lanzan a partir de «nombre»."""
    res, cola = [], [nombre]
    while cola:
        n = cola.pop(0)
        if n in res:
            continue
        res.append(n)
        cola += [t["nombre"] for t in siguientes(tareas, n)]
    return res


def usa_nas(tareas, nombre):
    return any(d.get("tipo") == "nas" for n in cadena(tareas, nombre) for d in (buscar(tareas, n) or {}).get("destinos", []))


def _norm(ruta):
    return os.path.normcase(os.path.abspath(ruta)).rstrip("\\/")


def _dentro(a, b):
    """¿a es b o está dentro de b?"""
    a, b = _norm(a), _norm(b)
    return a == b or a.startswith(b + os.sep)


def revisar(tarea, tareas, config=None, anterior=None):
    """Devuelve la lista de problemas de una tarea (vacía = se puede guardar). «anterior» = nombre antes de editar."""
    p = []
    nombre = (tarea.get("nombre") or "").strip()
    otras = [t for t in tareas if t["nombre"].lower() != (anterior or "").lower()]
    if not nombre:
        p.append("Falta el nombre.")
    elif any(c in MALOS for c in nombre):
        p.append('El nombre no puede llevar \\ / : * ? " < > |')
    elif buscar(otras, nombre):
        p.append("Ya hay una tarea con ese nombre.")
    o = tarea.get("origen") or {}
    if o.get("tipo") not in TIPOS_ORIGEN:
        p.append("Falta el origen.")
    elif o["tipo"] == "carpeta" and not (o.get("ruta") or "").strip():
        p.append("Falta la carpeta de origen.")
    elif o["tipo"] == "drive" and not ((o.get("conf") or "").strip() and (o.get("remoto") or "").strip()):
        p.append("Falta conectar Google Drive.")
    destinos = tarea.get("destinos") or []
    if not 1 <= len(destinos) <= 2:
        p.append("Hace falta uno o dos destinos.")
    vistos = []
    for d in destinos:
        if d.get("tipo") == "carpeta":
            r = (d.get("ruta") or "").strip()
            if not r:
                p.append("Falta la carpeta de destino.")
                continue
            if o.get("tipo") == "carpeta" and o.get("ruta") and (_dentro(r, o["ruta"]) or _dentro(o["ruta"], r)):
                p.append("El origen y el destino son el mismo o uno está dentro del otro.")
            if any(_dentro(r, x) or _dentro(x, r) for x in vistos):
                p.append("Los dos destinos son la misma carpeta (o una dentro de la otra).")
            vistos.append(r)
        elif d.get("tipo") == "nas":
            c = (d.get("carpeta") or "").strip("\\/ ")
            if not c:
                p.append("Falta el nombre de la carpeta en el NAS.")
            elif c.split("/")[0].lower().startswith("_"):
                p.append("La carpeta del NAS no puede empezar por «_».")
            elif config and any((t.get("carpeta_centro") or t.get("nombre", "")).lower() == c.lower()
                                for t in config.get("trabajos", [])):
                p.append(f"La carpeta «{c}» del NAS ya la usa otra copia: elige otra.")
            elif any((x.get("carpeta") or "").lower() == c.lower() for t in otras for x in t.get("destinos", [])
                     if x.get("tipo") == "nas"):
                p.append(f"La carpeta «{c}» del NAS ya la usa otra tarea: elige otra.")
        else:
            p.append("Destino desconocido.")
    if sum(1 for d in destinos if d.get("tipo") == "nas") > 1:
        p.append("Solo puede haber un destino en el NAS.")
    antes = tarea.get("despues_de")
    if antes:
        if tarea.get("periodo"):
            p.append("O tiene horario o va después de otra tarea, no las dos cosas.")
        todas = otras + [tarea]
        if not buscar(otras, antes):
            p.append(f"No existe la tarea «{antes}».")
        else:
            t, vistas = tarea, set()
            while t and t.get("despues_de"):
                if t["nombre"].lower() in vistas:
                    p.append("Las tareas se llaman unas a otras en círculo.")
                    break
                vistas.add(t["nombre"].lower())
                t = buscar(todas, t["despues_de"])
    return p


def guardar_en(config, tarea, anterior=None):
    """Añade o sustituye la tarea (si cambia de nombre, las que iban después la siguen). Lanza TareaError."""
    tareas = lista(config)
    problemas = revisar(tarea, tareas, config, anterior)
    if problemas:
        raise TareaError(" ".join(problemas))
    if anterior and buscar(tareas, anterior):
        i = tareas.index(buscar(tareas, anterior))
        tareas[i] = tarea
        for t in tareas:
            if (t.get("despues_de") or "").lower() == anterior.lower():
                t["despues_de"] = tarea["nombre"]
    else:
        tareas.append(tarea)
    config["tareas_programadas"] = tareas


def quitar_de(config, nombre):
    """Quita la tarea de la lista (no toca ningún archivo). Las que iban después quedan «solo a mano»."""
    tareas = [t for t in lista(config) if t["nombre"].lower() != nombre.lower()]
    for t in tareas:
        if (t.get("despues_de") or "").lower() == nombre.lower():
            t["despues_de"] = None
    config["tareas_programadas"] = tareas


def nombre_windows(nombre):
    return NOMBRE_WINDOWS + nombre


# ---------------- ejecutar ----------------
def _sello():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")


def _sello_nas():
    """En el NAS, el formato que leen la limpieza, el escalonado y el catálogo (sin microsegundos)."""
    return datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")


def _comunes(tarea, simular):
    args = ["--color", "NEVER", "--retries", "3", "--low-level-retries", "10", "-v"]
    if simular:
        args.append("--dry-run")
    return args


def _filtros(tarea):
    """Reglas de exclusión (siempre con --filter: mezclar --exclude y --filter no está permitido en rclone)."""
    res = []
    for r in ["/" + VERSIONES + "/**"] + motor.EXCLUSIONES_BASICAS + list(tarea.get("excluir") or []):
        if r.strip():
            res += ["--filter", "- " + r.strip()]
    return res


def _drive(origen):
    if not os.path.isfile(origen["conf"]):
        raise TareaError("No está la conexión con Google Drive (" + origen["conf"] + "): vuelve a conectarlo.")
    flags = ["--config", origen["conf"], "--drive-skip-shortcuts", "--drive-export-formats", FORMATOS_DRIVE,
             "--fast-list"]
    return origen["remoto"].rstrip(":") + ":", flags


def _origen(mot, tarea):
    """(ruta rclone del origen, opciones). Frena si la carpeta no existe o está vacía."""
    o = tarea["origen"]
    if o["tipo"] == "drive":
        return _drive(o)
    ok, motivo = motor.Motor.origen_valido(o["ruta"])
    if not ok:
        raise motor.FrenoActivado(motivo)
    return o["ruta"], []


def _a_carpeta(mot, tarea, destino, simular, registro):
    ruta = destino["ruta"]
    unidad = os.path.splitdrive(os.path.abspath(ruta))[0]
    if unidad and not os.path.isdir(unidad + os.sep):
        raise TareaError(f"El disco {unidad} no está conectado.")
    fuente, flags = _origen(mot, tarea)
    if tarea["origen"]["tipo"] == "drive":
        _lista_drive(mot, fuente, flags, tarea)  # v2.18.2: vacío = freno, no «copiado»
    args = ["copy", fuente, ruta] + flags + _filtros(tarea) + _comunes(tarea, simular)
    args += ["--backup-dir", os.path.join(ruta, VERSIONES, _sello())]
    mot._rclone(args, fase="copiando")
    if simular:
        return "ensayo (no se ha escrito nada)"
    args = ["check", fuente, ruta, "--one-way", "--color", "NEVER"] + flags + _filtros(tarea)
    if tarea["origen"]["tipo"] == "drive":
        args.append("--drive-skip-gdocs")  # los documentos exportados no se pueden comparar
    mot._rclone(args, callado=True)
    return "copiado y comprobado" + (" (sin contar documentos de Google)" if tarea["origen"]["tipo"] == "drive" else "")


def _lista_drive(mot, fuente, flags, tarea):
    """[(ruta, línea con tamaño y fecha)] de lo que hay en Drive. Frena si está vacío."""
    codigo, salida, error = mot.rclone_simple(["lsf", fuente, "-R", "--files-only", "--format", "pst",
                                               "--separator", "\t"] + flags + _filtros(tarea))
    if codigo != 0:
        raise TareaError("No puedo leer Google Drive: " + error.strip()[-200:])
    lineas = [x for x in salida.splitlines() if x]
    if not lineas:
        raise motor.FrenoActivado("Google Drive aparece VACÍO: no se toca nada (freno de seguridad).")
    return [(x.rsplit("\t", 2)[0], x) for x in lineas]


def _nombres_largos_drive(mot, fuente, flags, tarea):
    """(rutas de nombre demasiado largo, huella de su contenido)."""
    largas = [(r, x) for r, x in _lista_drive(mot, fuente, flags, tarea)
              if any(len(n.encode("utf-8")) > LIMITE_NOMBRE_NAS for n in r.split("/"))]
    return [r for r, _x in largas], mot.huella_largos([x for _r, x in largas])


def _a_nas(mot, tarea, destino, simular, registro):
    carpeta = destino["carpeta"].strip("\\/ ").replace("\\", "/")
    if not mot.ruta_centro:
        mot.conectar()
    o = tarea["origen"]
    if o["tipo"] == "carpeta":
        fuente, _ = _origen(mot, tarea)
        if simular:
            mot._rclone(["copy", fuente, "centro:" + carpeta] + _filtros(tarea) + _comunes(tarea, True), fase="copiando")
            return "ensayo (no se ha escrito nada)"
        # la misma copia de siempre: versiones, verificación, catálogo y nombres largos en ZIP
        r = mot.ejecutar({"nombre": f"Tarea {tarea['nombre']}", "tipo": "copia", "origen": fuente,
                          "carpeta_centro": carpeta,
                          "exclusiones_extra": ["/" + VERSIONES + "/**"] + list(tarea.get("excluir") or [])})
        return "copiado" + (" y verificado" if r.get("verificado") else "")
    fuente, flags = _drive(o)
    largos, huella = _nombres_largos_drive(mot, fuente, flags, tarea)
    saltar, lista = [], None
    if largos:
        # v2.18.1: las exclusiones van en un FICHERO; como argumentos no caben en la orden de Windows (WinError 206)
        fd, lista = tempfile.mkstemp(suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for x in largos:
                fh.write("- /" + re.sub(r"([*?\[\]{}\\])", r"\\\1", x) + "\n")
        saltar = ["--filter-from", lista]
    try:
        args = ["copy", fuente, "centro:" + carpeta] + flags + saltar + _filtros(tarea) + _comunes(tarea, simular)
        args += ["--backup-dir", f"centro:{motor.NOMBRE_VERSIONES}/{_sello_nas()}/{carpeta}"]
        mot._rclone(args, fase="copiando")
        if not simular:
            mot._rclone(["check", fuente, "centro:" + carpeta, "--one-way", "--size-only", "--color", "NEVER",
                         "--drive-skip-gdocs"] + flags + saltar + _filtros(tarea), callado=True)
    finally:
        if lista:
            os.unlink(lista)
    if simular:
        extra = f"; {len(largos)} de nombre largo irían dentro de un ZIP" if largos else ""
        return "ensayo (no se ha escrito nada)" + extra
    if largos:
        _zip_largos_drive(mot, fuente, flags, largos, huella, carpeta, registro)
    extra = f"; {len(largos)} de nombre largo dentro de un ZIP en _nombres_largos" if largos else ""
    return "copiado; tamaños comprobados (sin documentos de Google)" + extra


def _zip_largos_drive(mot, fuente, flags, largos, huella, carpeta, registro):
    """Los nombres que no caben en el NAS: se bajan a una carpeta temporal y van en un ZIP (como en las carpetas)."""
    if mot.largos_sin_cambios(carpeta, huella):
        registro(f"Nombres largos sin cambios ({len(largos)} archivos): vale el ZIP que ya está en el NAS.")
        return
    tmp = tempfile.mkdtemp(prefix="copias_largos_")
    try:
        lista, bajada = os.path.join(tmp, "lista.txt"), os.path.join(tmp, "bajada")
        with open(lista, "w", encoding="utf-8") as fh:
            fh.write("".join(x + "\n" for x in largos))
        os.makedirs(bajada)
        registro(f"{len(largos)} archivo(s) de nombre demasiado largo: se bajan para guardarlos en un ZIP…")
        codigo_malo = None
        try:
            mot._rclone(["copy", fuente, bajada, "--files-from-raw", lista] + flags, fase="copiando")
        except Exception as e:
            if mot.cancelado:
                raise
            codigo_malo = e  # lo que sí haya bajado se guarda igual
        base = espejo.largo(bajada)
        archivos = []
        for raiz, _d, fs in os.walk(base):
            for f in fs:
                p = os.path.join(raiz, f)
                archivos.append((p, os.path.relpath(p, base).replace("\\", "/")))
        faltan = len(set(largos)) - len(archivos)
        if archivos:
            # si falta algo, la huella no vale: la próxima vez se vuelve a intentar entero
            incompleto = faltan > 0 or codigo_malo
            mot._guardar_largos(archivos, carpeta, _sello_nas(), huella="incompleto" if incompleto else huella)
        faltan = len(set(largos)) - len(archivos)
        if faltan > 0 or codigo_malo:
            raise TareaError(f"{max(faltan, 0)} archivo(s) de nombre largo sin copiar"
                             + (f" ({codigo_malo})" if codigo_malo else ""))
    finally:
        shutil.rmtree(espejo.largo(tmp), ignore_errors=True)


def texto_destino(d):
    return d.get("ruta", "") if d.get("tipo") == "carpeta" else "NAS: " + d.get("carpeta", "")


def ejecutar_tarea(mot, tarea, registro, simular=False):
    """Todos los destinos, cada uno por separado. Devuelve {"nombre", "ok", "destinos": [(texto, ok, detalle)]}."""
    res = []
    for d in tarea["destinos"]:
        if mot.cancelado:
            res.append((texto_destino(d), False, "cancelado"))
            continue
        registro(f"--- {tarea['nombre']} → {texto_destino(d)}{' (ENSAYO)' if simular else ''}")
        o = tarea["origen"]
        if simular and tarea.get("despues_de") and o["tipo"] == "carpeta" and not os.path.isdir(o["ruta"]):
            res.append((texto_destino(d), True, "sin ensayar: el origen aún no existe (lo crea el paso anterior)"))
            continue
        try:
            detalle = (_a_nas if d["tipo"] == "nas" else _a_carpeta)(mot, tarea, d, simular, registro)
            res.append((texto_destino(d), True, detalle))
        except Exception as e:
            res.append((texto_destino(d), False, str(e)))
            registro(f"ERROR en {texto_destino(d)}: {e}")
    return {"nombre": tarea["nombre"], "ok": bool(res) and all(ok for _, ok, _ in res), "destinos": res}


def ejecutar_cadena(mot, config, nombre, registro, simular=False, estado=None, al_empezar=None):
    """Lanza «nombre» y, SOLO si acaba bien, las que van después. En el ensayo se recorren todas.
    Devuelve la lista de resultados (las que no se lanzan salen con "lanzada": False)."""
    tareas = lista(config)
    primera = buscar(tareas, nombre)
    if not primera:
        raise TareaError(f"No existe la tarea «{nombre}».")
    mot.cancelado = False
    res, cola = [], [(primera, None)]
    while cola:
        t, motivo = cola.pop(0)
        if motivo is None and mot.cancelado:
            motivo = "cancelado"
        if motivo:
            r = {"nombre": t["nombre"], "ok": False, "lanzada": False, "motivo": motivo, "destinos": []}
            registro(f"NO se lanza «{t['nombre']}»: {motivo}")
        else:
            if al_empezar:
                al_empezar(t["nombre"])
            r = ejecutar_tarea(mot, t, registro, simular)
            r["lanzada"] = True
        res.append(r)
        if estado is not None and not simular:
            apuntar(estado, r)
        for s in siguientes(tareas, t["nombre"]):
            cola.append((s, None if (r["ok"] or (simular and r["lanzada"])) else f"«{t['nombre']}» no acabó bien"))
    return res


def apuntar(ruta, r):
    """Estado de la última vez de cada tarea (tareas_estado.json)."""
    est = leer_estado(ruta)
    ahora = datetime.datetime.now().isoformat(timespec="seconds")
    previo = est.get(r["nombre"]) or {}
    est[r["nombre"]] = {"fecha": ahora, "ok": r["ok"], "ultima_buena": ahora if r["ok"] else previo.get("ultima_buena"),
                        "detalle": r.get("motivo") or "; ".join(f"{d}: {x}" for d, _, x in r["destinos"])[:400]}
    with open(ruta + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(est, fh, ensure_ascii=False, indent=2)
    os.replace(ruta + ".tmp", ruta)


def leer_estado(ruta):
    try:
        with open(ruta, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def resumen(resultados):
    lineas = []
    for r in resultados:
        if not r["lanzada"]:
            lineas.append(f"— {r['nombre']}: NO lanzada ({r['motivo']})")
            continue
        lineas.append(f"{'✓' if r['ok'] else '✗'} {r['nombre']}")
        lineas += [f"    {'✓' if ok else '✗'} {d}: {x}" for d, ok, x in r["destinos"]]
    return "\n".join(lineas)
