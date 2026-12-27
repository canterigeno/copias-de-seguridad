"""
ventanas_locales.py — v2.7: ventanas de los volúmenes VeraCrypt y de las
copias LOCALES que sustituyen al «copias_de_seguridad_1.5.BAT».

  * CopiasLocales: lista de trabajos locales (los del .bat ya hechos y editables) + «Copiar entre carpetas (una vez)».
  * Previa: VISTA PREVIA obligatoria (origen y destino con nombres claros, qué copia / sustituye / quitaría, tamaños,
    frenos) y solo entonces «Copiar ahora».
  * EditarTrabajo y EditarVolumen: diálogos de edición.
  * tarjeta_volumenes(): tarjeta de Ajustes con la lista de volúmenes y la contraseña de VeraCrypt.
"""
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, messagebox

import automatico
import espejo
import locales
import tema
import veracrypt

MODOS = {"copiar": "Copiar sin borrar", "espejo": "Espejo (lo quitado va a versiones)",
         "dos_sentidos": "Sincronizar en los dos sentidos"}
ACCION = {"nuevo": "nuevo", "sustituye": "sustituye", "quita": "se quitaría (→ versiones)"}


def _app_mod(app):
    import sys
    return sys.modules[type(app).__module__]


def _ventana(app, titulo, ancho, alto):
    v = tk.Toplevel(app.raiz)
    v.title(titulo)
    tema.fondo_tk(v)
    tema.ajustar_ventana(v, ancho, alto)
    if app.raiz.winfo_viewable():
        v.transient(app.raiz)
    return v


# =====================================================================================================
class CopiasLocales:
    def __init__(self, app):
        self.app = app
        px = tema.px
        v = self.v = _ventana(app, "Copias locales (discos, pen y carpetas)", 920, 560)
        self.avisar = lambda t, x: messagebox.showinfo(t, x, parent=self.v)
        self.preguntar = lambda t, x: messagebox.askyesno(t, x, parent=self.v)
        cab = ttk.Frame(v, padding=(px(18), px(12), px(18), px(4)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Copias locales", "copias", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        tema.envolver(ttk.Label(cab, text="Entre los discos del PC, el disco de respaldo y el pen, o entre dos carpetas "
                                "cualesquiera. Siempre con vista previa antes de copiar; el espejo NUNCA borra: lo que "
                                f"quitaría va a «{espejo.CARPETA_VERSIONES}» dentro del destino.", style="Sub.TLabel",
                                wraplength=px(820), justify="left"), cab, px(40)).pack(anchor="w")
        # pie en dos renglones (los seis botones en uno solo no cabían con la escala alta)
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(12)))
        pie.pack(side="bottom", fill="x")
        fila = ttk.Frame(pie)
        fila.pack(fill="x")
        tema.boton(fila, "Vista previa y copiar…", "montar", "Acento.TButton", command=self.previa).pack(side="left")
        ttk.Button(fila, text="Cerrar", command=v.destroy).pack(side="right")
        ttk.Button(fila, text="Copiar entre carpetas (una vez)…", command=self.una_vez).pack(side="right", padx=px(6))
        fila2 = ttk.Frame(pie)
        fila2.pack(fill="x", pady=(px(6), 0))
        ttk.Button(fila2, text="Nuevo…", style="Mini.TButton", command=self.nuevo).pack(side="left")
        ttk.Button(fila2, text="Editar…", style="Mini.TButton", command=self.editar).pack(side="left", padx=px(4))
        ttk.Button(fila2, text="Quitar", style="Mini.TButton", command=self.quitar).pack(side="left")
        self.lbl_estado = ttk.Label(fila2, text="", style="Sub.TLabel")
        self.lbl_estado.pack(side="left", padx=px(10))
        cols = ("modo", "ruta", "ultima")
        self.tabla = ttk.Treeview(v, columns=cols, selectmode="browse", height=4)
        self.tabla.heading("#0", text="Trabajo")
        for c, t, w in zip(cols, ("Modo", "Origen → destino", "Última vez"), (190, 360, 150)):
            self.tabla.heading(c, text=t)
            self.tabla.column(c, width=px(w))
        self.tabla.column("#0", width=px(200))
        self.tabla.pack(fill="both", expand=True, padx=px(18), pady=px(6))
        self.tabla.bind("<Double-1>", lambda e: self.previa())
        self.pintar()

    def trabajos(self):
        return self.app.config.setdefault("trabajos_locales", [])

    def pintar(self):
        est = self.app.estado_locales()
        self.tabla.delete(*self.tabla.get_children())
        for i, t in enumerate(self.trabajos()):
            u = (est.get("ultimas") or {}).get(t["nombre"]) or {}
            ult = (u.get("fecha", "").replace("T", " ")[:16] + ("" if u.get("ok", True) else " (con fallos)")) if u else "nunca"
            sentido = " ↔ " if t.get("modo") == "dos_sentidos" else " → "
            ruta = locales.texto_ruta(self.app.config, t["origen"]) + sentido + locales.texto_ruta(self.app.config, t["destino"])
            nombre = t["nombre"] + ("   [disco de respaldo: solo a mano]" if t.get("disco_t") else "")
            self.tabla.insert("", "end", iid=str(i), text=nombre, values=(MODOS.get(t.get("modo"), "?"), ruta, ult))

    def elegido(self):
        s = self.tabla.selection()
        return int(s[0]) if s else None

    def elegir(self, nombre):
        for i, t in enumerate(self.trabajos()):
            if t["nombre"] == nombre:
                self.tabla.selection_set(str(i))
                return i
        return None

    def previa(self, trabajo=None):
        if trabajo is None:
            i = self.elegido()
            if i is None:
                self.avisar("Copias locales", "Elige un trabajo de la lista.")
                return None
            trabajo = self.trabajos()[i]
        p = Previa(self.app, trabajo, al_acabar=self.pintar)
        self.ultima_previa = p
        return p

    def nuevo(self):
        EditarTrabajo(self.app, None, self._guardar)

    def editar(self):
        i = self.elegido()
        if i is None:
            return
        EditarTrabajo(self.app, dict(self.trabajos()[i]), lambda t: self._guardar(t, i))

    def _guardar(self, t, i=None):
        ts = self.trabajos()
        if t.get("disco_t"):
            for x in ts:
                x.pop("disco_t", None)
        if i is None:
            ts.append(t)
        else:
            ts[i] = t
        _app_mod(self.app).escribir_config(self.app.config)
        self.pintar()
        self.app.refrescar_discos()

    def quitar(self):
        i = self.elegido()
        if i is None:
            return
        if self.preguntar("Quitar trabajo", f"¿Quitar «{self.trabajos()[i]['nombre']}» de la lista? (No se borra ningún archivo.)"):
            self.trabajos().pop(i)
            _app_mod(self.app).escribir_config(self.app.config)
            self.pintar()
            self.app.refrescar_discos()

    def una_vez(self):
        EditarTrabajo(self.app, {"nombre": "Copia entre carpetas", "modo": "copiar", "origen": "", "destino": ""},
                      lambda t: self.previa(t), una_vez=True)


