"""
locales.py — Volúmenes VeraCrypt y copias LOCALES de la v2.7.

- Rutas con volumen: «vol:MiVolumen\\cifrar» = carpeta cifrar del volumen «MiVolumen», esté en la letra que esté.
  Si no está montado, se monta para el trabajo (el ORIGEN en solo lectura) y se desmonta al acabar (también si
  falla). Lo que montó el usuario con «Solo montar» no se desmonta.
- Se comprueba que el disco montado es el esperado: etiqueta (si está puesta en Ajustes) y número de serie
  (se recuerda el de la primera vez; si cambia, hay que confirmarlo).
- La copia al «disco T» (trabajo con "disco_t": true) solo se hace cuando el usuario la pide; el inicio enseña cuánto
  hace de la última (amarillo desde 1 mes, rojo desde 3 meses).
"""
import datetime
import os

import espejo
import sistema
import veracrypt

DIAS_AMARILLO = 30
DIAS_ROJO = 90


def ruta_estado(carpeta):
    return os.path.join(carpeta, "copias_locales.json")


def volumenes(config):
    return [veracrypt.normalizar(v) for v in config.get("volumenes_veracrypt", []) if v.get("nombre")]


def volumen(config, nombre):
    for v in volumenes(config):
        if v["nombre"].lower() == (nombre or "").lower():
            return v
    return None


def partir(ruta):
    """'vol:MiVolumen\\cifrar' -> ('MiVolumen', 'cifrar'); otra ruta -> (None, ruta)."""
    if ruta and ruta.lower().startswith("vol:"):
        nombre, _, sub = ruta[4:].replace("/", "\\").partition("\\")
        return nombre, sub.strip("\\")
    return None, ruta


def texto_ruta(config, ruta):
    nombre, sub = partir(ruta)
    if nombre is None:
        return ruta
    v = volumen(config, nombre)
    letra = (v or {}).get("letra", "?")
    return f"{letra}:\\{sub}  («{nombre}»)" if sub else f"{letra}:  («{nombre}»)"


class Sesion:
    """Monta lo que haga falta para un trabajo y lo desmonta al acabar (solo lo que montó ella)."""

    def __init__(self, config, estado, clave_veracrypt=None, registro=print, montados_app=None):
        self.config, self.estado, self.clave, self.registro = config, estado, clave_veracrypt, registro
        self.mios = []
        self.montados_app = montados_app if montados_app is not None else {}

    def resolver(self, ruta, solo_lectura, nombre_trabajo, lado, frenos):
        """Devuelve la ruta real (montando si hace falta) o None. Añade a 'frenos' lo que encuentre."""
        nombre, sub = partir(ruta)
        if nombre is None:
            r = sistema.resolver_ruta(ruta)
            if r is None:
                frenos.append((f"El disco de «{ruta}» no está conectado.", True))
            return r
        v = volumen(self.config, nombre)
        if not v:
            frenos.append((f"No hay ningún volumen «{nombre}» en Ajustes › Volúmenes.", True))
            return None
        L = v["letra"]
        if not veracrypt.montado(L):
            origen = origen_para_montar(v)
            if origen is None:
                frenos.append((f"«{nombre}» ({L}:) NO APARECE en este PC (¿disco o pen sin enchufar?). No se ha copiado nada. "
                               "Si lo has cambiado: Ajustes › Volúmenes › «Buscar volúmenes VeraCrypt».", True))
                return None
            ok, motivo = veracrypt.montar(origen, L, self.clave, solo_lectura=solo_lectura, registro=self.registro)
            self.registro(f"{nombre}: {motivo}")
            if not ok:
                frenos.append((f"«{nombre}» ({L}:) no se pudo montar: {motivo}", True))
                return None
            self.mios.append(L)
            self.montados_app[L] = "copia"
        ident = veracrypt.identidad(L) or {}
        if v.get("etiqueta") and ident.get("etiqueta", "").strip().lower() != v["etiqueta"].strip().lower():
            frenos.append((f"En {L}: hay un disco con etiqueta «{ident.get('etiqueta', '')}», no «{v['etiqueta']}». "
                           "No es el disco esperado: no se copia.", True))
            return None
        series = self.estado.setdefault("series", {}).setdefault(nombre_trabajo, {})
        antes = series.get(lado)
        if antes and ident.get("serie") and antes != ident["serie"]:
            frenos.append((f"El disco de {L}: («{nombre}») NO es el de la última vez (número de serie {ident['serie']}, "
                           f"antes {antes}). Si lo has cambiado a propósito, confírmalo.", False))
        self._serie_nueva = getattr(self, "_serie_nueva", {})
        if ident.get("serie"):
            self._serie_nueva[(nombre_trabajo, lado)] = ident["serie"]
        return os.path.join(L + ":\\", sub) if sub else L + ":\\"

    def recordar_series(self):
        for (trabajo, lado), serie in getattr(self, "_serie_nueva", {}).items():
            self.estado.setdefault("series", {}).setdefault(trabajo, {})[lado] = serie

    def cerrar(self):
        """Desmonta (sin forzar) lo que montó esta sesión. Devuelve avisos."""
        avisos = []
        for L in reversed(self.mios):
            ok, motivo = veracrypt.desmontar(L, registro=self.registro)
            self.registro(motivo)
            if ok:
                self.montados_app.pop(L, None)
            else:
                avisos.append(motivo)
        self.mios = []
        return avisos


