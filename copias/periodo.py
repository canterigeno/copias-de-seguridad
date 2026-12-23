"""
periodo.py — CADA CUÁNTO se hace la copia automática.

Antes solo había «cada día a las HH:MM». Ahora, siempre con hora:
    dias      cada N días                                   {"tipo": "dias", "cada": N}
    semanas   ciertos días de la semana, cada N semanas     {"tipo": "semanas", "cada": N, "dias_semana": [0..6]}  (0 = lunes)
    mes       el día X (o el último) de cada mes / N meses  {"tipo": "mes", "cada": N (1, 2, 3, 4, 6), "dia_mes": 1..28 o 0 = último}
    anual     una vez al año, día y mes                     {"tipo": "anual", "dia_mes": 1..28 o 0, "mes": 1..12}
más "hora": "HH:MM" e "inicio": "AAAA-MM-DD" (la fecha desde la que se cuenta; es la StartBoundary de la tarea).

La tarea de Windows lo admite tal cual (CalendarTrigger: ScheduleByDay / ScheduleByWeek / ScheduleByMonth; el anual
es ScheduleByMonth con un solo mes). Se mantiene «StartWhenAvailable»: si el PC estaba apagado, al encenderlo.
Aquí solo hay lógica pura (texto, XML del disparador y próxima copia): se prueba sin Windows.
"""
import datetime

TIPOS = ("dias", "semanas", "mes", "anual")
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
DIAS_CORTOS = ["L", "M", "X", "J", "V", "S", "D"]
DIAS_XML = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]
MESES_XML = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]
CADA_MESES = (1, 2, 3, 4, 6)
HORAS = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]


def _hoy():
    return datetime.date.today()


def _hora_ok(h):
    try:
        hh, mm = (int(x) for x in str(h).split(":")[:2])
        if 0 <= hh < 24 and 0 <= mm < 60:
            return f"{hh:02d}:{mm:02d}"
    except Exception:
        pass
    return "13:00"


def lunes_de(d):
    return d - datetime.timedelta(days=d.weekday())


def normalizar(p=None, hora_vieja=None, hoy=None):
    """Devuelve un periodo válido y completo. Sin periodo (config de antes de la v2.13): cada día a la hora vieja."""
    hoy = hoy or _hoy()
    p = dict(p or {})
    tipo = p.get("tipo") if p.get("tipo") in TIPOS else "dias"
    res = {"tipo": tipo, "hora": _hora_ok(p.get("hora") or hora_vieja or "13:00")}
    try:
        cada = int(p.get("cada", 1))
    except Exception:
        cada = 1
    if tipo == "dias":
        res["cada"] = min(max(cada, 1), 365)
    elif tipo == "semanas":
        res["cada"] = min(max(cada, 1), 52)
        dias = sorted({int(x) for x in (p.get("dias_semana") or []) if str(x).lstrip("-").isdigit() and 0 <= int(x) <= 6})
        res["dias_semana"] = dias or [hoy.weekday()]
    else:
        try:
            dm = int(p.get("dia_mes", hoy.day if hoy.day <= 28 else 0))
        except Exception:
            dm = 1
        res["dia_mes"] = dm if 0 <= dm <= 28 else (0 if dm > 28 else 1)
        if tipo == "mes":
            res["cada"] = cada if cada in CADA_MESES else 1
        else:
            try:
                mes = int(p.get("mes", hoy.month))
            except Exception:
                mes = hoy.month
            res["mes"] = mes if 1 <= mes <= 12 else hoy.month
    try:
        ini = datetime.date.fromisoformat(str(p.get("inicio")))
    except Exception:
        ini = hoy
    if tipo == "semanas":
        ini = lunes_de(ini)   # la semana 0 empieza en lunes (igual que la cuenta de la tarea de Windows)
    res["inicio"] = ini.isoformat()
    return res


def con_inicio_nuevo(p, hoy=None):
    """Al guardar un periodo NUEVO (o cambiado) se cuenta desde hoy."""
    q = dict(p)
    q["inicio"] = (hoy or _hoy()).isoformat()
    return normalizar(q, hoy=hoy)