# =====================================================================================================
class EditarTrabajo:
    def __init__(self, app, trabajo, al_guardar, una_vez=False):
        self.app, self.al_guardar = app, al_guardar
        t = trabajo or {"nombre": "", "modo": "copiar", "origen": "", "destino": ""}
        px = tema.px
        v = self.v = _ventana(app, "Copia entre carpetas" if una_vez else ("Editar trabajo" if trabajo else "Nuevo trabajo"), 740, 480)
        # el pie con los botones va primero y pegado abajo: siempre se ve; el resto se desplaza si no cabe
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(14)))
        pie.pack(side="bottom", fill="x")
        despl = tema.Desplazable(v, padding=px(18))
        despl.pack(fill="both", expand=True)
        caja = despl.interior
        self.var_nombre = tk.StringVar(value=t.get("nombre", ""))
        self.var_o = tk.StringVar(value=t.get("origen", ""))
        self.var_d = tk.StringVar(value=t.get("destino", ""))
        self.var_modo = tk.StringVar(value=t.get("modo", "copiar"))
        self.var_t = tk.BooleanVar(value=bool(t.get("disco_t")))
        vols = [f"vol:{x['nombre']}" for x in locales.volumenes(app.config)]
        fila = 0
        if not una_vez:
            ttk.Label(caja, text="Nombre:").grid(row=0, column=0, sticky="w", pady=4)
            ttk.Entry(caja, textvariable=self.var_nombre).grid(row=0, column=1, columnspan=2, sticky="we", pady=4)
            fila = 1
        for i, (txt, var) in enumerate((("Origen:", self.var_o), ("Destino:", self.var_d))):
            ttk.Label(caja, text=txt).grid(row=fila + i, column=0, sticky="w", pady=4)
            cb = ttk.Combobox(caja, textvariable=var, values=vols)
            cb.grid(row=fila + i, column=1, sticky="we", pady=4)
            ttk.Button(caja, text="Carpeta…", command=lambda var=var: self._carpeta(var)).grid(row=fila + i, column=2, padx=(6, 0))
        nota = ttk.Label(caja, text="«vol:Nombre\\carpeta» = carpeta dentro de un volumen VeraCrypt de Ajustes (se monta solo "
                         "si hace falta y se desmonta al acabar).", style="Sub.TLabel", wraplength=px(640), justify="left")
        nota.grid(row=fila + 2, column=0, columnspan=3, sticky="w")
        despl.al_cambiar_ancho = lambda a: nota.config(wraplength=max(px(200), a - px(50)))
        marco = ttk.Frame(caja)
        marco.grid(row=fila + 3, column=0, columnspan=3, sticky="w", pady=(10, 0))
        for val, txt in MODOS.items():
            ttk.Radiobutton(marco, text=txt, value=val, variable=self.var_modo).pack(anchor="w", pady=2)
        if not una_vez:
            ttk.Checkbutton(caja, text="Es la copia al DISCO DE RESPALDO: solo cuando la pida yo, con su aviso en el inicio",
                            variable=self.var_t).grid(row=fila + 4, column=0, columnspan=3, sticky="w", pady=(10, 0))
        caja.columnconfigure(1, weight=1)
        ttk.Button(pie, text="Cancelar", command=v.destroy).pack(side="right")
        ttk.Button(pie, text="Vista previa…" if una_vez else "Guardar", style="Acento.TButton",
                   command=self.guardar).pack(side="right", padx=px(6))
        self.lbl = tema.envolver(ttk.Label(pie, text="", style="Aviso.TLabel", wraplength=px(380), justify="left"), pie, px(260))
        self.lbl.pack(side="left", fill="x", expand=True)
        self.una_vez = una_vez

    def _carpeta(self, var):
        d = filedialog.askdirectory(parent=self.v)
        if d:
            var.set(os.path.normpath(d))

    def guardar(self):
        t = {"nombre": self.var_nombre.get().strip() or "Copia entre carpetas", "modo": self.var_modo.get(),
             "origen": self.var_o.get().strip(), "destino": self.var_d.get().strip()}
        if not t["origen"] or not t["destino"]:
            self.lbl.config(text="Faltan el origen o el destino.")
            return
        if t["origen"].rstrip("\\").lower() == t["destino"].rstrip("\\").lower():
            self.lbl.config(text="El origen y el destino son el mismo.")
            return
        if self.var_t.get():
            t["disco_t"] = True
            t["solo_a_mano"] = True
        self.resultado = t
        self.v.destroy()
        self.al_guardar(t)