def planificar(config, estado, trabajo, sesion):
    """Plan de un trabajo local. Devuelve (plan, origen_real, destino_real)."""
    modo = trabajo.get("modo", "copiar")
    frenos = []
    o = sesion.resolver(trabajo["origen"], modo != "dos_sentidos", trabajo["nombre"], "origen", frenos)
    d = sesion.resolver(trabajo["destino"], False, trabajo["nombre"], "destino", frenos) if not any(f[1] for f in frenos) else None
    if o is None or d is None or any(f[1] for f in frenos):
        p = espejo.Plan(modo, o or trabajo["origen"], d or trabajo["destino"])
        p.frenos = frenos or [("No se pudo preparar el trabajo.", True)]
        return p, o, d
    previo = (estado.get("dos_sentidos") or {}).get(trabajo["nombre"])
    p = espejo.planificar(o, d, modo, int(config.get("max_borrar_porcentaje", 10)),
                          int(config.get("freno_minimo_archivos", 20)), previo)
    p.frenos = frenos + p.frenos
    return p, o, d


def carpeta_pen_por_crear(trabajo, plan, o, d):
    """2.16.1: la carpeta del pen que se puede crear (preguntando), o None. Solo si el pen SÍ está puesto, el lado
    del PC existe y el único freno es que falta esa carpeta."""
    if not (trabajo.get("pen") and plan.modo == "dos_sentidos" and o and d and os.path.isdir(o)):
        return None
    if len(plan.frenos) != 1 or not plan.frenos[0][0].startswith("El otro lado «"):
        return None
    raiz = os.path.splitdrive(os.path.abspath(d))[0] + "\\"
    if os.path.exists(d) or not os.path.isdir(raiz):
        return None
    return d


def apuntar_hecho(estado, trabajo, plan, resultado, sesion):
    ahora = datetime.datetime.now().isoformat(timespec="seconds")
    estado.setdefault("ultimas", {})[trabajo["nombre"]] = {"fecha": ahora, "ok": resultado["ok"],
                                                           "copiados": resultado["copiados"],
                                                           "apartados": resultado["apartados"],
                                                           "fallos": len(resultado["fallos"])}
    if resultado["ok"]:
        sesion.recordar_series()
        if trabajo.get("disco_t"):
            estado["disco_t"] = ahora
        if trabajo.get("pen"):
            estado["pen"] = ahora
        if trabajo.get("modo") == "dos_sentidos":
            estado.setdefault("dos_sentidos", {})[trabajo["nombre"]] = espejo.estado_despues(plan)


def letrero_disco_t(config, estado, hoy=None):
    """(texto, tipo) del letrero del disco de copias. tipo: bien / aviso / mal. None si no hay trabajo de disco T."""
    t = trabajo_disco(config)
    if not t:
        return None
    destino = texto_ruta(config, t.get("destino", ""))
    fecha = estado.get("disco_t")
    if not fecha:
        return (f"Copia al disco de respaldo ({destino}): NUNCA hecha con esta app. Pulsa «Copia de seguridad» y elige "
                "«Al disco de respaldo».", "mal")
    hoy = hoy or datetime.date.today()
    f = datetime.datetime.fromisoformat(fecha)
    dias = (hoy - f.date()).days
    if dias <= 0:
        cuando = "hoy"
    elif dias == 1:
        cuando = "ayer"
    elif dias < 60:
        cuando = f"hace {dias} días"
    else:
        cuando = f"hace {dias // 30} meses ({dias} días)"
    texto = f"Última copia al disco de respaldo ({destino}): {cuando}, el {f:%d-%m-%Y}."
    if dias >= DIAS_ROJO:
        return "✗  " + texto + " Más de 3 meses: hazla ya.", "mal"
    if dias >= DIAS_AMARILLO:
        return "⚠  " + texto + " Más de 1 mes: toca hacerla.", "aviso"
    return "✓  " + texto, "bien"


