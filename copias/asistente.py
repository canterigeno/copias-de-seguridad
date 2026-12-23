"""
asistente.py — Asistente de arranque y de «Cambiar destino…» (v2.1). v2.9: cada contraseña con su nombre
(«Contraseña del TrueNAS», «Contraseña de cifrado») y para qué es.

Pasos:
  1. Conexión: dirección del TrueNAS (casa y, si se quiere, fuera de casa/VPN), USUARIO y CONTRASEÑA
     de quien usa el programa. Nada fijo.
  2. Destino: se enseña el directorio del TrueNAS (recursos a los que ese usuario tiene acceso y sus
     carpetas), se puede crear una carpeta nueva y se ELIGE dónde guardar. Por defecto se crea dentro
     una carpeta para este equipo. Los recursos reservados (config «recursos_reservados») no se pueden elegir.
  3. Qué copiar: «Este PC completo (sin Windows ni programas)» o carpetas concretas.
  4. Copia automática diaria (opcional).
  5. Solo la primera vez: crear la contraseña de cifrado (la «maestra»).
"""
import os
import socket
import threading
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import automatico
import conexion
import motor
import periodo
import selector_periodo
import tema

CARPETAS_ESTANDAR = [("Escritorio", "Desktop"), ("Documentos", "Documents"), ("Imágenes", "Pictures"),
                     ("Música", "Music"), ("Vídeos", "Videos"), ("Descargas", "Downloads")]


def nombre_equipo():
    n = os.environ.get("COMPUTERNAME") or socket.gethostname() or "Este-PC"
    return "".join(c for c in n if c not in '<>:"/\\|?*').strip() or "Este-PC"


def estilo(raiz, oscuro=None):
    """v2.2: tema propio (claro/oscuro según Windows), ver tema.py."""
    return tema.aplicar(raiz, oscuro)