# =====================================================================================================
class Previa:
    """Vista previa + confirmación + copia. Monta lo necesario y lo desmonta al cerrar/acabar."""

    def __init__(self, app, trabajo, al_acabar=None, auto=False, clave=None):
        # v2.8: auto=True (flujo «Copia de seguridad» al disco): si no hay nada que revisar, copia SOLA tras la previa.
        self.app, self.trabajo, self.al_acabar, self.auto = app, dict(trabajo), al_acabar, auto
        self.plan, self.resultado = None, None
        self.cancelar_copia = False
        self.estado = app.estado_locales()
        self.n_pen_a_pc = 0
        if clave is None:
            clave = app.clave_veracrypt()
        self.sesion = locales.Sesion(app.config, self.estado, clave, app.log, app.montados)
        px = tema.px
        v = self.v = _ventana(app, f"Vista previa — {trabajo['nombre']}", 980, 660)
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.avisar = lambda t, x: messagebox.showinfo(t, x, parent=self.v)
        cab = ttk.Frame(v, padding=(px(18), px(12), px(18), px(4)))
        cab.pack(fill="x")
        ttk.Label(cab, text=trabajo["nombre"], style="Titulo.TLabel").pack(anchor="w")
        modo = MODOS.get(trabajo.get("modo"), "?")
        sentido = "  ↔  " if trabajo.get("modo") == "dos_sentidos" else "  →  "
        self.lbl_ruta = tema.envolver(ttk.Label(
            cab, text=f"{modo}:   {locales.texto_ruta(app.config, trabajo['origen'])}{sentido}"
                      f"{locales.texto_ruta(app.config, trabajo['destino'])}",
            style="Negrita.TLabel", wraplength=px(900), justify="left"), cab, px(40))
        self.lbl_ruta.pack(anchor="w", pady=(px(4), 0))
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(12)))
        pie.pack(side="bottom", fill="x")
        self.var_permiso = tk.BooleanVar(value=False)
        self.chk = ttk.Checkbutton(pie, text="Lo he revisado: es el disco correcto y quiero seguir igualmente",
                                   variable=self.var_permiso, command=self._botones)
        self.var_pen = tk.BooleanVar(value=False)
        self.lbl_pen = tema.envolver(ttk.Label(pie, text="", style="Letrero.Mal.TLabel", wraplength=px(900), justify="left"),
                                     pie, px(70))
        self.chk_pen = ttk.Checkbutton(pie, text="Sí: quiero traer esos archivos DEL PEN AL PC",
                                       variable=self.var_pen, command=self._botones)
        self.barra = ttk.Progressbar(pie, mode="determinate", maximum=1000)
        self.lbl_estado = tema.envolver(ttk.Label(pie, text="Preparando la vista previa (montando y comparando)…",
                                                  style="Sub.TLabel", wraplength=px(900), justify="left"), pie, px(40))
        self.lbl_estado.pack(side="top", fill="x")
        fila = ttk.Frame(pie)
        fila.pack(side="bottom", fill="x", pady=(px(6), 0))
        self.b_copiar = tema.boton(fila, "Copiar ahora", "montar", "Acento.TButton", command=self.copiar)
        self.b_copiar.pack(side="right")
        self.b_copiar.state(["disabled"])
        self.b_cerrar = ttk.Button(fila, text="Cancelar", command=self.cerrar)
        self.b_cerrar.pack(side="right", padx=px(6))
        cuerpo = ttk.Frame(v, padding=(px(18), px(4)))
        cuerpo.pack(fill="both", expand=True)
        self.lbl_resumen = tema.envolver(ttk.Label(cuerpo, text="", justify="left", wraplength=px(900)), cuerpo, px(40))
        self.lbl_resumen.pack(anchor="w", fill="x")
        self.lbl_frenos = tema.envolver(ttk.Label(cuerpo, text="", style="Aviso.TLabel", justify="left", wraplength=px(900)),
                                        cuerpo, px(40))
        self.lbl_frenos.pack(anchor="w", fill="x", pady=(px(4), 0))
        cols = ("accion", "tam", "hacia")
        self.lista = ttk.Treeview(cuerpo, columns=cols, height=3)
        self.lista.heading("#0", text="Archivo")
        for c, t, w in zip(cols, ("Qué pasa", "Tamaño", "Hacia"), (190, 90, 220)):
            self.lista.heading(c, text=t)
            self.lista.column(c, width=px(w))
        self.lista.column("#0", width=px(400))
        self.lista.tag_configure("conflicto", background=tema.C["aviso_fondo"])
        self.lista.tag_configure("quita", background=tema.C["mal_fondo"])
        self.lista.pack(fill="both", expand=True, pady=(6, 0))
        self.hecho = False
        threading.Thread(target=self._planificar, daemon=True).start()
        self._mirar()

    def _planificar(self):
        try:
            self.plan, self.o, self.d = locales.planificar(self.app.config, self.estado, self.trabajo, self.sesion)
        except Exception as e:
            self.plan = espejo.Plan(self.trabajo.get("modo"), "", "")
            self.plan.frenos = [(f"No se pudo preparar: {e}", True)]
        self.hecho = True

    def _mirar(self):
        if not self.hecho:
            self.v.after(150, self._mirar)
            return
        self._pintar()

    def esperar(self, tope=600):
        """Para las pruebas: espera a que termine la vista previa o la copia."""
        import time
        fin = time.time() + tope
        while time.time() < fin:
            self.app.raiz.update()
            # v2.8: espera también a que se PINTE la previa y a que acabe _fin (antes había carrera en las pruebas)
            if self.hecho and not getattr(self, "copiando", False) and not getattr(self, "auto_pendiente", False) and \
                    getattr(self, "pintado", False) and (not getattr(self, "copia_iniciada", False) or getattr(self, "fin_pintado", False)):
                self.app.raiz.update()
                return True
            time.sleep(0.05)
        return False

    def _nombres(self):
        def n(ruta, real):
            nombre, _ = locales.partir(ruta)
            ident = veracrypt.identidad(real[:1]) if real and len(real) >= 2 and real[1] == ":" else None
            et = f" «{ident['etiqueta']}»" if ident and ident.get("etiqueta") else ""
            return (nombre or real or ruta) + (f" ({real[:2]}{et})" if real else "")
        return n(self.trabajo["origen"], getattr(self, "o", None)), n(self.trabajo["destino"], getattr(self, "d", None))

    def _ofrecer_carpeta_pen(self):
        """2.16.1: falta la carpeta en el pen → preguntar; si dice que sí, se crea y se rehace la vista previa."""
        d = locales.carpeta_pen_por_crear(self.trabajo, self.plan, getattr(self, "o", None), getattr(self, "d", None))
        if not d or getattr(self, "preguntado_carpeta", False):
            return False
        self.preguntado_carpeta = True
        if not messagebox.askyesno("Falta la carpeta en el pen",
                                   f"El pen está puesto, pero no tiene la carpeta «{d}».\n\n¿La creo y sigo?",
                                   parent=self.v):
            return False
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            self.avisar("Falta la carpeta en el pen", f"No pude crear «{d}»: {e}")
            return False
        self.app.log(f"Creada la carpeta «{d}» en el pen.")
        self.hecho = False
        threading.Thread(target=self._planificar, daemon=True).start()
        self._mirar()
        return True

    def _pintar(self):
        if self._ofrecer_carpeta_pen():
            return
        p = self.plan
        no, nd = self._nombres()
        self.lbl_resumen.config(text="\n".join(p.resumen(no, nd) + p.avisos))
        if p.frenos:
            self.lbl_frenos.config(text="\n".join(("⛔ " if d else "⚠ ") + t for t, d in p.frenos))
        for o in p.ops[:3000]:
            accion, rel, de, a, tam, conf = o
            hacia = (nd if a == p.destino else no) if p.modo == "dos_sentidos" else ""
            txt = ("CONFLICTO: gana el más nuevo; " if conf else "") + ACCION[accion]
            self.lista.insert("", "end", text=rel.replace("/", "\\"), values=(txt, espejo.tam_texto(tam), hacia),
                              tags=("conflicto",) if conf else (("quita",) if accion == "quita" else ()))
        if len(p.ops) > 3000:
            self.lista.insert("", "end", text=f"… y {len(p.ops) - 3000} más")
        if p.duro:
            self.lbl_estado.config(text="✗ NO SE HA COPIADO NADA: frenado por seguridad (motivo arriba).", style="Aviso.TLabel")
            self.b_cerrar.config(text="Cerrar")
            avisos = self.sesion.cerrar()  # v2.8: desmonta YA lo que montó (aunque no se cierre la ventana)
            if avisos:
                self.lbl_frenos.config(text=self.lbl_frenos.cget("text") + "\n" + "\n".join(avisos))
            self.app.refrescar_discos()
        elif not p.ops:
            if not p.frenos:
                # comprobado que ya está igual: cuenta como copia hecha hoy (para el letrero del disco T)
                self.resultado = {"ok": True, "copiados": 0, "apartados": 0, "fallos": [], "mal_comprobados": [],
                                  "versiones": []}
                try:
                    locales.apuntar_hecho(self.estado, self.trabajo, p, self.resultado, self.sesion)
                    self.app.guardar_estado_locales(self.estado)
                    self.app.refrescar_discos()
                except Exception as e:
                    self.app.log(f"No pude apuntar la copia local: {e}")
            self.lbl_estado.config(text="✓ Ya está todo igual (comprobado ahora): no hay nada que copiar.", style="Bien.TLabel")
            self.b_cerrar.config(text="Cerrar")
            for a in self.sesion.cerrar():  # v2.8: nada que hacer → desmonta ya lo que montó
                self.lbl_frenos.config(text=a)
            self.app.refrescar_discos()
        else:
            if p.necesita_permiso:
                self.chk.pack(side="top", anchor="w", pady=(4, 0))
            if p.modo == "dos_sentidos" and self.trabajo.get("pen"):
                n, b = p.cuenta(None, p.origen)
                self.n_pen_a_pc = n
                if n:
                    no, _nd = self._nombres()
                    self.lbl_pen.config(text=f"⚠ ATENCIÓN: {n} archivo(s) ({espejo.tam_texto(b)}) van DEL PEN AL PC ({no}). "
                                             "Lo que sustituyan en el PC NO se pierde: va a _versiones_copias. "
                                             "Si no esperabas cambios en el pen, cancela y revisa.")
                    self.lbl_pen.pack(side="top", fill="x", pady=(4, 0))
                    self.chk_pen.pack(side="top", anchor="w", pady=(2, 0))
            self.lbl_estado.config(text="Revisa la lista y pulsa «Copiar ahora». No se ha tocado nada todavía.", style="Sub.TLabel")
        self._botones()
        if self.auto and p is not None and not p.duro and p.ops and not p.necesita_permiso and not self.n_pen_a_pc:
            self.lbl_estado.config(text="Copiando sola (no hay nada que revisar)…", style="Sub.TLabel")
            self.auto_pendiente = True
            self.v.after(300, self._copiar_auto)
        self.pintado = True

    def _botones(self):
        p = self.plan
        ok = p is not None and not p.duro and bool(p.ops) and (not p.necesita_permiso or self.var_permiso.get()) and \
            (not self.n_pen_a_pc or self.var_pen.get())
        self.b_copiar.state(["!disabled"] if ok and not getattr(self, "copiando", False) else ["disabled"])

    def _copiar_auto(self):
        self.auto_pendiente = False
        self.app.log("Copia al disco: sin nada que revisar, copia sola.")
        self.copiar()

    def copiar(self):
        if str(self.b_copiar.cget("state")) == "disabled" or "disabled" in self.b_copiar.state():
            return
        if not self.app.cerrojo.coger():
            self.app.log("Copia local NO empezada: hay otra copia en marcha.")
            self.lbl_estado.config(text="✗ No empezada: hay otra copia en marcha (la automática o esta ventana). Espera a que acabe.", style="Aviso.TLabel")
            self.avisar("Ocupado", "Hay otra copia en marcha (la automática o esta ventana). Espera a que acabe.")
            return
        self.copiando = True
        self.copia_iniciada, self.fin_pintado = True, False
        self.hecho = False
        self._botones()
        self.barra.pack(side="top", fill="x", pady=(4, 0))
        self.b_cerrar.config(text="Parar copia")
        self.lbl_estado.config(text="Copiando…", style="Sub.TLabel")
        self.parado_por_ti = False
        # v2.10: %, GB y archivos copiados / total, velocidad y tiempo restante
        n_total = sum(1 for o in self.plan.ops if o[0] != "quita")
        prog = {"b": 0, "t": 1, "r": "", "n": 0, "t0": time.monotonic()}

        def progreso(b, t, rel):
            prog.update(b=b, t=t, r=rel, n=prog["n"] + 1)

        def h():
            try:
                self.resultado = espejo.ejecutar(self.plan, progreso, lambda: self.cancelar_copia, self.app.log)
                locales.apuntar_hecho(self.estado, self.trabajo, self.plan, self.resultado, self.sesion)
                self.app.guardar_estado_locales(self.estado)
            except Exception as e:
                self.resultado = {"ok": False, "fallos": [str(e)], "copiados": 0, "apartados": 0, "mal_comprobados": [],
                                  "versiones": []}
            finally:
                self.app.cerrojo.soltar()
                self.hecho = True

        def mirar():
            if not self.hecho:
                self.barra.config(value=int(1000 * prog["b"] / max(1, prog["t"])))
                if not self.cancelar_copia:
                    self.lbl_estado.config(text=texto_progreso_local(prog["b"], prog["t"], prog["n"], n_total,
                                                                     time.monotonic() - prog["t0"], prog["r"]))
                self.v.after(200, mirar)
                return
            self.copiando = False
            self._fin()
        threading.Thread(target=h, daemon=True).start()
        mirar()

    def _fin(self):
        r = self.resultado
        self.barra.config(value=1000 if r["ok"] else self.barra.cget("value"))
        partes = [f"{r['copiados']} copiados", f"{r['apartados']} apartados a versiones"]
        if r.get("versiones"):
            partes.append("versiones en " + ", ".join(r["versiones"]))
        if self.cancelar_copia:
            self.app.log(f"Copia local «{self.trabajo['nombre']}» PARADA POR TI: quedó INCOMPLETA ("
                         + "; ".join(partes) + "); se desmonta lo que montó la app.")
            self.lbl_estado.config(text="Parada por ti: la copia quedó INCOMPLETA. Lo copiado hasta ahí queda bien ("
                                   + "; ".join(partes) + "); lo demás, la próxima vez.", style="Aviso.TLabel")
        elif r["ok"]:
            self.lbl_estado.config(text="✓ Hecho y comprobado: " + "; ".join(partes) + ".", style="Bien.TLabel")
        else:
            malos = r.get("fallos", [])[:3] + [f"no coincide: {x}" for x in r.get("mal_comprobados", [])[:3]]
            self.lbl_estado.config(text="✗ Terminado con problemas: " + "; ".join(partes + malos), style="Aviso.TLabel")
        self.b_cerrar.config(text="Cerrar")
        avisos = self.sesion.cerrar()
        if avisos:
            self.lbl_frenos.config(text="\n".join(avisos))
        if self.al_acabar:
            try:
                self.al_acabar()
            except tk.TclError:
                pass
        self.app.refrescar_discos()
        self.fin_pintado = True

    def cerrar(self, confirmar=True):
        if getattr(self, "copiando", False):
            if self.cancelar_copia:
                return
            if confirmar and not messagebox.askyesno(
                    "Parar copia", "¿Seguro que quieres parar? La copia quedará incompleta.\n\nLo que ya se ha copiado "
                    "queda bien guardado; lo que falta se copiará la próxima vez. La app desmonta los volúmenes "
                    "VeraCrypt que montó para esta copia.", icon="warning", default="no", parent=self.v):
                return
            self.cancelar_copia = True
            self.parado_por_ti = True
            self.lbl_estado.config(text="Parando al acabar el archivo actual (y desmontando lo que montó la app)…")
            return
        avisos = self.sesion.cerrar()
        if avisos:
            messagebox.showwarning("Desmontar", "\n".join(avisos), parent=self.v)
        self.app.refrescar_discos()
        self.v.destroy()