# =====================================================================================================
# v2.8: PAPELES de los volúmenes y flujos de UN BOTÓN.
# Cada volumen puede tener un «papel»: origen (lo que se copia; la partición D: que se monta
# como E:), disco (disco de respaldo; contenedor un contenedor → S:) o pen (otro contenedor → L:).
# Nada fijo en el código: lo elige cada uno en Ajustes › Volúmenes y se guarda en el config.json de ESE PC.
PAPELES = (("origen", "Origen de la copia (lo que se copia)", "Origen_cifrado"),
           ("disco", "Disco de respaldo", "Disco_Respaldo"),
           ("pen", "Pen", "pen"))
NOMBRE_PAPEL = {p: t for p, t, _ in PAPELES}


def _por_nombre_ruta(config, ruta):
    nombre, _ = partir(ruta or "")
    return volumen(config, nombre) if nombre else None


def volumen_papel(config, papel):
    """El volumen que hace ese papel (o None). Configs de la v2.7 sin «papel»: se deduce de los trabajos locales."""
    vols = volumenes(config)
    for v in vols:
        if v.get("papel") == papel:
            return v
    if any(v.get("papel") for v in vols):
        return None
    locs = config.get("trabajos_locales", [])
    t_disco = next((x for x in locs if x.get("disco_t")), None)
    t_pen = next((x for x in locs if x.get("pen") or x.get("modo") == "dos_sentidos"), None)
    if papel == "origen":
        for t in (t_disco, t_pen):
            if t and _por_nombre_ruta(config, t.get("origen")):
                return _por_nombre_ruta(config, t.get("origen"))
        for t in config.get("trabajos", []):
            if _por_nombre_ruta(config, t.get("origen")):
                return _por_nombre_ruta(config, t.get("origen"))
    if papel == "disco" and t_disco:
        return _por_nombre_ruta(config, t_disco.get("destino"))
    if papel == "pen" and t_pen:
        return _por_nombre_ruta(config, t_pen.get("destino"))
    return None


def poner_papel(config, papel, datos):
    """Guarda en la lista el volumen elegido para un papel (sustituye al que lo tenía, conservando su NOMBRE para que
    los trabajos que lo usan sigan valiendo). 'datos': origen, letra y, si hay, huella, descripcion, etiqueta."""
    vols = volumenes(config)
    actual = volumen_papel(config, papel)
    # ningún otro volumen se queda con ese papel; los que se dedujeron (v2.7) se marcan con el suyo
    for p, _, _ in PAPELES:
        if p != papel:
            w = volumen_papel(config, p)
            if w:
                for v in vols:
                    if v["nombre"].lower() == w["nombre"].lower():
                        v["papel"] = p
    for v in vols:
        if v.get("papel") == papel:
            v.pop("papel", None)
    nuevo = {"nombre": (actual or {}).get("nombre") or datos.get("nombre") or dict((p, n) for p, _, n in PAPELES)[papel],
             "origen": datos["origen"], "letra": veracrypt._letra(datos["letra"]), "papel": papel,
             "etiqueta": datos.get("etiqueta", (actual or {}).get("etiqueta", "")) if actual and actual.get("origen") == datos["origen"] else datos.get("etiqueta", "")}
    for k in ("huella", "descripcion"):
        if datos.get(k):
            nuevo[k] = datos[k]
    if actual:
        vols = [nuevo if v["nombre"].lower() == actual["nombre"].lower() else v for v in vols]
    else:
        usados = {v["nombre"].lower() for v in vols}
        base, i = nuevo["nombre"], 2
        while nuevo["nombre"].lower() in usados:
            nuevo["nombre"] = f"{base}_{i}"
            i += 1
        vols.append(nuevo)
    config["volumenes_veracrypt"] = vols
    return nuevo


def quitar_papel(config, papel):
    """Quita de la lista el volumen de ese papel (no toca el disco)."""
    v = volumen_papel(config, papel)
    if not v:
        return False
    config["volumenes_veracrypt"] = [w for w in volumenes(config) if w["nombre"].lower() != v["nombre"].lower()]
    return True