class Asistente:
    """Ventana modal. Al terminar, self.resultado es un dict (o None si se cancela)."""

    def __init__(self, padre, config, primera_vez, usuario="", contrasena="", crear_maestra=None):
        self.config = config
        self.primera_vez = primera_vez
        self.crear_maestra = primera_vez if crear_maestra is None else crear_maestra
        self.resultado = None
        self.conn = None
        self.reservados = [r.lower() for r in config.get("recursos_reservados", [])]
        c = config.get("centro") or {}
        dirs = c.get("direcciones") or [conexion.limpiar_direccion(r) for r in c.get("rutas", [])]
        self.v = tk.Toplevel(padre)
        self.v.title("Copias de seguridad — configuración")
        # v2.7: tamaño según la pantalla y la escala de Windows; nunca más grande que la pantalla
        tema.ajustar_ventana(self.v, 720, 600, 560, 420)
        self.v.protocol("WM_DELETE_WINDOW", self.cerrar_ventana)
        self.preguntar = messagebox.askyesno  # las pruebas lo cambian para contestar solas
        self.var_casa = tk.StringVar(value=dirs[0] if dirs else "")
        self.var_fuera = tk.StringVar(value=dirs[1] if len(dirs) > 1 else "")
        self.var_usuario = tk.StringVar(value=usuario or "")
        self.var_pass = tk.StringVar(value=contrasena or "")
        self.var_destino = tk.StringVar(value="")
        # v2.2: entrar en «Cambiar configuración» NUNCA borra ni cambia lo guardado; solo cambia lo
        # que el usuario toque. Por eso, si ya hay destino, no se añade otra carpeta del equipo (ya la lleva),
        # se mantiene lo que se copia y la copia automática queda como estaba.
        ya_hay_destino = bool(c.get("recurso")) and not primera_vez
        self.var_por_equipo = tk.BooleanVar(value=not ya_hay_destino)
        if config.get("trabajos") and not primera_vez:
            que = "mantener"
        else:
            que = "pc" if config.get("modo", "sencillo") == "sencillo" else "mantener"
        self.var_que = tk.StringVar(value=que)
        self.vars_carpetas = {k: tk.BooleanVar(value=k in ("Desktop", "Documents", "Pictures")) for _, k in CARPETAS_ESTANDAR}
        self.extra = []
        try:
            auto_activa = automatico.activa()
        except Exception:
            auto_activa = False
        self.var_auto = tk.BooleanVar(value=auto_activa if not primera_vez else config.get("modo", "sencillo") == "sencillo")
        self.var_hora = tk.StringVar(value=config.get("hora_automatica", "13:00"))
        self.periodo = periodo.de_config(config)   # v2.13: cada cuánto
        self.var_m1 = tk.StringVar()
        self.var_m2 = tk.StringVar()
        self.seleccion = (c.get("recurso"), c.get("carpeta", "")) if c.get("recurso") else (None, None)
        self.original = {"direcciones": [d for d in dirs[:2] if d], "usuario": usuario or "", "contrasena": contrasena or "",
                         "recurso": c.get("recurso") or None, "carpeta": c.get("carpeta", "") if c.get("recurso") else None,
                         "automatica": bool(self.var_auto.get()), "hora": self.var_hora.get(),
                         "periodo": dict(self.periodo)}
        tema.fondo_tk(self.v)

        cab = ttk.Frame(self.v, padding=(16, 12, 16, 4))
        cab.pack(fill="x")
        self.lbl_titulo = ttk.Label(cab, text="", style="Titulo.TLabel")
        self.lbl_titulo.pack(anchor="w")
        self.lbl_sub = ttk.Label(cab, text="", style="Sub.TLabel", wraplength=660, justify="left")
        self.lbl_sub.pack(anchor="w", pady=(2, 0))
        ttk.Separator(self.v).pack(fill="x", padx=16, pady=6)
        # v2.7: el PIE (botones) se coloca ANTES que el cuerpo y pegado abajo: siempre se ve, aunque
        # la ventana sea pequeña o la escala de Windows grande. El cuerpo tiene desplazamiento si no cabe.
        pie = ttk.Frame(self.v, padding=(16, 4, 16, 10))
        pie.pack(side="bottom", fill="x")
        ttk.Separator(self.v).pack(side="bottom", fill="x", padx=16)
        self.lbl_estado = ttk.Label(pie, text="", justify="left")
        self.lbl_estado.pack(side="top", fill="x", pady=(0, 4))
        self.pie_botones = fila_b = ttk.Frame(pie)
        fila_b.pack(side="top", fill="x")
        self.b_cancelar = ttk.Button(fila_b, text="Cancelar" if primera_vez else "Volver a lo que tenía",
                                     command=self.cancelar)
        self.b_cancelar.pack(side="right")
        self.b_sig = ttk.Button(fila_b, text="Siguiente ›", command=self.siguiente, style="Acento.TButton")
        self.b_sig.pack(side="right", padx=6)
        self.b_ant = ttk.Button(fila_b, text="‹ Atrás", command=self.atras)
        self.b_ant.pack(side="right")
        self.lbl_intro = ttk.Label(fila_b, text="Intro = Siguiente", style="Sub.TLabel")
        self.lbl_intro.pack(side="left")
        self.desplazable = tema.Desplazable(self.v, padding=(16, 4))
        self.desplazable.pack(fill="both", expand=True)
        self.cuerpo = self.desplazable.interior
        self.desplazable.lienzo.bind("<Configure>", lambda e: (self.desplazable._recolocar(), self._ajustar_textos()), add="+")
        pie.bind("<Configure>", lambda e: self.lbl_estado.config(wraplength=max(200, e.width - 40)))
        cab.bind("<Configure>", lambda e: self.lbl_sub.config(wraplength=max(200, e.width - 40)))
        self.v.bind("<Return>", self._intro)
        self.v.bind("<KP_Enter>", self._intro)
        self.pasos = [self._p_conexion, self._p_destino, self._p_que, self._p_auto] + ([self._p_maestra] if self.crear_maestra else [])
        self.n = 0
        self._mostrar()
        # Ojo: si la ventana principal está oculta (arranque), «transient» dejaría el asistente INVISIBLE en Windows.
        if padre.winfo_viewable():
            self.v.transient(padre)
        self.v.deiconify()
        self.v.lift()
        try:
            self.v.focus_force()
            self.v.grab_set()
        except tk.TclError:
            pass

    # ---------------- navegación ----------------
    def _mostrar(self):
        for w in self.cuerpo.winfo_children():
            w.destroy()
        self.estado("")
        self.pasos[self.n]()
        self.desplazable.lienzo.yview_moveto(0)
        self._ajustar_textos()
        self.v.after_idle(self.desplazable._recolocar)

    def _ajustar_textos(self, _ev=None):
        """v2.7: los textos largos se parten al ancho REAL de la ventana (antes, ancho fijo: se cortaban a la derecha)."""
        ancho = self.desplazable.lienzo.winfo_width()
        if ancho < 100:
            ancho = int(680 * tema.factor(self.v))
        pila = list(self.cuerpo.winfo_children())
        while pila:
            w = pila.pop()
            pila.extend(w.winfo_children())
            if isinstance(w, ttk.Label):
                try:
                    if int(str(w.cget("wraplength")) or 0) > 0:
                        w.config(wraplength=max(200, ancho - 40))
                except (tk.TclError, ValueError):
                    pass
        self.b_ant.state(["!disabled"] if self.n else ["disabled"])
        self.b_sig.config(text="Terminar" if self.n == len(self.pasos) - 1 else "Siguiente ›")

    def estado(self, texto, tipo=""):
        self.lbl_estado.config(text=texto, style={"mal": "Aviso.TLabel", "bien": "Bien.TLabel"}.get(tipo, "TLabel"))
        self.v.update_idletasks()

    def _intro(self, ev=None):
        """v2.7: Intro = Siguiente (o Terminar). En la lista de carpetas extra o con un botón enfocado no se usa."""
        w = ev.widget if ev is not None else None
        if isinstance(w, (tk.Listbox, tk.Text)):
            return None
        if isinstance(w, ttk.Button) and w not in (self.b_sig,):
            w.invoke()
            return "break"
        if str(self.b_sig.cget("state")) != "disabled":
            self.siguiente()
        return "break"

    def atras(self):
        if self.n:
            self.n -= 1
            self._mostrar()

    def siguiente(self):
        validar = {self._p_conexion: self._ok_conexion, self._p_destino: self._ok_destino,
                   self._p_que: self._ok_que, self._p_auto: self._ok_auto, self._p_maestra: self._ok_maestra}
        if not validar[self.pasos[self.n]]():
            return
        if self.n == len(self.pasos) - 1:
            self._terminar()
        else:
            self.n += 1
            self._mostrar()

    def cancelar(self):
        """«Volver a lo que tenía»: se cierra sin guardar nada (todo queda como estaba)."""
        self.resultado = None
        self.v.destroy()

    def cerrar_ventana(self):
        if not self.primera_vez and self.cambios() and not self.preguntar(
                "Salir sin guardar", "Has cambiado cosas que aún no se han guardado.\n\n"
                "¿Salir y dejarlo todo como estaba?", parent=self.v):
            return
        self.cancelar()

    def cambios(self):
        """Lista legible de lo que cambiaría respecto a lo guardado."""
        # v2.7: cada cambio dice el valor de antes y el NUEVO; lo vacío sale como «(ninguno)»
        o, res = self.original, []

        def q(x):
            return f"«{x}»" if x else "(ninguno)"
        dirs = [conexion.limpiar_direccion(d) for d in (self.var_casa.get(), self.var_fuera.get()) if d.strip()]
        antes_dirs = [conexion.limpiar_direccion(d) for d in o["direcciones"]]
        if dirs != antes_dirs:
            res.append(f"dirección del TrueNAS: {q(' / '.join(antes_dirs))} → {q(' / '.join(dirs))}")
        if self.var_usuario.get().strip() != o["usuario"]:
            res.append(f"usuario del TrueNAS: {q(o['usuario'])} → {q(self.var_usuario.get().strip())}")
        if self.var_pass.get() != o["contrasena"]:
            res.append("contraseña del TrueNAS: " + ("(ninguna) → nueva" if not o["contrasena"] else "cambiada por otra"))
        destino = getattr(self, "destino_final", None)
        if destino and tuple(destino) != (o["recurso"], o["carpeta"]):
            antes = f"{o['recurso']}/{o['carpeta']}".rstrip("/") if o["recurso"] else "(ninguno)"
            res.append(f"DESTINO de las copias: {antes} → {destino[0]}/{destino[1]}".rstrip("/"))
        if self.var_que.get() != "mantener":
            ts = self.config.get("trabajos") or []
            antes = f"{len(ts)} trabajos" if ts else "(nada)"
            res.append(f"QUÉ se copia: {antes} → {self.texto_que()}")
        if bool(self.var_auto.get()) != o["automatica"] or (
                self.var_auto.get() and not selector_periodo.igual(self.periodo, o["periodo"])):
            antes = periodo.texto(o["periodo"]) if o["automatica"] else "no"
            nuevo = periodo.texto(self.periodo) if self.var_auto.get() else "no"
            res.append(f"copia automática: {antes} → {nuevo}")
        return res

    def _cab(self, titulo, sub):
        self.lbl_titulo.config(text=f"Paso {self.n + 1} de {len(self.pasos)} · {titulo}")
        self.lbl_sub.config(text=sub)

    # ---------------- 1. conexión ----------------
    def _p_conexion(self):
        self._cab("Conexión con el TrueNAS",
                  "Escribe la dirección del TrueNAS y TU usuario y contraseña del TrueNAS (los que usas para entrar al "
                  "NAS). La contraseña del TrueNAS se guarda cifrada en este equipo; no se escribe en ningún archivo en claro.")
        f = self.cuerpo
        filas = [("Dirección en casa:", self.var_casa, ""), ("Dirección fuera de casa (VPN, opcional):", self.var_fuera, ""),
                 ("Usuario del TrueNAS:", self.var_usuario, ""), ("Contraseña del TrueNAS:", self.var_pass, "•")]
        for i, (t, var, show) in enumerate(filas):
            ttk.Label(f, text=t).grid(row=i, column=0, sticky="w", pady=5)
            e = tema.CampoClave(f, var, ancho=40) if show else ttk.Entry(f, textvariable=var, width=40)
            e.grid(row=i, column=1, sticky="we", pady=5, padx=(8, 0))
            if show:
                self.campo_pass = e
            if i == 0:
                e.focus_set()
        if self.var_pass.get():
            ttk.Label(f, text="✓ Contraseña del TrueNAS guardada (cifrada en este equipo). Pulsa «Siguiente» y se conecta sin "
                      "volver a escribirla. Pulsa el ojo para verla.", style="Bien.TLabel", wraplength=600).grid(
                row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Label(f, text="Ejemplo de dirección: 192.168.1.50 o nas.local. Primero se prueba la de casa y, si no "
                  "responde, la de fuera.", style="Sub.TLabel", wraplength=600).grid(row=5, column=0, columnspan=2, sticky="w", pady=(12, 0))
        f.columnconfigure(1, weight=1)

    def _ok_conexion(self):
        dirs = [d for d in (self.var_casa.get(), self.var_fuera.get()) if d.strip()]
        if not dirs or not self.var_usuario.get().strip() or not self.var_pass.get():
            self.estado("Faltan la dirección, el usuario o la contraseña del TrueNAS.", "mal")
            return False
        self.estado("Conectando…")
        self.v.config(cursor="watch")
        try:
            self.conn = conexion.ConexionTrueNAS(dirs, self.var_usuario.get(), self.var_pass.get())
            host = self.conn.conectar()
        except Exception as e:
            self.estado(f"No se pudo entrar: {e}", "mal")
            return False
        finally:
            self.v.config(cursor="")
        self.estado(f"Conectado a {host} como «{self.conn.usuario}».", "bien")
        return True

    # ---------------- 2. destino ----------------
    def _p_destino(self):
        self._cab("Dónde guardar las copias",
                  "Estas son las carpetas del TrueNAS a las que tu usuario tiene acceso. Elige una (o crea una "
                  "nueva). Todo lo que se guarde ahí irá cifrado.")
        f = self.cuerpo
        marco = ttk.Frame(f)
        marco.pack(fill="both", expand=True)
        self.arbol = ttk.Treeview(marco, show="tree", selectmode="browse", height=8)
        barra = ttk.Scrollbar(marco, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=barra.set)
        self.arbol.pack(side="left", fill="both", expand=True)
        barra.pack(side="left", fill="y")
        self.arbol.bind("<<TreeviewOpen>>", self._abrir_nodo)
        self.arbol.bind("<<TreeviewSelect>>", self._al_elegir)
        botones = ttk.Frame(f)
        botones.pack(fill="x", pady=(8, 0))
        ttk.Button(botones, text="Nueva carpeta…", command=self.nueva_carpeta).pack(side="left")
        ttk.Button(botones, text="Actualizar", command=self._cargar_recursos).pack(side="left", padx=6)
        ttk.Checkbutton(f, text=f"Crear dentro una carpeta para este equipo («{nombre_equipo()}»)",
                        variable=self.var_por_equipo, command=self._al_elegir).pack(anchor="w", pady=(8, 0))
        ttk.Label(f, textvariable=self.var_destino, wraplength=660).pack(anchor="w", pady=(6, 0))
        self._cargar_recursos()

    def _cargar_recursos(self):
        self.arbol.delete(*self.arbol.get_children())
        try:
            recursos = self.conn.recursos()
        except Exception as e:
            self.estado(f"No pude leer el TrueNAS: {e}", "mal")
            return
        if not recursos:
            self.estado("Tu usuario no tiene acceso a ningún recurso compartido del TrueNAS: pide permiso al administrador.", "mal")
        for r in recursos:
            reservado = r.lower() in self.reservados
            nodo = self.arbol.insert("", "end", iid=r + "|", text=f"📁 {r}" + ("   (reservado: no se puede usar)" if reservado else ""),
                                     values=(), tags=("reservado",) if reservado else ())
            if not reservado:
                self.arbol.insert(nodo, "end", iid=r + "|__cargando", text="…")
        self.arbol.tag_configure("reservado", foreground="#999999")
        rec, car = self.seleccion
        if rec and self.arbol.exists(rec + "|"):
            # v2.2: abrir el árbol hasta la carpeta que YA estaba elegida (antes se quedaba en el recurso y, al
            # seleccionarlo, el destino cambiaba solo a la raíz del recurso sin que el usuario tocase nada).
            try:
                self.elegir(rec, car or "")
            except Exception:
                self.arbol.selection_set(rec + "|")

    def _abrir_nodo(self, _ev=None):
        nodo = self.arbol.focus()
        hijos = self.arbol.get_children(nodo)
        if len(hijos) == 1 and hijos[0].endswith("__cargando"):
            self.arbol.delete(hijos[0])
            self._llenar(nodo)

    def _llenar(self, nodo):
        recurso, _, ruta = nodo.partition("|")
        try:
            for c in self.conn.carpetas(recurso, ruta):
                sub = f"{recurso}|{ruta + '/' if ruta else ''}{c}"
                if not self.arbol.exists(sub):
                    self.arbol.insert(nodo, "end", iid=sub, text=f"📁 {c}")
                    self.arbol.insert(sub, "end", iid=sub + "/__cargando", text="…")
        except Exception as e:
            self.estado(f"No pude abrir la carpeta: {e}", "mal")

    def _al_elegir(self, _ev=None):
        sel = self.arbol.selection() if hasattr(self, "arbol") else ()
        if not sel or sel[0].endswith("__cargando"):
            return
        recurso, _, ruta = sel[0].partition("|")
        if recurso.lower() in self.reservados:
            self.seleccion = (None, None)
            self.var_destino.set(f"«{recurso}» está reservado para otra cosa (no se mezcla). Elige otro recurso.")
            return
        self.seleccion = (recurso, ruta)
        final = ruta + ("/" if ruta else "") + nombre_equipo() if self.var_por_equipo.get() else ruta
        libre, total = self.conn.espacio(recurso)
        espacio = f"  ·  libre {conexion.texto_tamano(libre)} de {conexion.texto_tamano(total)}" if libre else ""
        self.var_destino.set(f"Se guardará en:  \\\\{self.conn.host}\\{recurso}" + (f"\\{final}".replace("/", "\\") if final else "") + espacio)

    def nueva_carpeta(self):
        rec, ruta = self.seleccion
        if not rec:
            messagebox.showinfo("Nueva carpeta", "Primero elige dónde crearla (un recurso o una carpeta).", parent=self.v)
            return
        nombre = simpledialog.askstring("Nueva carpeta", f"Nombre de la carpeta nueva dentro de «{rec}/{ruta}»:", parent=self.v)
        if not nombre:
            return
        try:
            nueva = self.conn.crear_carpeta(rec, (ruta + "/" if ruta else "") + nombre.strip())
        except Exception as e:
            self.estado(str(e), "mal")
            return
        padre = f"{rec}|{ruta}"
        hijos = self.arbol.get_children(padre)
        for h in hijos:
            if h.endswith("__cargando"):
                self.arbol.delete(h)
        self._llenar(padre)
        self.arbol.item(padre, open=True)
        iid = f"{rec}|{nueva}"
        if self.arbol.exists(iid):
            self.arbol.selection_set(iid)
            self.arbol.see(iid)
        self.estado(f"Carpeta «{nombre}» creada.", "bien")

    def elegir(self, recurso, ruta=""):
        """Para las pruebas: elegir un destino sin ratón."""
        iid = f"{recurso}|{ruta}"
        partes = ruta.split("/") if ruta else []
        actual = f"{recurso}|"
        for i in range(len(partes) + 1):
            if self.arbol.exists(actual):
                self.arbol.focus(actual)
                self._abrir_nodo()
            if i < len(partes):
                actual = f"{recurso}|{'/'.join(partes[:i + 1])}"
        self.arbol.selection_set(iid)
        self._al_elegir()

    def _ok_destino(self):
        rec, ruta = self.seleccion
        if not rec:
            self.estado("Elige dónde guardar las copias.", "mal")
            return False
        final = (ruta + "/" if ruta else "") + nombre_equipo() if self.var_por_equipo.get() else ruta
        if self.var_por_equipo.get():
            try:
                self.conn.crear_carpeta(rec, final)
            except Exception as e:
                self.estado(f"No pude crear la carpeta del equipo: {e}", "mal")
                return False
        self.destino_final = (rec, final)
        return True

    # ---------------- 3. qué copiar ----------------
    def _p_que(self):
        self._cab("Qué copiar",
                  "Lo más sencillo es «Este PC completo»: tu carpeta de usuario y los demás discos, sin Windows, "
                  "programas, temporales ni papelera. También puedes elegir carpetas concretas.")
        f = self.cuerpo
        if self.config.get("trabajos"):
            ttk.Radiobutton(f, text=f"Mantener lo que ya tengo configurado ({len(self.config['trabajos'])} trabajos)",
                            variable=self.var_que, value="mantener").pack(anchor="w", pady=3)
        ttk.Radiobutton(f, text="Este PC completo (recomendado)", variable=self.var_que, value="pc").pack(anchor="w", pady=3)
        ttk.Radiobutton(f, text="Solo estas carpetas:", variable=self.var_que, value="carpetas").pack(anchor="w", pady=3)
        rej = ttk.Frame(f, padding=(24, 0))
        rej.pack(fill="x")
        self.casillas = []
        for i, (texto, clave) in enumerate(CARPETAS_ESTANDAR):
            c = ttk.Checkbutton(rej, text=texto, variable=self.vars_carpetas[clave], command=self._pintar_elegido)
            c.grid(row=i // 3, column=i % 3, sticky="w", padx=6, pady=2)
            self.casillas.append(c)
        self.lista_extra = tk.Listbox(f, height=3)
        tema.fondo_tk(self.lista_extra, campo=True)
        self.lista_extra.pack(fill="x", padx=24, pady=(6, 0))
        for e in self.extra:
            self.lista_extra.insert("end", e)
        b = ttk.Frame(f, padding=(24, 4))
        b.pack(fill="x")
        self.b_anadir = ttk.Button(b, text="Añadir otra carpeta…", command=self._anadir)
        self.b_anadir.pack(side="left")
        self.b_quitar = ttk.Button(b, text="Quitar", command=self._quitar)
        self.b_quitar.pack(side="left", padx=6)
        # v2.7: lo elegido, escrito debajo, para que no haya duda
        self.lbl_elegido = ttk.Label(f, text="", style="Elegido.TLabel", wraplength=640, justify="left")
        self.lbl_elegido.pack(fill="x", pady=(10, 0))
        if not getattr(self, "_traza_que", None):
            self._traza_que = self.var_que.trace_add("write", lambda *a: self._pintar_elegido())
        self._pintar_elegido()

    def texto_que(self, que=None):
        """Texto claro de lo que se copiará con la elección actual (o la indicada)."""
        que = que or self.var_que.get()
        if que == "mantener":
            ts = self.config.get("trabajos") or []
            nombres = ", ".join(t.get("nombre", "?") for t in ts[:4]) + ("…" if len(ts) > 4 else "")
            return f"lo que ya tenía ({len(ts)} trabajos: {nombres})" if ts else "lo que ya tenía (nada)"
        if que == "pc":
            return "Este PC completo"
        nombres = dict((k, t) for t, k in CARPETAS_ESTANDAR)
        elegidas = [nombres[k] for k, v in self.vars_carpetas.items() if v.get()] + list(self.extra)
        return "Solo estas carpetas: " + (", ".join(elegidas) if elegidas else "(ninguna marcada)")

    def _pintar_elegido(self):
        """v2.7: casillas en gris si no está elegida «Solo estas carpetas», y línea «Elegido: …»."""
        if not hasattr(self, "lbl_elegido") or not self.lbl_elegido.winfo_exists():
            return
        activas = self.var_que.get() == "carpetas"
        for w in self.casillas + [self.b_anadir, self.b_quitar]:
            w.state(["!disabled"] if activas else ["disabled"])
        self.lista_extra.config(state="normal" if activas else "disabled",
                                background=tema.C["campo"] if activas else tema.C["fondo"],
                                disabledforeground=tema.C["suave"])
        self.lbl_elegido.config(text="Elegido: " + self.texto_que())

    def _anadir(self):
        d = filedialog.askdirectory(parent=self.v, title="Carpeta que quieres copiar")
        if d and d not in self.extra:
            self.extra.append(os.path.normpath(d))
            self.lista_extra.insert("end", os.path.normpath(d))
            self.var_que.set("carpetas")
        self._pintar_elegido()

    def _quitar(self):
        for i in reversed(self.lista_extra.curselection()):
            self.extra.pop(i)
            self.lista_extra.delete(i)
        self._pintar_elegido()

    def _ok_que(self):
        if self.var_que.get() == "carpetas" and not (any(v.get() for v in self.vars_carpetas.values()) or self.extra):
            self.estado("Marca al menos una carpeta.", "mal")
            return False
        return True

    # ---------------- 4. automática ----------------
    def _p_auto(self):
        self._cab("Copia automática",
                  "Si la activas, el equipo hará la copia solo cuando elijas (si estaba apagado, al encenderlo), con red y "
                  "enchufado. Para eso la contraseña de cifrado se guarda protegida por Windows: solo la puede abrir tu "
                  "usuario en este equipo.")
        f = self.cuerpo
        ttk.Checkbutton(f, text="Copiar automáticamente", variable=self.var_auto,
                        command=self._auto_activa).pack(anchor="w", pady=4)
        ttk.Label(f, text="¿Cada cuánto?", style="Sub.TLabel").pack(anchor="w", padx=24, pady=(4, 2))
        caja = ttk.Frame(f)
        caja.pack(anchor="w", padx=24, fill="x")
        self.sel_periodo = selector_periodo.Selector(caja, self.periodo, al_cambiar=self._periodo_cambiado).pack(
            anchor="w", fill="x")
        self._auto_activa()
        ttk.Label(f, text="Siempre activos, sin preguntar: freno si una copia fuese a borrar mucho, verificación "
                  "después de copiar y versiones anteriores guardadas con fecha.", style="Sub.TLabel",
                  wraplength=640).pack(anchor="w", pady=(16, 0))

    def _periodo_cambiado(self):
        sel = getattr(self, "sel_periodo", None)
        if sel is not None and not sel.problema():
            self.periodo = sel.valor()
            self.var_hora.set(self.periodo["hora"])

    def _auto_activa(self):
        """El selector solo se puede tocar con la copia automática marcada."""
        sel = getattr(self, "sel_periodo", None)
        if sel is not None:
            sel.activar(self.var_auto.get())

    def _ok_auto(self):
        sel = getattr(self, "sel_periodo", None)
        if sel is not None and self.var_auto.get():
            pr = sel.problema()
            if pr:
                self.estado(pr, "mal")
                return False
            self.periodo = sel.valor()
            self.var_hora.set(self.periodo["hora"])
        return True

    # ---------------- 5. contraseña de cifrado ----------------
    def _p_maestra(self):
        self._cab("Contraseña de cifrado",
                  "No es la del TrueNAS: es OTRA, la que cifra tus copias antes de salir del equipo (en el TrueNAS nadie "
                  "puede leer ni los nombres de tus archivos). Si ya usas la app en el móvil o en otro PC, pon LA MISMA "
                  "para ver todas tus copias juntas. Apúntala en un sitio seguro: SI SE PIERDE, LAS COPIAS NO SE PUEDEN "
                  "RECUPERAR.")
        f = self.cuerpo
        for i, (t, var) in enumerate((("Contraseña de cifrado:", self.var_m1), ("Repítela:", self.var_m2))):
            ttk.Label(f, text=t).grid(row=i, column=0, sticky="w", pady=5)
            tema.CampoClave(f, var, ancho=36).grid(row=i, column=1, sticky="we", pady=5, padx=(8, 0))
        ttk.Label(f, text="Mínimo 10 caracteres. Mejor una frase de varias palabras. Sin ñ ni tildes (el móvil y el PC las guardan distinto).", style="Sub.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def _ok_maestra(self):
        a, b = self.var_m1.get(), self.var_m2.get()
        if len(a) < 10:
            self.estado("La contraseña de cifrado debe tener al menos 10 caracteres.", "mal")
            return False
        problema = motor.problema_clave_cifrado(a)
        if problema:  # v2.10: solo ASCII
            self.estado(problema, "mal")
            return False
        if a != b:
            self.estado("Las dos contraseñas no son iguales.", "mal")
            return False
        return True

    # ---------------- final ----------------
    def _terminar(self):
        rec, carpeta = self.destino_final
        que = self.var_que.get()
        if not self.primera_vez:
            cambios = self.cambios()
            if not cambios:
                self.resultado = None  # nada cambiado: no se reescribe nada
                self.sin_cambios = True
                self.v.destroy()
                return
            if not self.preguntar("Confirmar cambios", "Vas a cambiar:\n\n• " + "\n• ".join(cambios) +
                                  "\n\nLo demás se queda como estaba. ¿Guardar estos cambios?", parent=self.v):
                return
        self.resultado = {
            "direcciones": [conexion.limpiar_direccion(d) for d in (self.var_casa.get(), self.var_fuera.get()) if d.strip()],
            "usuario": self.conn.usuario, "contrasena": self.var_pass.get(),
            "recurso": rec, "carpeta": carpeta, "que": que,
            "carpetas": [k for k, v in self.vars_carpetas.items() if v.get()] + list(self.extra) if que == "carpetas" else [],
            "automatica": bool(self.var_auto.get()), "hora": self.periodo["hora"], "periodo": dict(self.periodo),
            "maestra": self.var_m1.get() if self.crear_maestra else None,
        }
        self.v.destroy()


def trabajos_desde(resultado):
    """Convierte la elección del paso 3 en la lista de «trabajos» de config.json."""
    perfil = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    if resultado["que"] == "pc":
        return [{"nombre": "Este PC", "tipo": "pc_completo", "carpeta_centro": "PC", "activo": True,
                 "excluir_grandes": True, "guardar_lista_programas": True}]
    nombres = dict((k, t) for t, k in CARPETAS_ESTANDAR)
    res, usados = [], set()
    for c in resultado["carpetas"]:
        ruta = os.path.join(perfil, c) if c in nombres else c
        nombre = nombres.get(c) or os.path.basename(c.rstrip("\\/")) or c.replace(":", "")
        base, i = nombre, 2
        while nombre.lower() in usados:
            nombre, i = f"{base} {i}", i + 1
        usados.add(nombre.lower())
        res.append({"nombre": nombre, "tipo": "copia", "origen": ruta, "carpeta_centro": nombre, "activo": True})
    return res
