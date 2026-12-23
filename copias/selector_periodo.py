"""
selector_periodo.py — v2.13: el selector de «cada cuánto» de la copia automática (asistente y Ajustes).

Cuatro opciones claras (cada N días / ciertos días de la semana / cada mes o cada N meses / una vez al año), siempre
con hora, y debajo el RESUMEN en texto y la PRÓXIMA copia («el día 17 de cada mes a las 13:00 · próxima: …»).
"""
import tkinter as tk
from tkinter import ttk

import periodo

OPCIONES = [("dias", "Cada día o cada varios días"), ("semanas", "Ciertos días de la semana"),
            ("mes", "Una vez al mes (o cada varios meses)"), ("anual", "Una vez al año")]
DIAS_MES = [str(i) for i in range(1, 29)] + ["último"]


class Selector:
    def __init__(self, padre, p=None, al_cambiar=None, ancho_texto=600):
        self.p0 = periodo.normalizar(p)
        self.al_cambiar = al_cambiar
        self.marco = ttk.Frame(padre)
        p = self.p0
        self.var_tipo = tk.StringVar(value=p["tipo"])
        self.var_cada_d = tk.StringVar(value=str(p.get("cada", 1) if p["tipo"] == "dias" else 1))
        self.var_cada_s = tk.StringVar(value=str(p.get("cada", 1) if p["tipo"] == "semanas" else 1))
        self.var_cada_m = tk.StringVar(value=str(p.get("cada", 1) if p["tipo"] == "mes" else 1))
        dias = p.get("dias_semana") or [0]
        self.vars_dias = [tk.BooleanVar(value=i in dias) for i in range(7)]
        dm = p.get("dia_mes", 1)
        self.var_dia_mes = tk.StringVar(value="último" if dm == 0 else str(dm))
        self.var_mes = tk.StringVar(value=periodo.MESES[p.get("mes", 1) - 1])
        self.var_hora = tk.StringVar(value=p["hora"])

        for clave, texto in OPCIONES:
            ttk.Radiobutton(self.marco, text=texto, value=clave, variable=self.var_tipo,
                            command=self._pintar).pack(anchor="w", pady=1)
        self.detalle = ttk.Frame(self.marco)
        self.detalle.pack(anchor="w", padx=24, pady=(4, 2), fill="x")
        fila_h = ttk.Frame(self.marco)
        fila_h.pack(anchor="w", padx=24, pady=(2, 2))
        ttk.Label(fila_h, text="A las").pack(side="left")
        self.cb_hora = ttk.Combobox(fila_h, textvariable=self.var_hora, width=6, values=periodo.HORAS)
        self.cb_hora.pack(side="left", padx=6)
        ttk.Label(fila_h, text="(si el equipo estaba apagado a esa hora, la copia se hace al encenderlo)",
                  style="Sub.TLabel").pack(side="left")
        self.lbl_resumen = ttk.Label(self.marco, text="", wraplength=ancho_texto, justify="left")
        self.lbl_resumen.pack(anchor="w", pady=(6, 0))
        for v in [self.var_cada_d, self.var_cada_s, self.var_cada_m, self.var_dia_mes, self.var_mes, self.var_hora] + \
                self.vars_dias:
            v.trace_add("write", lambda *_: self._resumen())
        self._pintar()

    def activar(self, si):
        """Activa o desactiva SOLO los controles (las etiquetas y marcos desactivados salen con otro fondo en oscuro)."""
        self.activo = bool(si)
        estado = ["!disabled"] if si else ["disabled"]
        pila = list(self.marco.winfo_children())
        while pila:
            w = pila.pop()
            pila.extend(w.winfo_children())
            if isinstance(w, (ttk.Radiobutton, ttk.Checkbutton, ttk.Spinbox, ttk.Combobox, ttk.Entry, ttk.Button)):
                try:
                    w.state(estado)
                except tk.TclError:
                    pass

    def pack(self, **kw):
        self.marco.pack(**kw)
        return self

    def _pintar(self):
        for w in self.detalle.winfo_children():
            w.destroy()
        t = self.var_tipo.get()
        f = self.detalle
        if t == "dias":
            ttk.Label(f, text="Cada").pack(side="left")
            ttk.Spinbox(f, from_=1, to=365, width=4, textvariable=self.var_cada_d).pack(side="left", padx=6)
            ttk.Label(f, text="día(s)  (1 = todos los días)").pack(side="left")
        elif t == "semanas":
            for i, letra in enumerate(periodo.DIAS):
                ttk.Checkbutton(f, text=letra[:3], variable=self.vars_dias[i]).pack(side="left", padx=(0, 4))
            ttk.Label(f, text="  cada").pack(side="left")
            ttk.Spinbox(f, from_=1, to=52, width=3, textvariable=self.var_cada_s).pack(side="left", padx=6)
            ttk.Label(f, text="semana(s)").pack(side="left")
        elif t == "mes":
            ttk.Label(f, text="El día").pack(side="left")
            ttk.Combobox(f, textvariable=self.var_dia_mes, width=7, state="readonly", values=DIAS_MES).pack(side="left", padx=6)
            ttk.Label(f, text="cada").pack(side="left")
            ttk.Combobox(f, textvariable=self.var_cada_m, width=3, state="readonly",
                         values=[str(x) for x in periodo.CADA_MESES]).pack(side="left", padx=6)
            ttk.Label(f, text="mes(es)").pack(side="left")
        else:
            ttk.Label(f, text="El día").pack(side="left")
            ttk.Combobox(f, textvariable=self.var_dia_mes, width=7, state="readonly", values=DIAS_MES).pack(side="left", padx=6)
            ttk.Label(f, text="de").pack(side="left")
            ttk.Combobox(f, textvariable=self.var_mes, width=11, state="readonly", values=periodo.MESES).pack(side="left", padx=6)
        if not getattr(self, "activo", True):
            self.activar(False)
        self._resumen()

    def valor(self):
        """El periodo elegido (normalizado). Si no ha cambiado nada, conserva la fecha de inicio de antes."""
        t = self.var_tipo.get()
        p = {"tipo": t, "hora": self.var_hora.get()}
        num = lambda v, d=1: int(v.get()) if str(v.get()).strip().isdigit() else d
        if t == "dias":
            p["cada"] = num(self.var_cada_d)
        elif t == "semanas":
            p["cada"] = num(self.var_cada_s)
            p["dias_semana"] = [i for i, v in enumerate(self.vars_dias) if v.get()]
        else:
            dm = self.var_dia_mes.get()
            p["dia_mes"] = 0 if dm == "último" else (int(dm) if dm.isdigit() else 1)
            if t == "mes":
                p["cada"] = num(self.var_cada_m)
            else:
                mes = self.var_mes.get()
                p["mes"] = periodo.MESES.index(mes) + 1 if mes in periodo.MESES else 1
        p["inicio"] = self.p0["inicio"]
        p = periodo.normalizar(p)
        if igual(p, self.p0):
            return dict(self.p0)
        return periodo.con_inicio_nuevo(p)

    def problema(self):
        """Texto del problema si el periodo no vale (p. ej. ningún día marcado), o ""."""
        if self.var_tipo.get() == "semanas" and not any(v.get() for v in self.vars_dias):
            return "Marca al menos un día de la semana."
        h = self.var_hora.get().strip()
        if periodo._hora_ok(h) != h.zfill(5)[:5] or len(h) not in (4, 5):
            return "Escribe la hora como HH:MM (por ejemplo 13:00)."
        return ""

    def _resumen(self):
        try:
            pr = self.problema()
            if pr:
                self.lbl_resumen.config(text="⚠ " + pr)
            else:
                p = self.valor()
                self.lbl_resumen.config(text=f"Resumen: {periodo.texto(p)}.  Próxima copia: {periodo.texto_proxima(p)}.")
        except Exception as e:
            self.lbl_resumen.config(text=f"⚠ {e}")
        if self.al_cambiar:
            try:
                self.al_cambiar()
            except Exception:
                pass


def igual(a, b):
    """¿Mismo periodo (sin mirar la fecha de inicio)?"""
    a, b = dict(periodo.normalizar(a)), dict(periodo.normalizar(b))
    a.pop("inicio", None)
    b.pop("inicio", None)
    return a == b