def letra_en_uso_por_otro(config, letra, nombre=None):
    """Otro volumen de la lista que ya usa esa letra (o None)."""
    L = veracrypt._letra(letra)
    for v in volumenes(config):
        if v["letra"] == L and (nombre is None or v["nombre"].lower() != (nombre or "").lower()):
            return v
    return None


def letras_de_disco():
    """Letras de discos de este PC (USB y fijos) que no son de red ni volúmenes VeraCrypt montados."""
    if os.name != "nt":
        return []
    import ctypes
    k = ctypes.windll.kernel32
    mascara = k.GetLogicalDrives()
    letras = [chr(65 + i) for i in range(26) if mascara >> i & 1]
    return [L for L in letras if k.GetDriveTypeW(L + ":\\") in (2, 3) and not veracrypt.es_veracrypt(L)]


def en_otra_letra(ruta, letras=None):
    """2.16.1: Windows cambia la letra de un disco o pen. Busca el mismo «\\carpeta\\contenedor» en las demás letras.
    Solo si aparece en UNA sola; con ninguna o varias devuelve '' (no se adivina)."""
    unidad, resto = os.path.splitdrive(ruta or "")
    if len(unidad) != 2 or unidad[1] != ":" or not resto.strip("\\/"):
        return ""
    hallados = [L + ":" + resto for L in (letras_de_disco() if letras is None else letras)
                if L.upper() != unidad[0].upper() and os.path.isfile(L + ":" + resto)]
    return hallados[0] if len(hallados) == 1 else ""


def origen_para_montar(v):
    """El origen de HOY: contenedor tal cual; partición con huella → dónde está hoy (None si no aparece)."""
    o = v.get("origen", "")
    if veracrypt.es_contenedor(o) and not os.path.isfile(o):
        return en_otra_letra(o) or o
    if v.get("huella") and not veracrypt.es_contenedor(o):
        try:
            import buscar_vc
            r = buscar_vc.relocalizar(v)
        except Exception:
            r = ""
        if r is None:
            return None
        return r or o
    return o


def presente(v):
    """True / False / None (no se sabe sin probar: ID o partición sin huella)."""
    if not v or not v.get("origen"):
        return False
    if veracrypt.montado(v.get("letra", "")):
        return True
    if veracrypt.es_contenedor(v["origen"]):
        return os.path.isfile(origen_para_montar(v))
    if v.get("huella"):
        return origen_para_montar(v) is not None
    return None


def trabajo_disco(config):
    """El trabajo «origen → disco de respaldo» (el de la lista si existe; si no, uno hecho con los papeles)."""
    t = next((x for x in config.get("trabajos_locales", []) if x.get("disco_t")), None)
    if t:
        return dict(t)
    o, d = volumen_papel(config, "origen"), volumen_papel(config, "disco")
    if not o or not d:
        return None
    sub = (config.get("carpeta_en_disco") or "").strip("\\/")
    return {"nombre": f"Respaldo {o['nombre']} → {d['nombre']}", "modo": "espejo", "origen": f"vol:{o['nombre']}",
            "destino": f"vol:{d['nombre']}" + (f"\\{sub}" if sub else ""), "disco_t": True, "solo_a_mano": True}


def trabajo_pen(config):
    """El trabajo «carpeta del origen ↔ la misma del pen» en los dos sentidos."""
    t = next((x for x in config.get("trabajos_locales", []) if x.get("pen")), None)
    if t is None:
        p = volumen_papel(config, "pen")
        t = next((x for x in config.get("trabajos_locales", []) if x.get("modo") == "dos_sentidos" and p and
                  (partir(x.get("destino", ""))[0] or "").lower() == p["nombre"].lower()), None)
    if t:
        t = dict(t)
        t["pen"] = True
        return t
    o, p = volumen_papel(config, "origen"), volumen_papel(config, "pen")
    if not o or not p:
        return None
    c = (config.get("carpeta_pen") or "cifrar").strip("\\/")
    return {"nombre": f"{c}: PC ↔ pen", "modo": "dos_sentidos", "origen": f"vol:{o['nombre']}\\{c}",
            "destino": f"vol:{p['nombre']}\\{c}", "pen": True}


def trabajos_truenas(config):
    """Los trabajos del TrueNAS que copian el volumen origen (si no hay ninguno, uno hecho con el papel)."""
    o = volumen_papel(config, "origen")
    if not o:
        return []
    res = [dict(t) for t in config.get("trabajos", []) if t.get("activo", True) and
           (partir(t.get("origen", ""))[0] or "").lower() == o["nombre"].lower()]
    if res:
        return res
    return [{"nombre": f"Disco {o['letra']} completo", "tipo": "copia", "origen": f"vol:{o['nombre']}",
             "carpeta_centro": o["letra"] or o["nombre"], "activo": True}]