def meses_de(p):
    """Meses (1..12) en que toca, para «mes» y «anual»."""
    p = normalizar(p)
    if p["tipo"] == "anual":
        return [p["mes"]]
    if p["tipo"] != "mes":
        return list(range(1, 13))
    m0 = datetime.date.fromisoformat(p["inicio"]).month
    return sorted({(m0 - 1 + k * p["cada"]) % 12 + 1 for k in range(12 // p["cada"])})


def _y(lista):
    lista = list(lista)
    if len(lista) <= 1:
        return "".join(lista)
    return ", ".join(lista[:-1]) + " y " + lista[-1]


def _dia_texto(dm):
    return "el último día" if dm == 0 else f"el día {dm}"


def texto(p):
    """Resumen en castellano: «el día 17 de cada mes a las 13:00»."""
    p = normalizar(p)
    h = p["hora"]
    t = p["tipo"]
    if t == "dias":
        return f"cada día a las {h}" if p["cada"] == 1 else f"cada {p['cada']} días a las {h}"
    if t == "semanas":
        if len(p["dias_semana"]) == 7:
            dias = "todos los días"
        else:
            dias = "los " + _y(DIAS[d] + ("" if DIAS[d].endswith("s") else "s") for d in p["dias_semana"])
        if p["cada"] == 1:
            return f"{dias} a las {h}"
        return f"{dias}, cada {p['cada']} semanas, a las {h}"
    if t == "mes":
        if p["cada"] == 1:
            return f"{_dia_texto(p['dia_mes'])} de cada mes a las {h}"
        meses = _y(MESES[m - 1][:3] for m in meses_de(p))
        return f"{_dia_texto(p['dia_mes'])} cada {p['cada']} meses ({meses}) a las {h}"
    mes = MESES[p["mes"] - 1]
    if p["dia_mes"] == 0:
        return f"una vez al año, el último día de {mes}, a las {h}"
    return f"una vez al año, el {p['dia_mes']} de {mes}, a las {h}"


def _ultimo_dia(d):
    sig = (d.replace(day=28) + datetime.timedelta(days=4))
    return (sig - datetime.timedelta(days=sig.day)).day


def toca_el_dia(p, d):
    """¿Ese día (date) hay copia?"""
    p = normalizar(p)
    ini = datetime.date.fromisoformat(p["inicio"])
    if d < ini:
        return False
    t = p["tipo"]
    if t == "dias":
        return (d - ini).days % p["cada"] == 0
    if t == "semanas":
        semanas = (lunes_de(d) - lunes_de(ini)).days // 7
        return d.weekday() in p["dias_semana"] and semanas % p["cada"] == 0
    if d.month not in meses_de(p):
        return False
    return d.day == p["dia_mes"] if p["dia_mes"] else d.day == _ultimo_dia(d)


def proxima(p, ahora=None):
    """Fecha y hora (datetime) de la próxima copia programada, o None."""
    p = normalizar(p)
    ahora = ahora or datetime.datetime.now()
    hh, mm = (int(x) for x in p["hora"].split(":"))
    d = max(ahora.date(), datetime.date.fromisoformat(p["inicio"]))
    for _ in range(366 * 3):
        if toca_el_dia(p, d):
            cuando = datetime.datetime.combine(d, datetime.time(hh, mm))
            if cuando > ahora:
                return cuando
        d += datetime.timedelta(days=1)
    return None


def texto_proxima(p, ahora=None):
    c = proxima(p, ahora)
    if not c:
        return ""
    ahora = ahora or datetime.datetime.now()
    if c.date() == ahora.date():
        dia = "hoy"
    elif c.date() == ahora.date() + datetime.timedelta(days=1):
        dia = "mañana"
    else:
        dia = f"el {DIAS[c.weekday()]} {c.day} de {MESES[c.month - 1]}" + (f" de {c.year}" if c.year != ahora.year else "")
    return f"{dia} a las {c:%H:%M}"


def xml_disparador(p):
    """<CalendarTrigger> de la tarea de Windows para ese periodo."""
    p = normalizar(p)
    inicio = f"{p['inicio']}T{p['hora']}:00"
    t = p["tipo"]
    if t == "dias":
        sched = f"<ScheduleByDay><DaysInterval>{p['cada']}</DaysInterval></ScheduleByDay>"
    elif t == "semanas":
        dias = "".join(f"<{DIAS_XML[d]} />" for d in p["dias_semana"])
        sched = (f"<ScheduleByWeek><DaysOfWeek>{dias}</DaysOfWeek>"
                 f"<WeeksInterval>{p['cada']}</WeeksInterval></ScheduleByWeek>")
    else:
        dia = "Last" if p["dia_mes"] == 0 else str(p["dia_mes"])
        meses = "".join(f"<{MESES_XML[m - 1]} />" for m in meses_de(p))
        sched = (f"<ScheduleByMonth><DaysOfMonth><Day>{dia}</Day></DaysOfMonth>"
                 f"<Months>{meses}</Months></ScheduleByMonth>")
    return (f"<CalendarTrigger><StartBoundary>{inicio}</StartBoundary><Enabled>true</Enabled>"
            f"{sched}</CalendarTrigger>")


def de_config(config):
    """El periodo guardado en config.json (o el de antes: cada día a «hora_automatica»)."""
    return normalizar(config.get("periodo_automatico"), config.get("hora_automatica"))
