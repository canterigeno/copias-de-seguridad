"""
ventanas_tareas.py — «Tareas programadas…» (v2.18): lista, editor, ensayo y ejecución. La lógica está en tareas.py.
"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import automatico
import boveda
import motor
import periodo
import selector_periodo
import tareas
import tema

CLASES = {"": "(ninguno)", "carpeta": "Carpeta o disco", "nas": "NAS (cifrado)"}


def _app_mod(app):
    return sys.modules[type(app).__module__]


def _ventana(app, titulo, ancho, alto, padre=None):
    padre = padre or app.raiz
    v = tk.Toplevel(padre)
    v.title(titulo)
    tema.fondo_tk(v)
    tema.ajustar_ventana(v, ancho, alto)
    if padre.winfo_viewable():
        v.transient(padre)
    return v


def _ruta_estado(config):
    return os.path.join(config.get("carpeta_estado") or boveda.carpeta_datos(), "tareas_estado.json")


def texto_cuando(t):
    if t.get("despues_de"):
        return f"después de «{t['despues_de']}»"
    return periodo.texto(t["periodo"]) if t.get("periodo") else "solo a mano"


def texto_origen(o):
    return "Google Drive" if o.get("tipo") == "drive" else o.get("ruta", "")


class Tareas:
    def __init__(self, app):
        self.app = app
        px = tema.px
        v = self.v = _ventana(app, "Tareas programadas", 980, 520)
        self.avisar = lambda t, x: messagebox.showinfo(t, x, parent=self.v)
        self.preguntar = lambda t, x: messagebox.askyesno(t, x, parent=self.v)
        # las pruebas los cambian: así nunca tocan el Programador de tareas
        self.programar = lambda nombre_w, nombre, p: automatico.programar(
            p["hora"], periodo=p, nombre_windows=nombre_w, tarea=nombre)
        self.desprogramar = lambda nombre_w: automatico.desprogramar(nombre_windows=nombre_w)
        cab = ttk.Frame(v, padding=(px(18), px(12), px(18), px(4)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Tareas programadas", "refrescar", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        tema.envolver(ttk.Label(cab, text="De una carpeta o de Google Drive a uno o dos destinos, a una hora o justo "
                                "después de otra (solo si aquella acaba bien). Nunca borran: lo que se sustituye se "
                                "guarda como versión.", style="Sub.TLabel", wraplength=px(900), justify="left"),
                      cab, px(40)).pack(anchor="w")
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(12)))
        pie.pack(side="bottom", fill="x")
        ttk.Button(pie, text="Nueva…", style="Acento.TButton", command=self.nueva).pack(side="left")
        ttk.Button(pie, text="Editar…", command=self.editar).pack(side="left", padx=px(4))
        ttk.Button(pie, text="Quitar", command=self.quitar).pack(side="left")
        ttk.Button(pie, text="Cerrar", command=v.destroy).pack(side="right")
        ttk.Button(pie, text="Ejecutar ahora", command=lambda: self.ejecutar(False)).pack(side="right", padx=px(6))
        ttk.Button(pie, text="Ensayar (no escribe)", command=lambda: self.ejecutar(True)).pack(side="right")
        cols = ("ruta", "cuando", "ultima")
        self.tabla = ttk.Treeview(v, columns=cols, selectmode="browse", height=6)
        self.tabla.heading("#0", text="Tarea")
        self.tabla.column("#0", width=px(190))
        for c, t, w in zip(cols, ("Origen → destinos", "Cuándo", "Última vez"), (380, 220, 160)):
            self.tabla.heading(c, text=t)
            self.tabla.column(c, width=px(w))
        self.tabla.pack(fill="both", expand=True, padx=px(18), pady=px(6))
        self.tabla.bind("<Double-1>", lambda e: self.editar())
        self.pintar()

    def lista(self):
        return tareas.lista(self.app.config)

    def pintar(self):
        est = tareas.leer_estado(_ruta_estado(self.app.config))
        self.tabla.delete(*self.tabla.get_children())
        for i, t in enumerate(self.lista()):
            u = est.get(t["nombre"])
            ult = (u["fecha"].replace("T", " ")[:16] + ("" if u["ok"] else " · FALLÓ")) if u else "nunca"
            ruta = texto_origen(t["origen"]) + " → " + " + ".join(tareas.texto_destino(d) for d in t["destinos"])
            self.tabla.insert("", "end", iid=str(i), text=t["nombre"], values=(ruta, texto_cuando(t), ult))

    def elegida(self):
        s = self.tabla.selection()
        if not s:
            self.avisar("Tareas programadas", "Elige una tarea de la lista.")
            return None
        return self.lista()[int(s[0])]

    def nueva(self):
        self.editor = Editor(self, None)
        return self.editor

    def editar(self):
        t = self.elegida()
        if t:
            self.editor = Editor(self, t)

    def guardar(self, t, anterior=None):
        """Guarda la tarea y pone o quita su tarea de Windows. Lanza TareaError u OSError."""
        config = self.app.config
        tareas.guardar_en(config, t, anterior)
        if anterior and anterior != t["nombre"]:
            self.desprogramar(tareas.nombre_windows(anterior))
        _app_mod(self.app).escribir_config(config)
        self.pintar()
        if t.get("periodo"):
            self.programar(tareas.nombre_windows(t["nombre"]), t["nombre"], t["periodo"])
        else:
            self.desprogramar(tareas.nombre_windows(t["nombre"]))
        self.pedir_contrasena(t["nombre"])

    def pedir_contrasena(self, nombre):
        """Si su cadena se lanza sola y sube al NAS, hace falta la contraseña de cifrado guardada en este PC."""
        todas = self.lista()
        primera = tareas.cabeza(todas, tareas.buscar(todas, nombre))
        if not primera.get("periodo") or not tareas.usa_nas(todas, primera["nombre"]) or automatico.leer_recordada():
            return
        if self.preguntar("Contraseña para las tareas", "Esta tarea sube al NAS ella sola. Para eso hay que guardar la "
                          "contraseña de cifrado en este PC, protegida por Windows (solo tu usuario). ¿Guardarla?"):
            automatico.recordar_maestra(self.app.maestra)
        else:
            self.avisar("Contraseña para las tareas", "Sin guardarla, la parte del NAS fallará cuando se lance sola.")

    def quitar(self):
        t = self.elegida()
        if t and self.preguntar("Quitar tarea", f"¿Quitar «{t['nombre']}»? No se borra ningún archivo. Las que iban "
                                "después quedan «solo a mano»."):
            tareas.quitar_de(self.app.config, t["nombre"])
            self.desprogramar(tareas.nombre_windows(t["nombre"]))
            _app_mod(self.app).escribir_config(self.app.config)
            self.pintar()

    def ejecutar(self, simular):
        t = self.elegida()
        if t:
            self.marcha = Marcha(self, t["nombre"], simular)


class Editor:
    def __init__(self, lista, tarea):
        self.lista, self.anterior = lista, (tarea or {}).get("nombre")
        app = lista.app
        t = tarea or {"nombre": "", "origen": {"tipo": "carpeta"}, "destinos": [{"tipo": "carpeta"}]}
        px = tema.px
        v = self.v = _ventana(app, "Editar tarea" if tarea else "Nueva tarea", 820, 680, lista.v)
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(14)))
        pie.pack(side="bottom", fill="x")
        despl = tema.Desplazable(v, padding=px(18))
        despl.pack(fill="both", expand=True)
        c = despl.interior
        c.columnconfigure(0, weight=1)

        def seccion(texto):
            f = ttk.Frame(c)
            f.grid(sticky="we", pady=(px(10), 0))
            f.columnconfigure(1, weight=1)
            ttk.Label(f, text=texto, style="Negrita.TLabel").grid(row=0, column=0, columnspan=4, sticky="w")
            return f

        f = seccion("Nombre")
        self.var_nombre = tk.StringVar(value=t.get("nombre", ""))
        ttk.Entry(f, textvariable=self.var_nombre).grid(row=1, column=0, columnspan=4, sticky="we")

        o = t.get("origen") or {}
        f = seccion("Origen")
        self.var_origen = tk.StringVar(value=o.get("tipo", "carpeta"))
        self.var_ruta = tk.StringVar(value=o.get("ruta", ""))
        self.var_conf = tk.StringVar(value=o.get("conf", ""))
        self.var_remoto = tk.StringVar(value=o.get("remoto", "drive"))
        ttk.Radiobutton(f, text="Carpeta:", value="carpeta", variable=self.var_origen).grid(row=1, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.var_ruta).grid(row=1, column=1, columnspan=2, sticky="we")
        ttk.Button(f, text="Elegir…", command=lambda: self._carpeta(self.var_ruta)).grid(row=1, column=3, padx=(6, 0))
        ttk.Radiobutton(f, text="Google Drive:", value="drive", variable=self.var_origen).grid(row=2, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.var_conf).grid(row=2, column=1, sticky="we", pady=(4, 0))
        ttk.Entry(f, textvariable=self.var_remoto, width=10).grid(row=2, column=2, padx=(6, 0), pady=(4, 0))
        self.b_drive = ttk.Button(f, text="Conectar…", command=self.conectar_drive)
        self.b_drive.grid(row=2, column=3, padx=(6, 0), pady=(4, 0))
        ttk.Label(f, text="Archivo de conexión de rclone y nombre del remoto. «Conectar…» abre Google en el navegador "
                  "(solo lectura). Los documentos de Google se guardan como Word, Excel o PowerPoint.",
                  style="Sub.TLabel", wraplength=px(700), justify="left").grid(row=3, column=0, columnspan=4, sticky="w")

        f = seccion("Destinos (uno o dos)")
        self.destinos = []
        previos = list(t.get("destinos") or []) + [{}, {}]
        for i in range(2):
            d = previos[i]
            var_c = tk.StringVar(value=CLASES[d.get("tipo", "")])
            var_v = tk.StringVar(value=d.get("ruta") or d.get("carpeta") or "")
            ttk.Combobox(f, textvariable=var_c, values=list(CLASES.values()), state="readonly", width=18).grid(
                row=i + 1, column=0, sticky="w", pady=2)
            ttk.Entry(f, textvariable=var_v).grid(row=i + 1, column=1, columnspan=2, sticky="we", padx=(6, 0))
            ttk.Button(f, text="Elegir…", command=lambda x=var_v: self._carpeta(x)).grid(row=i + 1, column=3, padx=(6, 0))
            self.destinos.append((var_c, var_v))
        ttk.Label(f, text="En «NAS», escribe el nombre de la carpeta dentro de tu destino del NAS.",
                  style="Sub.TLabel").grid(row=3, column=0, columnspan=4, sticky="w")

        f = seccion("Cuándo")
        otras = [x["nombre"] for x in lista.lista() if x["nombre"] != self.anterior]
        self.var_cuando = tk.StringVar(value="despues" if t.get("despues_de") else "horario" if t.get("periodo") else "mano")
        self.var_despues = tk.StringVar(value=t.get("despues_de") or (otras[-1] if otras else ""))
        ttk.Radiobutton(f, text="Solo cuando la lance yo", value="mano", variable=self.var_cuando,
                        command=self._pintar).grid(row=1, column=0, columnspan=4, sticky="w")
        ttk.Radiobutton(f, text="Después de (si acaba bien):", value="despues", variable=self.var_cuando,
                        command=self._pintar).grid(row=2, column=0, sticky="w")
        ttk.Combobox(f, textvariable=self.var_despues, values=otras, state="readonly").grid(row=2, column=1, sticky="we")
        ttk.Radiobutton(f, text="Con horario", value="horario", variable=self.var_cuando,
                        command=self._pintar).grid(row=3, column=0, sticky="w")
        self.selector = selector_periodo.Selector(f, t.get("periodo"), ancho_texto=px(640))
        self.selector.marco.grid(row=4, column=0, columnspan=4, sticky="w", padx=px(24))

        f = seccion("No copiar (opcional, un patrón por línea; p. ej. /privado/** o *.iso)")
        self.excluir = tk.Text(f, height=3)
        self.excluir.insert("1.0", "\n".join(t.get("excluir") or []))
        self.excluir.grid(row=1, column=0, columnspan=4, sticky="we")

        ttk.Button(pie, text="Cancelar", command=v.destroy).pack(side="right")
        ttk.Button(pie, text="Guardar", style="Acento.TButton", command=self.guardar).pack(side="right", padx=px(6))
        self.lbl = tema.envolver(ttk.Label(pie, text="", style="Aviso.TLabel", wraplength=px(520), justify="left"),
                                 pie, px(260))
        self.lbl.pack(side="left", fill="x", expand=True)
        self._pintar()

    def _pintar(self):
        if self.var_cuando.get() == "horario":
            self.selector.marco.grid()
        else:
            self.selector.marco.grid_remove()

    def _carpeta(self, var):
        d = filedialog.askdirectory(parent=self.v)
        if d:
            var.set(os.path.normpath(d))

    def conectar_drive(self):
        conf = os.path.join(boveda.carpeta_datos(), "drive.conf")
        remoto = self.var_remoto.get().strip() or "drive"
        orden = [motor.ruta_rclone(), "config", "create", remoto, "drive", "scope=drive.readonly", "--config", conf]
        self.b_drive.state(["disabled"])
        self.lbl.config(text="Autoriza en el navegador (tienes 5 minutos)…")
        res = queue.Queue()

        def hacer():
            try:
                r = subprocess.run(orden, capture_output=True, timeout=300, creationflags=motor._sin_ventana())
                res.put(r.returncode == 0)
            except Exception:
                res.put(False)

        def mirar():
            if not self.v.winfo_exists():
                return
            if res.empty():
                self.v.after(500, mirar)
                return
            bien = res.get()
            self.b_drive.state(["!disabled"])
            if bien:
                self.var_conf.set(conf)
                self.var_origen.set("drive")
            self.lbl.config(text="Google Drive conectado." if bien else "No se ha podido conectar con Google Drive.")
        threading.Thread(target=hacer, daemon=True).start()
        self.v.after(500, mirar)

    def tarea(self):
        o = {"tipo": self.var_origen.get()}
        if o["tipo"] == "drive":
            o.update(conf=self.var_conf.get().strip(), remoto=self.var_remoto.get().strip())
        else:
            o["ruta"] = self.var_ruta.get().strip()
        destinos = []
        for var_c, var_v in self.destinos:
            clase = next(k for k, x in CLASES.items() if x == var_c.get())
            if clase:
                destinos.append({"tipo": clase, ("ruta" if clase == "carpeta" else "carpeta"): var_v.get().strip()})
        cuando = self.var_cuando.get()
        return {"nombre": self.var_nombre.get().strip(), "origen": o, "destinos": destinos, "activa": True,
                "periodo": self.selector.valor() if cuando == "horario" else None,
                "despues_de": self.var_despues.get() if cuando == "despues" else None,
                "excluir": [x.strip() for x in self.excluir.get("1.0", "end").splitlines() if x.strip()]}

    def guardar(self):
        t = self.tarea()
        try:
            self.lista.guardar(t, self.anterior)
        except tareas.TareaError as e:
            self.lbl.config(text=str(e))
            return
        except OSError as e:
            self.lista.avisar("Horario", f"La tarea se ha guardado, pero sin horario: {e}")
        self.v.destroy()


class Marcha:
    """Ensayo o ejecución de una cadena, con su registro a la vista."""

    def __init__(self, lista, nombre, simular):
        app = lista.app
        self.lista, self.nombre, self.simular = lista, nombre, simular
        px = tema.px
        v = self.v = _ventana(app, f"{'Ensayo' if simular else 'Copiando'} — {nombre}", 900, 560, lista.v)
        pie = ttk.Frame(v, padding=(px(18), px(6), px(18), px(12)))
        pie.pack(side="bottom", fill="x")
        self.b_parar = ttk.Button(pie, text="Parar", command=self.parar)
        self.b_parar.pack(side="right")
        self.lbl = ttk.Label(pie, text="En marcha…", style="Negrita.TLabel")
        self.lbl.pack(side="left")
        self.texto = tk.Text(v, wrap="word")
        self.texto.pack(fill="both", expand=True, padx=px(18), pady=px(10))
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.cola, self.fin, self.resultados = queue.Queue(), False, None
        datos = app.datos_boveda or {}
        config = app.config
        usuario = datos.get("centro_usuario") or (config.get("centro") or {}).get("usuario") or ""
        self.mot = motor.Motor(config, app.maestra, registro=self.cola.put, contrasena_centro=datos.get("centro_smb"),
                               usuario_centro=usuario)
        self.cerrojo = _app_mod(app).Cerrojo()
        if not self.cerrojo.coger("tarea " + nombre):
            self._acabar(f"Ya hay una copia en marcha ({self.cerrojo.motivo}). Prueba cuando termine.")
            return
        self.hilo = threading.Thread(target=self._hacer, daemon=True)
        self.hilo.start()
        self.v.after(200, self._mirar)

    def _hacer(self):
        try:
            self.resultados = tareas.ejecutar_cadena(self.mot, self.lista.app.config, self.nombre, self.cola.put,
                                                     simular=self.simular, estado=_ruta_estado(self.lista.app.config))
            self.cola.put("\n" + tareas.resumen(self.resultados))
        except Exception as e:
            self.cola.put(f"ERROR: {e}")
        finally:
            self.cerrojo.soltar()
            self.mot.olvidar_clave()
            self.fin = True

    def _mirar(self):
        if not self.v.winfo_exists():
            return
        fin = self.fin
        while not self.cola.empty():
            self.texto.insert("end", str(self.cola.get()) + "\n")
            self.texto.see("end")
        if not fin:
            self.v.after(200, self._mirar)
            return
        bien = bool(self.resultados) and all(r["ok"] for r in self.resultados)
        if self.simular:
            self._acabar("Ensayo terminado, sin escribir nada." if bien else "El ensayo encontró problemas.")
        else:
            self._acabar("Terminado bien." if bien else "Terminado CON FALLOS.")
        self.lista.pintar()

    def _acabar(self, texto):
        self.fin = True
        self.lbl.config(text=texto)
        self.b_parar.config(text="Cerrar", command=self.v.destroy)

    def parar(self):
        self.mot.cortar()
        self.lbl.config(text="Parando…")

    def cerrar(self):
        if not self.fin:
            self.mot.cortar()
        self.v.destroy()