def _cuando(fecha, hoy=None):
    hoy = hoy or datetime.date.today()
    f = datetime.datetime.fromisoformat(fecha)
    dias = (hoy - f.date()).days
    if dias <= 0:
        c = "hoy"
    elif dias == 1:
        c = "ayer"
    elif dias < 60:
        c = f"hace {dias} días"
    else:
        c = f"hace {dias // 30} meses ({dias} días)"
    return f"{c}, el {f:%d-%m-%Y} a las {f:%H:%M}", dias


def letreros_inicio(config, estado, estado_motor=None, hoy=None):
    """Las 3 líneas de estado del inicio v2.8: [(clave, texto, tipo)]. tipo: bien / aviso / mal / gris."""
    res = []
    # TrueNAS
    f = estado.get("truenas")
    if not f and estado_motor is not None:
        fechas = [(estado_motor.get(t["nombre"]) or {}) for t in trabajos_truenas(config)]
        buenas = [e.get("fecha") for e in fechas if e.get("ok") and e.get("fecha")]
        f = max(buenas) if buenas else None
    if f:
        c, dias = _cuando(f, hoy)
        res.append(("truenas", f"Última copia al TrueNAS: {c}.", "bien" if dias < 15 else "aviso"))
    else:
        res.append(("truenas", "Última copia al TrueNAS: ninguna todavía con «Copia de seguridad».", "gris"))
    # disco de respaldo (amarillo 1 mes, rojo 3 meses)
    if trabajo_disco(config):
        f = estado.get("disco_t")
        if not f:
            res.append(("disco", "Última copia al DISCO DE RESPALDO: NUNCA hecha con esta app.", "mal"))
        else:
            c, dias = _cuando(f, hoy)
            if dias >= DIAS_ROJO:
                res.append(("disco", f"✗ Última copia al DISCO DE RESPALDO: {c}. Más de 3 meses: hazla ya.", "mal"))
            elif dias >= DIAS_AMARILLO:
                res.append(("disco", f"⚠ Última copia al DISCO DE RESPALDO: {c}. Más de 1 mes: toca hacerla.", "aviso"))
            else:
                res.append(("disco", f"✓ Última copia al DISCO DE RESPALDO: {c}.", "bien"))
    else:
        res.append(("disco", "Disco de respaldo: sin elegir (Ajustes › Volúmenes).", "gris"))
    # pen
    tp = trabajo_pen(config)
    if tp:
        f = estado.get("pen") or ((estado.get("ultimas") or {}).get(tp["nombre"]) or {}).get("fecha")
        if f:
            c, _ = _cuando(f, hoy)
            res.append(("pen", f"Última sincronización del pen: {c}.", "bien"))
        else:
            res.append(("pen", "Última sincronización del pen: ninguna todavía.", "gris"))
    else:
        res.append(("pen", "Pen: sin elegir (Ajustes › Volúmenes).", "gris"))
    return res


def texto_renglon(clave, texto):
    """v2.9: texto del renglón del bloque de Estado a partir del letrero («Disco de respaldo  ·  …», «Pen  ·  …»).
    El icono ya dice si va bien o mal: se quitan ✓ ✗ ⚠ del principio."""
    t = (texto or "").lstrip("✓✗⚠ ").strip()
    cambios = {"disco": (("Última copia al DISCO DE RESPALDO: ", "Disco de respaldo  ·  última copia: "),
                         ("Disco de respaldo: ", "Disco de respaldo  ·  ")),
               "pen": (("Última sincronización del pen: ", "Pen  ·  última sincronización: "), ("Pen: ", "Pen  ·  ")),
               "truenas": (("Última copia al TrueNAS: ", "TrueNAS  ·  última copia: "),)}
    for viejo, nuevo in cambios.get(clave, ()):
        if t.startswith(viejo):
            return nuevo + t[len(viejo):]
    return t


def avisos_ausentes(config):
    """[(papel, texto)] de los volúmenes elegidos que ahora NO aparecen en este PC."""
    res = []
    for p, titulo, _ in PAPELES:
        v = volumen_papel(config, p)
        if v and v.get("origen") and presente(v) is False:
            extra = " (¿disco o pen sin enchufar?)" if p != "origen" else " (¿disco desconectado o es otro PC?)"
            res.append((p, f"«{v['nombre']}» ({titulo.split(' (')[0].lower()}) no aparece ahora{extra}."))
    return res