def texto_progreso_local(hecho_b, total_b, n, n_total, segundos, rel=""):
    """v2.10: «Copiando 45 % · 1,20 GB de 3,40 GB · 120 de 800 archivos · 12,0 MB/s · quedan 3 min · archivo»."""
    pct = 100.0 * hecho_b / max(1, total_b)
    partes = [f"Copiando {pct:.0f} %", f"{espejo.tam_texto(hecho_b)} de {espejo.tam_texto(total_b)}",
              f"{n} de {n_total} archivos"]
    if segundos >= 2 and hecho_b > 0:
        vel = hecho_b / segundos
        partes.append(espejo.tam_texto(vel) + "/s")
        eta = int(max(0, total_b - hecho_b) / vel)
        partes.append("quedan " + (f"{eta} s" if eta < 60 else f"{eta // 60} min" if eta < 3600
                                   else f"{eta // 3600} h {eta % 3600 // 60} min"))
    return " · ".join(partes) + (f"\n{rel[-90:]}" if rel else "")


# =====================================================================================================
# v2.8: elegir volúmenes SIN teclear IDs.
class ElegirVolumen:
    """«Buscar volúmenes VeraCrypt»: lista lo que hay en ESTE PC (particiones que Windows no sabe leer y archivos
    contenedor), o un contenedor buscado a mano; se elige uno, su letra y su papel. Se guarda en el config.json de
    este PC. 'buscar' (pruebas): función que devuelve la lista de candidatos."""

    def __init__(self, app, al_guardar, papel=None, vol=None, buscar=None, auto_buscar=True):
        self.app, self.al_guardar, self.papel_ini, self.vol = app, al_guardar, papel, dict(vol or {})
        self.buscar_fn = buscar
        self.candidatos = []
        self.buscando = False
        titulo = "Elegir volumen VeraCrypt" + (f" — {locales.NOMBRE_PAPEL.get(papel, '')}" if papel else "")
        px = tema.px
        v = self.v = _ventana(app, titulo, 940, 640)
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(14)))
        pie.pack(side="bottom", fill="x")
        ttk.Button(pie, text="Cancelar", command=v.destroy).pack(side="right")
        self.b_guardar = ttk.Button(pie, text="Guardar", style="Acento.TButton", command=self.guardar)
        self.b_guardar.pack(side="right", padx=px(6))
        self.lbl = tema.envolver(ttk.Label(pie, text="", style="Aviso.TLabel", wraplength=px(600), justify="left"), pie, px(260))
        self.lbl.pack(side="left", fill="x", expand=True)
        # lo de abajo (letra, papel y nombre) va ANTES que la lista y pegado abajo: siempre se ve aunque la ventana sea baja
        g = ttk.Frame(v, padding=(px(18), px(4), px(18), px(4)))
        g.pack(side="bottom", fill="x")
        caja = ttk.Frame(v, padding=(px(18), px(12), px(18), px(4)))
        caja.pack(fill="both", expand=True)
        tema.envolver(ttk.Label(caja, text="1. Elige el volumen cifrado de la lista (lo que la app ha encontrado en este PC):",
                                style="Seccion.TLabel", wraplength=px(880), justify="left"), caja, px(40)).pack(anchor="w")
        fila = ttk.Frame(caja)
        fila.pack(fill="x", pady=(px(4), px(4)))
        self.b_buscar = tema.boton(fila, "Buscar volúmenes VeraCrypt", "buscar", command=self.buscar)
        self.b_buscar.pack(side="left")
        ttk.Button(fila, text="Buscar archivo contenedor…", command=self.archivo).pack(side="left", padx=px(6))
        self.lbl_busca = tema.envolver(ttk.Label(caja, text="", style="Sub.TLabel", wraplength=px(880), justify="left"),
                                       caja, px(40))
        self.lbl_busca.pack(anchor="w")
        nota = tema.envolver(ttk.Label(
            caja, text="Particiones: son las que Windows NO sabe leer (lo normal en una partición cifrada; si Windows le "
            "pone letra, la app NUNCA la monta por esa letra). Contenedores: archivos .hc o que por dentro parecen al azar, "
            "en la raíz de los discos y pens enchufados y dos carpetas por debajo. Si el tuyo no sale, usa «Buscar archivo "
            "contenedor…».", style="Sub.TLabel", wraplength=px(880), justify="left"), caja, px(40))
        nota.pack(side="bottom", anchor="w", pady=(px(4), px(2)))
        cols = ("tipo", "disco", "tam")
        self.lista = ttk.Treeview(caja, columns=cols, height=3, selectmode="browse")
        self.lista.heading("#0", text="Volumen (dónde está)")
        for c, t, w in zip(cols, ("Tipo", "Disco", "Tamaño"), (170, 90, 100)):
            self.lista.heading(c, text=t)
            self.lista.column(c, width=px(w))
        self.lista.column("#0", width=px(500))
        self.lista.pack(fill="both", expand=True)
        self.lista.bind("<<TreeviewSelect>>", lambda e: self._al_elegir())
        ttk.Label(g, text="2. Letra donde montarlo:", style="Negrita.TLabel").grid(row=0, column=0, sticky="w")
        self.var_letra = tk.StringVar(value=self.vol.get("letra", ""))
        self.combo_letra = ttk.Combobox(g, textvariable=self.var_letra, width=5, state="readonly",
                                        values=self._letras_posibles())
        self.combo_letra.grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(g, text="Papel:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.papeles = [("", "(ninguno)")] + [(p, t) for p, t, _ in locales.PAPELES]
        self.var_papel = tk.StringVar(value=dict(self.papeles).get(papel or self.vol.get("papel", ""), "(ninguno)"))
        ttk.Combobox(g, textvariable=self.var_papel, width=34, state="readonly",
                     values=[t for _, t in self.papeles]).grid(row=1, column=1, columnspan=2, sticky="w", padx=8, pady=(6, 0))
        ttk.Label(g, text="Nombre:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        nombre = self.vol.get("nombre") or ((locales.volumen_papel(app.config, papel) or {}).get("nombre") if papel else "") or \
            dict((p, n) for p, _, n in locales.PAPELES).get(papel or "", "")
        self.var_nombre = tk.StringVar(value=nombre)
        ttk.Entry(g, textvariable=self.var_nombre, width=24).grid(row=2, column=1, columnspan=2, sticky="w", padx=8, pady=(6, 0))
        if self.vol.get("origen"):
            self._poner_candidato({"tipo": "particion" if not veracrypt.es_contenedor(self.vol["origen"]) else "contenedor",
                                   "origen": self.vol["origen"], "tam": 0, "disco": "", "huella": self.vol.get("huella"),
                                   "nombre": self.vol.get("descripcion") or self.vol["origen"], "actual": True})
        if auto_buscar:
            self.buscar()

    def _letras_posibles(self):
        import string
        res = []
        for L in string.ascii_uppercase[3:]:
            ocupada = veracrypt.letra_ocupada(L) and not veracrypt.es_veracrypt(L)
            if not ocupada or L == self.vol.get("letra"):
                res.append(L)
        return res

    def _poner_candidato(self, c):
        for i, x in enumerate(self.candidatos):
            if x["origen"].lower() == c["origen"].lower():
                return i
        self.candidatos.append(c)
        i = len(self.candidatos) - 1
        tipo = {"particion": "Partición cifrada", "contenedor": "Archivo contenedor"}.get(c["tipo"], c["tipo"])
        if c.get("actual"):
            tipo += " (el guardado)"
        import buscar_vc
        self.lista.insert("", "end", iid=str(i), text=buscar_vc.describir(c) if not c.get("actual") else c["nombre"],
                          values=(tipo, c.get("disco") if c["tipo"] == "contenedor" else (f"Disco {c['disco']}" if c.get("disco") != "" else ""),
                                  buscar_vc.tam_texto(c["tam"]) if c.get("tam") else ""))
        return i

    def buscar(self):
        if self.buscando:
            return
        self.buscando = True
        self.b_buscar.state(["disabled"])
        self.lbl_busca.config(text="Buscando en los discos y pens enchufados…")
        res = {}

        def h():
            try:
                import buscar_vc
                res["l"] = (self.buscar_fn or buscar_vc.buscar_todo)()
            except Exception as e:
                res["e"] = str(e)

        def mirar():
            if "l" not in res and "e" not in res:
                self.v.after(150, mirar)
                return
            self.buscando = False
            try:
                self.b_buscar.state(["!disabled"])
            except tk.TclError:
                return
            for c in res.get("l", []):
                self._poner_candidato(c)
            n = len(res.get("l", []))
            self.lbl_busca.config(text=(f"Encontrados: {n}." if n else "No he encontrado ninguno: si es un contenedor, usa "
                                        "«Buscar archivo contenedor…»; si es un disco, enchúfalo y vuelve a buscar.")
                                  if "e" not in res else f"Error al buscar: {res['e']}")
        threading.Thread(target=h, daemon=True).start()
        mirar()

    def esperar(self, tope=120):
        import time
        fin = time.time() + tope
        while self.buscando and time.time() < fin:
            self.app.raiz.update()
            time.sleep(0.05)
        self.app.raiz.update()

    def archivo(self, ruta=None):
        f = ruta or filedialog.askopenfilename(parent=self.v, title="Archivo contenedor de VeraCrypt")
        if not f:
            return
        f = os.path.normpath(f)
        import buscar_vc
        ok, motivo = buscar_vc.parece_contenedor(f)
        tam = os.path.getsize(f) if os.path.exists(f) else 0
        i = self._poner_candidato({"tipo": "contenedor", "origen": os.path.abspath(f), "tam": tam,
                                   "disco": os.path.abspath(f)[:2].upper(), "nombre": os.path.basename(f), "motivo": motivo})
        self.elegir(i)
        if not ok:
            self.lbl.config(text=f"Ojo: no parece un contenedor de VeraCrypt ({motivo}). Si estás seguro, guárdalo igualmente.")

    def elegir(self, i):
        self.lista.selection_set(str(i))
        self.lista.see(str(i))
        self._al_elegir()

    def _al_elegir(self):
        s = self.lista.selection()
        if not s:
            return
        c = self.candidatos[int(s[0])]
        if not self.var_letra.get():
            libres = [L for L in self._letras_posibles() if not locales.letra_en_uso_por_otro(self.app.config, L)]
            if libres:
                self.var_letra.set(libres[-1] if "E" not in libres else libres[-1])
        self.lbl.config(text="")

    def datos(self):
        """Lo elegido (o None con el motivo en la etiqueta)."""
        s = self.lista.selection()
        if not s:
            self.lbl.config(text="Elige un volumen de la lista (o busca el archivo contenedor).")
            return None
        c = self.candidatos[int(s[0])]
        L = self.var_letra.get().strip().upper()[:1]
        if not L:
            self.lbl.config(text="Elige la letra donde se monta.")
            return None
        papel = next((p for p, t in self.papeles if t == self.var_papel.get()), "")
        nombre = self.var_nombre.get().strip()
        otro = locales.letra_en_uso_por_otro(self.app.config, L, None)
        mio = (locales.volumen_papel(self.app.config, papel) if papel else None) or (self.vol if self.vol.get("nombre") else None)
        if otro and (not mio or otro["nombre"].lower() != mio["nombre"].lower()):
            self.lbl.config(text=f"La letra {L}: ya la usa «{otro['nombre']}». Elige otra.")
            return None
        if veracrypt.letra_ocupada(L) and not veracrypt.es_veracrypt(L):
            self.lbl.config(text=f"La letra {L}: la está usando otra unidad de este PC. Elige otra.")
            return None
        d = {"nombre": nombre, "origen": c["origen"], "letra": L, "papel": papel,
             "descripcion": c.get("nombre") if c["tipo"] == "particion" else ""}
        if c.get("huella"):
            d["huella"] = c["huella"]
        return d

    def guardar(self):
        d = self.datos()
        if not d:
            return
        self.v.destroy()
        self.al_guardar(d)


def guardar_volumen_elegido(app, d, vol_anterior=None):
    """Aplica lo elegido en ElegirVolumen a la config (papel o volumen suelto) y la guarda."""
    if d.get("papel"):
        locales.poner_papel(app.config, d["papel"], d)
    else:
        vols = locales.volumenes(app.config)
        nuevo = {k: d[k] for k in ("nombre", "origen", "letra") if k in d}
        nuevo["nombre"] = nuevo.get("nombre") or "Volumen"
        for k in ("huella", "descripcion"):
            if d.get(k):
                nuevo[k] = d[k]
        if vol_anterior:
            vols = [nuevo if v["nombre"].lower() == vol_anterior["nombre"].lower() else v for v in vols]
        else:
            vols.append(nuevo)
        app.config["volumenes_veracrypt"] = vols
    _app_mod(app).escribir_config(app.config)
    app.refrescar_discos()


def tarjeta_volumenes(aj, caja):
    """Tarjeta de Ajustes: un renglón por PAPEL (origen, disco de respaldo, pen) con «Elegir…» y «Quitar», y la lista
    de todos los volúmenes. v2.9: la contraseña de VeraCrypt pasa a la tarjeta «Contraseñas guardadas»."""
    app = aj.app
    px = tema.px
    t = aj._tarjeta(caja, "Volúmenes cifrados con VeraCrypt", "candado")
    ttk.Label(t, text="Para cada papel, elige el volumen de la lista que la app encuentra en ESTE PC (o el archivo "
              "contenedor) y la letra donde se monta. No hay que escribir IDs. Cada PC guarda los suyos.",
              style="Sub.TLabel", wraplength=px(640), justify="left").pack(anchor="w")
    filas = ttk.Frame(t)
    filas.pack(fill="x", pady=(px(6), 0))
    aj.lbl_papel = {}
    aj.lista_vol = tk.Listbox(t, height=4)

    def texto_papel(p):
        v = locales.volumen_papel(app.config, p)
        if not v or not v.get("origen"):
            return "(sin elegir)", "mal"
        donde = v.get("descripcion") or v["origen"]
        pres = locales.presente(v)
        extra = "" if pres is not False else "   ⚠ NO APARECE AHORA (¿sin enchufar?) — «Elegir…» para buscar otra vez"
        return f"«{v['nombre']}» → {v['letra']}:   ←   {donde}{extra}", ("aviso" if pres is False else "bien")

    def pintar():
        for w in filas.winfo_children():
            w.destroy()
        for i, (p, titulo, _) in enumerate(locales.PAPELES):
            # cada papel en DOS renglones: título con sus botones, y debajo qué volumen es (así no se corta el texto)
            ttk.Label(filas, text=titulo + ":", style="Negrita.TLabel").grid(row=2 * i, column=0, sticky="w", pady=(px(6), 0))
            ttk.Button(filas, text="Elegir…", style="Mini.TButton", command=lambda p=p: elegir_papel(p)).grid(
                row=2 * i, column=1, padx=px(2), pady=(px(6), 0))
            ttk.Button(filas, text="Quitar", style="Mini.TButton", command=lambda p=p: quitar_papel(p)).grid(
                row=2 * i, column=2, padx=px(2), pady=(px(6), 0))
            txt, tipo = texto_papel(p)
            aj.lbl_papel[p] = ttk.Label(filas, text=txt, style="TLabel" if tipo == "bien" else "Aviso.TLabel",
                                        wraplength=px(620), justify="left")
            aj.lbl_papel[p].grid(row=2 * i + 1, column=0, columnspan=3, sticky="w", padx=(px(12), 0))
        filas.columnconfigure(0, weight=1)
        aj.lista_vol.delete(0, "end")
        for v in locales.volumenes(app.config):
            papel = locales.NOMBRE_PAPEL.get(v.get("papel", ""), "")
            aj.lista_vol.insert("end", f"{v['letra']}:  {v['nombre']}   ←   {v.get('descripcion') or v['origen'] or '(sin elegir)'}"
                                + (f"   · {papel.split(' (')[0]}" if papel else ""))
        try:
            ancho = aj.lienzo.winfo_width()
            if ancho > 100:
                tema.ajustar_textos(filas, ancho, margen=px(36 + 32 + 20))
        except Exception:
            pass

    def elegir_papel(p, buscar=None, auto_buscar=True):
        aj.ventana_elegir = ElegirVolumen(app, lambda d: (guardar_volumen_elegido(app, d), pintar()), papel=p,
                                          vol=locales.volumen_papel(app.config, p), buscar=buscar, auto_buscar=auto_buscar)
        return aj.ventana_elegir

    def quitar_papel(p):
        v = locales.volumen_papel(app.config, p)
        if v and aj.preguntar("Quitar volumen", f"¿Quitar «{v['nombre']}» de la lista? (No se toca el disco.)"):
            locales.quitar_papel(app.config, p)
            _app_mod(app).escribir_config(app.config)
            pintar()
            app.refrescar_discos()

    ttk.Label(t, text="Todos los volúmenes de este PC:", style="Sub.TLabel").pack(anchor="w", pady=(px(10), px(2)))
    tema.fondo_tk(aj.lista_vol, campo=True)
    aj.lista_vol.pack(fill="x")

    def nuevo(buscar=None, auto_buscar=True):
        aj.ventana_elegir = ElegirVolumen(app, lambda d: (guardar_volumen_elegido(app, d), pintar()), buscar=buscar,
                                          auto_buscar=auto_buscar)
        return aj.ventana_elegir

    def editar():
        s = aj.lista_vol.curselection()
        if not s:
            return
        v = locales.volumenes(app.config)[s[0]]
        aj.ventana_elegir = ElegirVolumen(app, lambda d: (guardar_volumen_elegido(app, d, v), pintar()), vol=v,
                                          papel=v.get("papel") or None)

    def quitar():
        s = aj.lista_vol.curselection()
        if s and aj.preguntar("Quitar volumen", "¿Quitarlo de la lista? (No se toca el disco.)"):
            lista = locales.volumenes(app.config)
            lista.pop(s[0])
            app.config["volumenes_veracrypt"] = lista
            _app_mod(app).escribir_config(app.config)
            pintar()
            app.refrescar_discos()

    fila = ttk.Frame(t)
    fila.pack(fill="x", pady=(px(6), 0))
    tema.boton(fila, "Buscar volúmenes VeraCrypt / Añadir…", "buscar", command=nuevo).pack(side="left", padx=(0, px(4)))
    ttk.Button(fila, text="Cambiar…", command=editar).pack(side="left", padx=(0, px(4)))
    ttk.Button(fila, text="Quitar", command=quitar).pack(side="left")
    ttk.Label(t, text="La contraseña de VeraCrypt (UNA para todos los volúmenes) está más arriba, en «Contraseñas "
              "guardadas».", style="Sub.TLabel", wraplength=px(640), justify="left").pack(anchor="w", pady=(px(8), 0))
    aj.vol_pintar = pintar
    aj.vol_elegir_papel = elegir_papel
    aj.vol_nuevo = nuevo
    pintar()
    return t
