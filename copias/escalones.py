"""
escalones.py — Qué versiones antiguas se quedan (v2.16, reglas de Rafael del 2026-12-13):
  * último mes (31 días): todas;
  * de ahí a 6 meses (183 días): una por mes natural;
  * más viejas: una por semestre natural, para siempre.
De cada grupo se queda la PRIMERA. Cada _versiones/<sello> guarda lo que ESA pasada cambió o borró, así que las demás
del grupo se juntan en ella sin pisar lo que ya tiene (lo más antiguo manda). Aquí solo se decide; mueve motor.py.
"""
import datetime
import re

DIAS_TODAS = 31
DIAS_MENSUAL = 183
FORMATO = "%Y-%m-%d_%H%M%S"


def _grupo(fecha, ahora):
    edad = ahora - fecha
    if edad <= datetime.timedelta(days=DIAS_TODAS):
        return None
    if edad <= datetime.timedelta(days=DIAS_MENSUAL):
        return ("mes", fecha.year, fecha.month)
    return ("semestre", fecha.year, (fecha.month + 5) // 6)


def _fechas(sellos):
    res = []
    for s in sellos:
        try:
            res.append((datetime.datetime.strptime(s, FORMATO), s))
        except ValueError:
            continue
    return sorted(res)


def plan(sellos, ahora):
    """[(sello que se quita, sello en el que se junta)], del más viejo al más nuevo."""
    primero, res = {}, []
    for fecha, s in _fechas(set(sellos)):
        g = _grupo(fecha, ahora)
        if g is None:
            continue
        if g in primero:
            res.append((s, primero[g]))
        else:
            primero[g] = s
    return res


def zips_que_sobran(rutas, ahora):
    """_nombres_largos/<carpeta>/<sello>.zip: cada ZIP está completo, así que los que sobran se borran sin juntar nada.
    El más nuevo de cada carpeta no se toca nunca."""
    por = {}
    for r in rutas:
        m = re.match(r"^(.*?)([^/]+)\.zip$", r)
        if m:
            por.setdefault(m.group(1), []).append(m.group(2))
    res = []
    for carpeta, sellos in por.items():
        validos = [s for _f, s in _fechas(sellos)]
        res += [f"{carpeta}{s}.zip" for s, _a in plan(validos, ahora) if s != validos[-1]]
    return res
