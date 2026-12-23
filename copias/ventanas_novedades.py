"""
ventanas_novedades.py — v2.13: ventana «Novedades en el NAS».

Sale DENTRO de «Copia de seguridad», con el volumen ya montado y antes de copiar, solo si hay algo. Una fila por
novedad (qué pasó, archivo, detalle, qué se hará); se elige qué hacer con las filas marcadas. Nada se borra ni se
sustituye sin que lo diga esta ventana; lo que se deja «Ahora no» no se toca en ningún lado.
"""
import threading
import tkinter as tk
from tkinter import ttk

import novedades
import tema


def _tam(b):
    if b is None:
        return "—"
    for u in ("B", "KB", "MB", "GB"):
        if b < 1024 or u == "GB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024.0


def _fecha(x):
    if not x:
        return "—"
    f = novedades.fecha_local(x.get("m"))
    return f"{f:%d-%m-%Y %H:%M}" if f else "?"


class Ventana:
    """Muestra las novedades de UN trabajo y deja elegir. self.resultado = lista o None (cerrada)."""

    def __init__(self, padre, nombre_trabajo, novs):
        px = tema.px
        self.novs = [dict(d) for d in novs]
        self.resultado = None
        self.v = v = tk.Toplevel(padre)
        v.title(f"Novedades en el NAS — {nombre_trabajo}")
        try:
            tema.ajustar_ventana(v, 980, 560)
        except Exception:
            v.geometry("980x560")
        tema.fondo_tk(v)
        v.protocol("WM_DELETE_WINDOW", self.todo_ahora_no)
        cab = ttk.Frame(v, padding=(px(16), px(12), px(16), px(4)))
        cab.pack(fill="x")
        ttk.Label(cab, text=f"Novedades en el NAS · {nombre_trabajo}", style="Titulo.TLabel").pack(anchor="w")
        self.lbl_sub = ttk.Label(cab, text=(
            f"Desde la última copia de este equipo han cambiado cosas en el NAS (desde el móvil u otro aparato): "
            f"{novedades.resumen(self.novs)}. Antes de copiar, elige qué hacer en este PC. Lo que sustituyas o borres "
            "queda guardado en las versiones del NAS; lo que dejes «Ahora no» no se toca y te lo vuelvo a preguntar."),
            style="Sub.TLabel", wraplength=px(920), justify="left")
        self.lbl_sub.pack(anchor="w", pady=(px(2), 0))
        pie = ttk.Frame(v, padding=(px(16), px(6), px(16), px(12)))
        pie.pack(side="bottom", fill="x")
        ttk.Button(pie, text="Ahora no a todo y copiar", command=self.todo_ahora_no).pack(side="right")
        ttk.Button(pie, text="Aplicar y seguir con la copia", style="Acento.TButton",
                   command=self.aplicar).pack(side="right", padx=px(6))
        self.lbl_cuenta = ttk.Label(pie, text="", style="Sub.TLabel")
        self.lbl_cuenta.pack(side="left")
        # opciones para lo marcado
        self.caja_op = ttk.Frame(v, padding=(px(16), px(2), px(16), px(2)))
        self.caja_op.pack(side="bottom", fill="x")
        cuerpo = ttk.Frame(v, padding=(px(16), px(4), px(16), px(4)))
        cuerpo.pack(fill="both", expand=True)
        cols = ("que", "archivo", "pc", "nas", "hago")
        self.t = ttk.Treeview(cuerpo, columns=cols, show="headings", selectmode="extended")
        for c, txt, w in (("que", "Qué pasó", 200), ("archivo", "Archivo", 250), ("pc", "En el PC", 125),
                          ("nas", "En el NAS", 125), ("hago", "Qué se hará", 220)):
            self.t.heading(c, text=txt)
            self.t.column(c, width=px(w), stretch=c in ("archivo", "hago"))
        sb = ttk.Scrollbar(cuerpo, orient="vertical", command=self.t.yview)
        self.t.configure(yscrollcommand=sb.set)
        self.t.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        for i, d in enumerate(self.novs):
            self.t.insert("", "end", iid=str(i), values=self._fila(d))
        self.t.bind("<<TreeviewSelect>>", lambda e: self._opciones())
        if self.novs:
            self.t.selection_set("0")
        self._cuenta()
        try:
            v.transient(padre)
            v.grab_set()
            v.focus_force()
        except tk.TclError:
            pass

    def _fila(self, d):
        pc = d.get("pc")
        nas = d.get("nas")
        archivo = d["r"] + (f"  →  {d['r2']}" if d.get("r2") else "")
        hago = dict(novedades.OPCIONES[d["tipo"]]).get(d["decision"], d["decision"])
        que = ("CONFLICTO: " + d.get("detalle", "").lower()) if d["tipo"] == "conflicto" else novedades.NOMBRE_TIPO[d["tipo"]]
        return (que, archivo,
                f"{_tam(pc['t'])} · {_fecha(pc)}" if pc else "—", f"{_tam(nas['t'])} · {_fecha(nas)}" if nas else "—", hago)

    def _opciones(self):
        for w in self.caja_op.winfo_children():
            w.destroy()
        sel = [int(i) for i in self.t.selection()]
        if not sel:
            ttk.Label(self.caja_op, text="Marca una o varias filas para elegir qué hacer.", style="Sub.TLabel").pack(anchor="w")
            return
        tipos = sorted({self.novs[i]["tipo"] for i in sel}, key=novedades.TIPOS.index)
        tipo = tipos[0]
        nota = f"Para {len([i for i in sel if self.novs[i]['tipo'] == tipo])} fila(s) «{novedades.NOMBRE_TIPO[tipo]}»"
        if len(tipos) > 1:
            nota += " (las de otro tipo marcadas, solo «Ahora no»)"
        ttk.Label(self.caja_op, text=nota + ":", style="Sub.TLabel").pack(anchor="w")
        fila = ttk.Frame(self.caja_op)
        fila.pack(anchor="w", fill="x")
        botones = [(t, (lambda c=clave, tp=tipo: self._poner(c, tp))) for clave, t in novedades.OPCIONES[tipo]]
        if len(tipos) > 1:
            botones.append(("Ahora no a todas las marcadas", lambda: self._poner("ahora_no", None)))
        for i, (texto, orden) in enumerate(botones):   # de dos en dos: caben en pantallas pequeñas
            ttk.Button(fila, text=texto, command=orden).grid(row=i // 2, column=i % 2, sticky="we",
                                                             padx=(0, tema.px(6)), pady=tema.px(2))

    def _poner(self, decision, tipo):
        for i in (int(x) for x in self.t.selection()):
            d = self.novs[i]
            if tipo is None or d["tipo"] == tipo:
                if decision in dict(novedades.OPCIONES[d["tipo"]]):
                    d["decision"] = decision
                    self.t.item(str(i), values=self._fila(d))
        self._cuenta()

    def _cuenta(self):
        n = sum(1 for d in self.novs if d["decision"] != "ahora_no")
        self.lbl_cuenta.config(text=f"{len(self.novs)} novedad(es) · {n} con algo que hacer en el PC")

    def aplicar(self):
        self.resultado = self.novs
        self.v.destroy()

    def todo_ahora_no(self):
        self.resultado = novedades.todo_ahora_no(self.novs)
        self.v.destroy()


def preguntar_desde_hilo(raiz, nombre_trabajo, novs, espera=None):
    """Desde el hilo de la copia: abre la ventana en el hilo de Tk y espera la respuesta."""
    hecho = threading.Event()
    caja = {}

    def abrir():
        try:
            w = Ventana(raiz, nombre_trabajo, novs)
            caja["w"] = w
            raiz.wait_window(w.v)
            caja["r"] = w.resultado
        except Exception as e:
            caja["error"] = str(e)
        finally:
            hecho.set()
    raiz.after(0, abrir)
    hecho.wait(espera)
    if caja.get("r") is None:
        return novedades.todo_ahora_no([dict(d) for d in novs])
    return caja["r"]
