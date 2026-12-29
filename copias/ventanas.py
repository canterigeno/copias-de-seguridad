"""
ventanas.py — v2.9: todas caben en la pantalla (barras y pies que no se cortan) y Ajustes con «Contraseñas guardadas».
v2.5: BarraTiempo (barra de tiempo). Ventanas nuevas de la v2.2:
  * VerCopias: «Ver mis copias», explorador del TrueNAS con las copias DESCIFRADAS.
  * Ajustes: conexión y destino, contraseña del TrueNAS (•••• con ojo, «Comprobar y guardar»),
    contraseña de cifrado (recordar / olvidar en este equipo) y aspecto (automático / claro / oscuro).
"""
import datetime
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import automatico
import periodo
import selector_periodo
import boveda
import conexion
import motor
import navegador
import tema
import vistas


def _unir(a, b):
    return f"{a}/{b}" if a else b


def _padre(ruta):
    return ruta.rsplit("/", 1)[0] if "/" in ruta else ""


class _Base:
    """Lo común: Toplevel con el tema, hilos que devuelven el resultado a la interfaz y avisos sustituibles."""

    def _ventana(self, app, titulo, tam):
        self.app = app
        v = self.v = tk.Toplevel(app.raiz)
        v.title(titulo)
        try:  # v2.7: tamaño según pantalla y escala, siempre dentro de la pantalla
            an, al = (int(x) for x in tam.lower().split("x"))
            tema.ajustar_ventana(v, an, al)
        except Exception:
            v.geometry(tam)
        tema.fondo_tk(v)
        if app.raiz.winfo_viewable():
            v.transient(app.raiz)
        # Las pruebas cambian estas tres para contestar solas.
        self.avisar = lambda t, x: messagebox.showinfo(t, x, parent=self.v)
        self.error = lambda t, x: messagebox.showerror(t, x, parent=self.v)
        self.preguntar = lambda t, x: messagebox.askyesno(t, x, parent=self.v)
        self.ocupado = False
        return v

    def en_hilo(self, trabajo, al_acabar, texto="Un momento…"):
        if self.ocupado:
            return
        self.ocupado = True
        self.estado(texto)
        self.v.config(cursor="watch")

        caja = {}

        def h():
            try:
                caja["r"], caja["e"] = trabajo(), None
            except Exception as ex:  # noqa
                caja["r"], caja["e"] = None, ex
            caja["fin"] = True

        # El hilo NO toca la interfaz: el hilo principal mira cada 100 ms si ha terminado (Tk no admite
        # llamadas desde otros hilos si no está en mainloop).
        def mirar():
            if not caja.get("fin"):
                try:
                    self.v.after(100, mirar)
                except tk.TclError:
                    self.ocupado = False
                return
            self.ocupado = False
            try:
                self.v.config(cursor="")
            except tk.TclError:
                return
            al_acabar(caja["r"], caja["e"])
        threading.Thread(target=h, daemon=True).start()
        self.v.after(100, mirar)

    def esperar(self, tope=180):
        """Para las pruebas: espera a que termine lo que esté en marcha (procesando la interfaz)."""
        fin = datetime.datetime.now() + datetime.timedelta(seconds=tope)
        while datetime.datetime.now() < fin:
            self.app.raiz.update()
            if not self.ocupado:
                self.app.raiz.update()
                return True
            self.app.raiz.after(50)
        return False


# =====================================================================================================
class VerCopias(_Base):
    def __init__(self, app):
        v = self._ventana(app, "Ver mis copias", "940x640")
        tema.tope_minimo(v, 700, 420)
        px = tema.px
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.nav = app.navegador_nuevo()
        self.reservados = [r.lower() for r in app.config.get("recursos_reservados", [])]
        c = app.config.get("centro") or {}
        self.recurso = c.get("recurso") or None
        self.claro, self.raiz_copia, self.dentro = "", None, ""
        self.elementos = {}
        self.abrir_con = getattr(os, "startfile", None)

        cab = ttk.Frame(v, padding=(px(18), px(14), px(18), px(4)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Mis copias", "carpeta_abierta", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        tema.envolver(ttk.Label(cab, text="Las carpetas con 🔓 son copias que se abren con tu contraseña de cifrado: dentro "
                                "ves tus archivos con su nombre real (de este PC, de otros equipos y del móvil). Nada se "
                                "pisa al guardar.", style="Sub.TLabel", wraplength=px(840), justify="left"),
                      cab, px(40)).pack(anchor="w", pady=(px(2), 0))
        barra = ttk.Frame(v, padding=(px(18), px(8), px(18), px(4)))
        barra.pack(fill="x")
        self.b_subir = tema.boton(barra, "Subir", "subir", command=self.subir)
        self.b_subir.pack(side="left")
        # los botones de la derecha se colocan ANTES que la ruta: si la ruta es larga, se parte ella, no se cortan ellos
        tema.boton(barra, "Actualizar", "refrescar", command=self.cargar).pack(side="right")
        tema.boton(barra, "Buscar y últimos", "buscar", command=self.buscar).pack(side="right", padx=px(6))
        tema.boton(barra, "Barra de tiempo", "historial", command=self.barra_tiempo).pack(side="right")
        self.lbl_ruta = ttk.Label(barra, text="", style="Negrita.TLabel", wraplength=px(300), justify="left")
        self.lbl_ruta.pack(side="left", padx=px(12), fill="x", expand=True)
        barra.bind("<Configure>", lambda e: self.lbl_ruta.config(wraplength=max(px(120), e.width - px(660))))

        marco = ttk.Frame(v, padding=(px(18), px(4)))
        marco.pack(fill="both", expand=True)
        self.arbol = ttk.Treeview(marco, columns=("tam", "fecha"), selectmode="browse", height=4)
        self.arbol.heading("#0", text="Nombre")
        self.arbol.heading("tam", text="Tamaño")
        self.arbol.heading("fecha", text="Modificado")
        self.arbol.column("#0", width=px(480))
        self.arbol.column("tam", width=px(110), anchor="e")
        self.arbol.column("fecha", width=px(150))
        self.arbol.tag_configure("gris", foreground=tema.C["suave"])
        sb = ttk.Scrollbar(marco, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")  # antes que la lista: si falta sitio encoge la lista, no desaparece la barra
        self.arbol.pack(side="left", fill="both", expand=True)
        self.arbol.bind("<Double-1>", lambda e: self.abrir())
        self.arbol.bind("<Return>", lambda e: self.abrir())
        self.arbol.bind("<<TreeviewSelect>>", lambda e: self._al_elegir())
        # v2.17: iconos grandes, iconos pequeños, lista y detalles (se recuerda la elegida)
        self.vistas = vistas.Vistas(marco, self.arbol, sb, self.abrir, vistas.vista_guardada(app.config), self._vista_elegida)
        self.b_vista = vistas.menu_vista(barra, self.vistas)
        self.b_vista.pack(side="right", padx=px(6), before=self.lbl_ruta)

        # el pie va en DOS renglones (botones y, debajo, lo que está pasando): así ni los botones ni el texto se cortan
        pie = ttk.Frame(v, padding=(px(18), px(8), px(18), px(12)))
        pie.pack(fill="x", side="bottom", before=marco)
        botones = ttk.Frame(pie)
        botones.pack(fill="x")
        ttk.Button(botones, text="Cerrar", command=self.cerrar).pack(side="right")
        self.b_guardar = tema.boton(botones, "Guardar en mi PC…", "bajar", command=self.guardar)
        self.b_guardar.pack(side="right", padx=px(6))
        self.b_abrir = tema.boton(botones, "Abrir", "abrir", "Acento.TButton", command=self.abrir)
        self.b_abrir.pack(side="right")
        # v2.6 (parte 3): borrar de la copia con doble confirmación
        self.b_borrar = tema.boton(botones, "Borrar de la copia…", "papelera", "Peligro.TButton", command=self.borrar_de_copia)
        self.b_borrar.pack(side="left")
        # v2.12: abrir la copia como una unidad de Windows (Explorador), descifrada al vuelo
        self.b_unidad = tema.boton(botones, "Abrir como unidad de Windows", "carpeta_abierta", command=self.alternar_unidad)
        self.b_unidad.pack(side="left", padx=px(6))
        self.letra_unidad = None
        self.lbl_estado = tema.envolver(ttk.Label(pie, text="", style="Sub.TLabel", wraplength=px(840), justify="left"),
                                        pie, px(40))
        self.lbl_estado.pack(fill="x", pady=(px(6), 0))
        v.deiconify()
        v.lift()
        self.cargar()

    # ---------------- estado ----------------
    def estado(self, texto, tipo=""):
        self.lbl_estado.config(text=texto, style={"mal": "Aviso.TLabel", "bien": "Bien.TLabel"}.get(tipo, "Sub.TLabel"))

    def _vista_elegida(self, vista):
        self.app.config["vista_archivos"] = vista
        try:
            self.app.guardar_config()
        except OSError as ex:
            self.app.log(f"No se pudo recordar la vista: {ex}")

    def ruta_texto(self):
        partes = ["TrueNAS"]
        if self.recurso:
            partes.append(self.recurso)
            if self.raiz_copia is not None:
                partes += [p for p in _padre(self.raiz_copia).split("/") if p]
                partes.append("🔓 " + self.raiz_copia.rsplit("/", 1)[-1])
                partes += [p for p in self.dentro.split("/") if p]
            else:
                partes += [p for p in self.claro.split("/") if p]
        return "  ›  ".join(partes)

    def olvidar(self):
        try:
            self.nav.parar()
            self.nav.olvidar()
        except Exception:
            pass

    def cerrar(self):
        if self.letra_unidad:
            if not self.preguntar("Cerrar", f"Al cerrar esta ventana se cierra también la unidad {self.letra_unidad}: "
                                  "(la copia descifrada en el Explorador). ¿Seguro?"):
                return
            self._cerrar_unidad()
        self.olvidar()
        self.v.destroy()

    # ---------------- v2.12: la copia como unidad de Windows ----------------
    def _cerrar_unidad(self):
        import unidad
        if self.letra_unidad:
            unidad.desmontar(self.letra_unidad, self.app.log)
        self.letra_unidad = None
        self._boton_unidad()

    def _boton_unidad(self):
        try:
            if self.letra_unidad:
                self.b_unidad.config(text=f"Cerrar la unidad {self.letra_unidad}:")
                self.b_unidad.state(["!disabled"])
            else:
                self.b_unidad.config(text="Abrir como unidad de Windows")
                self.b_unidad.state(["!disabled"] if (self.recurso and self.raiz_copia is not None) else ["disabled"])
        except tk.TclError:
            pass

    def alternar_unidad(self):
        import unidad
        if self.letra_unidad:
            self._cerrar_unidad()
            self.estado("Unidad cerrada. En el TrueNAS todo sigue cifrado.", "bien")
            return
        if os.name != "nt":
            self.error("Unidad de Windows", "Esto solo funciona en Windows.")
            return
        if self.raiz_copia is None:
            self.avisar("Unidad de Windows", "Entra primero en una copia (las carpetas con 🔓).")
            return
        if not unidad.winfsp_instalada():
            if not self.preguntar("Instalar WinFsp", "Para ver la copia como una unidad hace falta WinFsp, un controlador "
                                  "gratuito y firmado (el mismo tipo de pieza que usa VeraCrypt). La app trae su instalador "
                                  "oficial.\n\nWindows te pedirá permiso de administrador UNA vez. ¿Lo instalo ahora?"):
                return
            self.en_hilo(unidad.instalar_winfsp, lambda r, e: self._tras_instalar(e),
                         "Instalando WinFsp (acepta el aviso de Windows)…")
            return
        self._montar()

    def _tras_instalar(self, error):
        if error:
            self.estado(f"No se instaló WinFsp: {error}", "mal")
            return
        self.app.log("WinFsp instalado.")
        self._montar()

    def _montar(self):
        import unidad
        rec, raiz = self.recurso, self.raiz_copia
        nombre = raiz.rsplit("/", 1)[-1]
        if not self.nav.host:
            self.nav.conectar()
        entorno = self.nav._entorno(rec, raiz)

        def trabajo():
            return unidad.montar(self.nav.rclone, entorno, nombre, registro=self.app.log)

        def fin(letra, error):
            if error:
                self.estado(f"No se pudo abrir la unidad: {error}", "mal")
                return
            self.letra_unidad = letra
            self._boton_unidad()
            self.estado(f"Unidad {letra}: abierta con «{nombre}» DESCIFRADA. Úsala en el Explorador como cualquier disco "
                        "(abrir, copiar, mover, renombrar, arrastrar); lo que cambies se guarda cifrado en el TrueNAS. "
                        "Ciérrala con el mismo botón cuando acabes.", "bien")
            try:
                os.startfile(f"{letra}:\\")
            except Exception:
                pass
        self.en_hilo(trabajo, fin, "Abriendo la copia como unidad…")

    # ---------------- listar ----------------
    def cargar(self):
        self.lbl_ruta.config(text=self.ruta_texto())
        if hasattr(self, "b_unidad"):
            self._boton_unidad()
        self.b_subir.state(["!disabled"] if (self.recurso or self.claro or self.raiz_copia) else ["disabled"])
        rec, claro, raiz, dentro = self.recurso, self.claro, self.raiz_copia, self.dentro

        def trabajo():
            if not rec:
                return [("rec", n, ok) for n, ok in self.nav.recursos(self.reservados)]
            return self.nav.listar(rec, claro, raiz, dentro)
        self.en_hilo(trabajo, self._pintar, "Leyendo el TrueNAS…" if raiz is None else "Descifrando la lista…")

    def _pintar(self, lista, error):
        self.arbol.delete(*self.arbol.get_children())
        self.elementos = {}
        iconos, nombres = {}, {}
        self.vistas.nueva_lista(iconos, nombres)  # vacía también la cuadrícula si hay error
        if error:
            self.estado(f"No se pudo leer: {error}", "mal")
            return
        if not self.recurso:
            for i, (_t, n, ok) in enumerate(lista):
                iid = f"r{i}"
                self.elementos[iid] = ("rec", n, ok)
                self.arbol.insert("", "end", iid=iid, text=f"🗄  {n}" + ("" if ok else "   (reservado: no es para esta app)"),
                                  values=("", ""), tags=() if ok else ("gris",))
                iconos[iid], nombres[iid] = "nube", n
            self.vistas.nueva_lista(iconos, nombres)
            self.estado(f"{len(lista)} recursos del TrueNAS. Elige uno.")
            return
        copias = 0
        for i, e in enumerate(lista):
            iid = f"e{i}"
            self.elementos[iid] = e
            if e.dir:
                if e.copia:
                    icono, extra = "🔓", "   · copia cifrada (se abre con tu contraseña)"
                    copias += 1
                elif e.otra_clave:
                    icono, extra = "🔒", "   · cifrada con OTRA contraseña"
                else:
                    icono, extra = "📁", ""
                tam = ""
            else:
                icono = "🗝" if navegador.es_veracrypt(e.nombre) else "📄"
                extra = "   · contenedor VeraCrypt" if icono == "🗝" else ""
                tam = conexion.texto_tamano(e.tam)
            self.arbol.insert("", "end", iid=iid, text=f"{icono}  {e.nombre}{extra}", values=(tam, e.fecha),
                              tags=("gris",) if e.otra_clave else ())
            nombres[iid] = e.nombre
            iconos[iid] = {"🔓": "candado_abierto", "🔒": "candado", "🗝": "candado", "📁": "carpeta"}.get(icono, "archivo")
        self.vistas.nueva_lista(iconos, nombres)
        if self.raiz_copia is None and copias:
            self.estado(f"{len(lista)} elementos · {copias} copia(s) que puedes abrir (🔓).")
        elif not lista:
            self.estado("Carpeta vacía.")
        else:
            self.estado(f"{len(lista)} elementos." + ("  Estás DENTRO de una copia: lo que ves está descifrado."
                                                        if self.raiz_copia is not None else ""))

    def _al_elegir(self):
        e = self.seleccionado()
        if isinstance(e, navegador.Elemento) and not e.dir and navegador.es_veracrypt(e.nombre):
            self.estado(navegador.MENSAJE_VERACRYPT, "mal")
        elif e is not None and self.vistas.en_cuadricula:  # el nombre va recortado en la celda: aquí, entero
            self.estado(e[1] if isinstance(e, tuple) else e.nombre + ("" if e.dir else f"  ·  {conexion.texto_tamano(e.tam)}"
                                                                          f"  ·  {e.fecha}"))

    def seleccionado(self):
        sel = self.arbol.selection()
        return self.elementos.get(sel[0]) if sel else None

    def elegir(self, nombre):
        """Para las pruebas: seleccionar por nombre."""
        for iid, e in self.elementos.items():
            n = e[1] if isinstance(e, tuple) else e.nombre
            if n == nombre:
                self.arbol.selection_set(iid)
                self.arbol.focus(iid)
                return True
        return False

    def buscar(self):
        """v2.4: buscador común (catálogo de todos los aparatos del recurso)."""
        c = self.app.config.get("centro") or {}
        recurso = self.recurso or c.get("recurso")
        if not recurso:
            self.avisar("Buscar", "Elige primero el recurso del TrueNAS donde están tus copias.")
            return None
        # los aparatos están juntos: la carpeta de ESTE equipo y sus hermanas (mismo «padre» que eligió el asistente)
        base = _padre((c.get("carpeta") or "").strip("/")) if recurso == c.get("recurso") else ""
        self.ventana_buscar = Buscador(self.app, recurso, base)
        return self.ventana_buscar

    def barra_tiempo(self):
        """v2.5: la barra de tiempo, con los mismos aparatos que el buscador."""
        c = self.app.config.get("centro") or {}
        recurso = self.recurso or c.get("recurso")
        if not recurso:
            self.avisar("Barra de tiempo", "Elige primero el recurso del TrueNAS donde están tus copias.")
            return None
        base = _padre((c.get("carpeta") or "").strip("/")) if recurso == c.get("recurso") else ""
        self.ventana_tiempo = BarraTiempo(self.app, recurso, base)
        return self.ventana_tiempo

    # ---------------- v2.6: borrar de la copia ----------------
    def borrar_de_copia(self, al_acabar=None):
        """Borra el archivo o carpeta elegido de la copia actual y de TODAS sus versiones antiguas (doble confirmación)."""
        e = self.seleccionado()
        if self.raiz_copia is None or e is None or isinstance(e, tuple) or not self.dentro and e.dir:
            self.avisar("Borrar de la copia", "Entra en una copia (🔓) y elige un archivo o una carpeta de DENTRO de "
                                              "ella. Una copia entera no se borra desde aquí.")
            return
        rec, raiz, ruta = self.recurso, self.raiz_copia, _unir(self.dentro, e.nombre)
        c = self.app.config.get("centro") or {}
        es_este = rec == c.get("recurso") and raiz.strip("/") == (c.get("carpeta") or "").strip("/")
        aparato = raiz.rsplit("/", 1)[-1]

        def contado(plan, err):
            if err:
                self.estado(f"No se puede borrar: {err}", "mal")
                return
            if es_este and any(t.get("tipo") == "sincronizar" and
                               t.get("carpeta_centro", t.get("nombre", "")).strip("/") == plan["trabajo"]
                               for t in self.app.config.get("trabajos", [])):
                self.error("Borrar de la copia", f"«{plan['trabajo']}» es una carpeta que se SINCRONIZA con este PC: "
                                                 "si se borra aquí, se borraría también en el PC. Bórralo en el PC y la "
                                                 "próxima sincronización lo quitará (quedará en las versiones).")
                return
            total = plan["actual"] + plan["versiones"]
            if not total:
                self.avisar("Borrar de la copia", "No hay nada que borrar (ya no está en la copia ni en sus versiones).")
                return
            que = "la carpeta" if plan["dir"] else "el archivo"
            texto1 = (f"Vas a borrar {que} «{e.nombre}» de la copia «{aparato}»:\n\n"
                      f"  · {plan['actual']} archivo(s) en la copia actual\n"
                      f"  · {plan['versiones']} archivo(s) en {len(plan['sellos'])} versión(es) antigua(s)\n\n"
                      "Desaparece también de la BARRA DE TIEMPO y de TODAS las versiones. NO se puede deshacer.\n\n¿Seguir?")
            if not self.preguntar("Borrar de la copia (1 de 2)", texto1):
                self.estado("No se ha borrado nada.")
                return
            texto2 = (f"SEGUNDA CONFIRMACIÓN\n\n¿Borrar DEFINITIVAMENTE «{e.nombre}» del TrueNAS ({total} archivo(s))?\n\n"
                      "Ojo: si sigue en el equipo o el móvil, se volverá a copiar en la próxima copia. Bórralo también "
                      "allí si no lo quieres.")
            if not self.preguntar("Borrar de la copia (2 de 2)", texto2):
                self.estado("No se ha borrado nada.")
                return

            def fin(r, err2):
                if err2:
                    self.estado(f"No se pudo borrar del todo: {err2}", "mal")
                else:
                    self.estado(f"Borrado de la copia: «{e.nombre}» ({total} archivo(s), copia actual y versiones). "
                                "Comprobado: ya no queda nada.", "bien")
                    self.cargar()
                if al_acabar:
                    al_acabar(r, err2)
            self.en_hilo(lambda: self.nav.borrar_de_copia(rec, raiz, plan), fin, f"Borrando «{e.nombre}» de la copia…")
        self.en_hilo(lambda: self.nav.contar_borrar(rec, raiz, ruta, e.dir), contado, "Mirando qué se borraría…")

    # ---------------- moverse ----------------
    def subir(self):
        if self.raiz_copia is not None:
            if self.dentro:
                self.dentro = _padre(self.dentro)
            else:
                self.raiz_copia = None
        elif self.claro:
            self.claro = _padre(self.claro)
        elif self.recurso:
            self.recurso = None
        self.cargar()

    def _args(self, e):
        """(recurso, claro, raiz, dentro) para un elemento de la lista actual."""
        if self.raiz_copia is not None:
            return self.recurso, self.claro, self.raiz_copia, _unir(self.dentro, e.nombre)
        if e.dir and e.copia:
            return self.recurso, self.claro, _unir(self.claro, e.nombre), ""
        return self.recurso, _unir(self.claro, e.nombre), None, ""

    def abrir(self):
        e = self.seleccionado()
        if e is None:
            return
        if isinstance(e, tuple):
            _t, n, ok = e
            if not ok:
                self.avisar("Reservado", f"«{n}» está reservado para otra cosa (por ejemplo, las copias del PC agente). "
                                         "Esta app no lo abre.")
                return
            self.recurso, self.claro, self.raiz_copia, self.dentro = n, "", None, ""
            self.cargar()
            return
        if e.dir:
            if e.otra_clave:
                self.avisar("Otra contraseña", f"«{e.nombre}» es una copia cifrada con OTRA contraseña de cifrado. "
                                               "Con la tuya no se puede abrir (ni se toca).")
                return
            if self.raiz_copia is not None:
                self.dentro = _unir(self.dentro, e.nombre)
            elif e.copia:
                self.raiz_copia, self.dentro = _unir(self.claro, e.nombre), ""
            else:
                self.claro = _unir(self.claro, e.nombre)
            self.cargar()
            return
        if navegador.es_veracrypt(e.nombre):
            if self.preguntar("Contenedor VeraCrypt", navegador.MENSAJE_VERACRYPT + "\n\n¿Guardarlo ahora en tu PC?"):
                self.guardar()
            return
        self.abrir_archivo(e)

    def abrir_archivo(self, e, al_acabar=None):
        rec, claro, raiz, dentro = self._args(e)
        sello = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        destino = os.path.join(boveda.carpeta_datos(), "abiertos", sello, e.nombre)

        def fin(r, err):
            if err:
                self.estado(f"No se pudo abrir: {err}", "mal")
            else:
                self.estado(f"Abierto «{e.nombre}» (copia temporal descifrada; se borra al cerrar el programa).", "bien")
                if self.abrir_con:
                    try:
                        self.abrir_con(r)
                    except OSError as ex:
                        self.estado(f"Bajado, pero Windows no sabe abrirlo: {ex}", "mal")
            if al_acabar:
                al_acabar(r, err)
        self.en_hilo(lambda: self.nav.bajar_archivo(rec, claro, raiz, dentro, e.tam, destino), fin, f"Abriendo «{e.nombre}»…")

    def guardar(self, destino=None):
        """Guarda el archivo o RESTAURA la carpeta seleccionada en el PC (nunca pisa nada)."""
        e = self.seleccionado()
        if e is None or isinstance(e, tuple):
            self.avisar("Guardar", "Elige un archivo o una carpeta de la lista.")
            return
        if e.dir and e.otra_clave:
            self.avisar("Otra contraseña", "Esa copia está cifrada con otra contraseña: no se puede restaurar con la tuya.")
            return
        rec, claro, raiz, dentro = self._args(e)
        if not e.dir:
            if destino is None:
                destino = filedialog.asksaveasfilename(parent=self.v, title="Guardar en mi PC", initialfile=e.nombre,
                                                       confirmoverwrite=False)
            if not destino:
                return
            destino = os.path.normpath(destino)
            if os.path.exists(destino):
                self.error("Guardar", f"Ya existe «{destino}». No se pisa: elige otro nombre.")
                return
            self.en_hilo(lambda: self.nav.bajar_archivo(rec, claro, raiz, dentro, e.tam, destino),
                         lambda r, err: self.estado(f"No se pudo guardar: {err}", "mal") if err else
                         self.estado(f"Guardado en {r} (tamaño comprobado).", "bien"), f"Guardando «{e.nombre}»…")
            return
        if destino is None:
            base = filedialog.askdirectory(parent=self.v, title="¿Dónde restauro la carpeta? (se crea una carpeta nueva dentro)")
            if not base:
                return
            destino = os.path.join(base, f"{e.nombre} (restaurado {datetime.datetime.now():%Y-%m-%d %H%M})")
        destino = os.path.normpath(destino)
        if not self.preguntar("Restaurar carpeta", f"Se va a bajar «{e.nombre}» entera a:\n{destino}\n\n"
                              "Es una carpeta nueva: no se pisa nada. Al acabar se comprueba byte a byte. ¿Seguir?"):
            return
        self.en_hilo(lambda: self.nav.bajar_carpeta(rec, claro, raiz, dentro, destino),
                     lambda r, err: self.estado(f"No se pudo restaurar: {err}", "mal") if err else
                     self.estado(f"Restaurada y comprobada en {r}.", "bien"), f"Restaurando «{e.nombre}»…")


# =====================================================================================================
class Buscador(_Base):
    """v2.4 ( repositorio único, parte 1): buscar por nombre en TODOS los aparatos y ver los últimos
    añadidos / borrados o cambiados, leyendo el catálogo común cifrado (no hace falta listar todo el TrueNAS)."""
    ICONO = {"a": "＋", "c": "✎", "b": "✖"}

    def __init__(self, app, recurso, base=""):
        v = self._ventana(app, "Buscar en mis copias", "980x640")
        tema.tope_minimo(v, 760, 420)
        px = tema.px
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.recurso, self.base = recurso, base
        self.nav = app.navegador_nuevo()
        self.lectores = []
        self.filas = {}
        self.abrir_con = getattr(os, "startfile", None)

        cab = ttk.Frame(v, padding=(px(18), px(14), px(18), px(4)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Buscar en todas mis copias", "buscar", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        tema.envolver(ttk.Label(cab, text="Busca por nombre en las copias de todos tus aparatos (este PC, otros PCs y el "
                                "móvil) y mira qué se añadió, cambió o borró en las últimas copias. Lo borrado o cambiado "
                                "se puede recuperar (versión anterior).", style="Sub.TLabel", wraplength=px(920),
                                justify="left"), cab, px(40)).pack(anchor="w", pady=(px(2), 0))
        # dos renglones: buscar arriba y los «últimos» debajo (en uno solo no cabían con la escala alta)
        barra = ttk.Frame(v, padding=(px(18), px(8), px(18), 0))
        barra.pack(fill="x")
        self.texto = tk.StringVar()
        tema.boton(barra, "Buscar", "buscar", "Acento.TButton", command=self.hacer_busqueda).pack(side="right")
        e = ttk.Entry(barra, textvariable=self.texto, width=20)
        e.pack(side="left", fill="x", expand=True, padx=(0, px(6)))
        e.bind("<Return>", lambda _e: self.hacer_busqueda())
        barra2 = ttk.Frame(v, padding=(px(18), px(6), px(18), px(4)))
        barra2.pack(fill="x")
        ttk.Button(barra2, text="Últimos añadidos", style="Mini.TButton", command=lambda: self.ver_ultimos(("a",))).pack(side="left")
        ttk.Button(barra2, text="Últimos borrados / cambiados", style="Mini.TButton",
                   command=lambda: self.ver_ultimos(("c", "b"))).pack(side="left", padx=px(6))
        tema.boton(barra2, "Barra de tiempo", "historial", "Mini.TButton", tam=15,
                   command=lambda: BarraTiempo(self.app, self.recurso, self.base, self.lectores)).pack(side="right")

        marco = ttk.Frame(v, padding=(px(18), px(4)))
        marco.pack(fill="both", expand=True)
        self.arbol = ttk.Treeview(marco, columns=("aparato", "tam", "fecha", "copia"), show="tree headings",
                                  selectmode="browse", height=4)
        for col, txt, ancho, ali in (("#0", "Archivo", 400, "w"), ("aparato", "Aparato", 140, "w"),
                                     ("tam", "Tamaño", 90, "e"), ("fecha", "Modificado", 130, "w"),
                                     ("copia", "En la copia del", 130, "w")):
            self.arbol.heading(col, text=txt)
            self.arbol.column(col, width=px(ancho), anchor=ali)
        sb = ttk.Scrollbar(marco, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")  # antes que la lista: si falta sitio encoge la lista, no desaparece la barra
        self.arbol.pack(side="left", fill="both", expand=True)
        self.arbol.bind("<Double-1>", lambda _e: self.abrir())

        pie = ttk.Frame(v, padding=(px(18), px(8), px(18), px(12)))
        pie.pack(fill="x", side="bottom", before=marco)
        botones = ttk.Frame(pie)
        botones.pack(fill="x")
        ttk.Button(botones, text="Cerrar", command=self.cerrar).pack(side="right")
        tema.boton(botones, "Guardar en mi PC…", "bajar", command=self.guardar).pack(side="right", padx=px(6))
        tema.boton(botones, "Abrir", "abrir", "Acento.TButton", command=self.abrir).pack(side="right")
        self.lbl_estado = tema.envolver(ttk.Label(pie, text="", style="Sub.TLabel", wraplength=px(900), justify="left"),
                                        pie, px(40))
        self.lbl_estado.pack(fill="x", pady=(px(6), 0))
        v.deiconify()
        v.lift()
        self.cargar()

    def estado(self, texto, tipo=""):
        self.lbl_estado.config(text=texto, style={"mal": "Aviso.TLabel", "bien": "Bien.TLabel"}.get(tipo, "Sub.TLabel"))

    def cerrar(self):
        try:
            self.nav.parar()
            self.nav.olvidar()
        except Exception:
            pass
        self.v.destroy()

    def cargar(self):
        cache = os.path.join(boveda.carpeta_datos(), "catalogos")

        def fin(r, err):
            if err:
                self.estado(f"No se pudo leer el catálogo: {err}", "mal")
                return
            self.lectores = r
            if not r:
                self.estado("Todavía no hay catálogo: se crea en la próxima copia de cada aparato (v2.4 / móvil v0.6).", "mal")
                return
            n = sum(len(l.trabajos) for l in r)
            self.estado(f"{len(r)} aparato(s) con catálogo ({n} carpetas copiadas): " +
                        ", ".join(l.nombre for l in r) + ". Escribe un nombre o mira los últimos.", "bien")
            self.ver_ultimos(("a",))
        self.en_hilo(lambda: self.nav.lectores(self.recurso, cache, base=self.base), fin,
                     "Leyendo los catálogos de tus aparatos…")

    @staticmethod
    def _fecha_sello(s):
        try:
            import catalogo
            return catalogo.fecha_de_sello(s).strftime("%Y-%m-%d %H:%M")
        except Exception:
            return s or ""

    def _pintar(self, filas, titulo):
        self.arbol.delete(*self.arbol.get_children())
        self.filas = {}
        for i, d in enumerate(filas):
            iid = f"f{i}"
            self.filas[iid] = d
            ic = self.ICONO.get(d.get("e"), "📄")
            self.arbol.insert("", "end", iid=iid, text=f"{ic}  {d['trabajo']}/{d['r']}",
                              values=(d["aparato"], conexion.texto_tamano(d.get("t", 0)), (d.get("m") or "").replace("T", " ")[:16],
                                      self._fecha_sello(d.get("sello", ""))))
        self.estado(titulo if filas else titulo + " — nada.")

    def hacer_busqueda(self, texto=None):
        import catalogo
        texto = (texto if texto is not None else self.texto.get()).strip()
        if len(texto) < 2:
            self.estado("Escribe al menos 2 letras.", "mal")
            return []
        r = catalogo.buscar(self.lectores, texto)
        self._pintar(r, f"{len(r)} resultado(s) para «{texto}»" + (" (se enseñan los 500 primeros)" if len(r) >= 500 else "") + ".")
        return r

    def ver_ultimos(self, tipos):
        import catalogo
        r = catalogo.ultimos(self.lectores, tipos)
        self._pintar(r, ("Últimos añadidos" if tipos == ("a",) else
                         "Últimos borrados (✖) y cambiados (✎): «Guardar» recupera la versión ANTERIOR") + f" ({len(r)}).")
        return r

    def elegir(self, ruta):
        """Para las pruebas: seleccionar por ruta (trabajo/ruta)."""
        for iid, d in self.filas.items():
            if f"{d['trabajo']}/{d['r']}" == ruta:
                self.arbol.selection_set(iid)
                return True
        return False

    def _seleccion(self):
        sel = self.arbol.selection()
        d = self.filas.get(sel[0]) if sel else None
        if d is None:
            self.avisar("Buscar", "Elige un archivo de la lista.")
            return None, None, None
        lec = next((l for l in self.lectores if l.nombre == d["aparato"]), None)
        if d.get("perdida"):
            self.avisar("Buscar", "Esa versión ya no se guarda: es de una fecha intermedia y, de cada mes (o semestre) "
                        "pasado, se queda una sola. Prueba con una fecha anterior del mismo archivo.")
            return None, None, None
        if d.get("e") in ("c", "b") and d.get("v"):
            # versión ANTERIOR: la copia la movió a _versiones/<sello>/<carpeta>/<ruta>
            dentro = f"_versiones/{d['v']}/{d['trabajo']}/{d['r']}"
            tam = d.get("t") if d["e"] == "b" else None
        else:
            dentro, tam = f"{d['trabajo']}/{d['r']}", d.get("t")
        return d, (self.recurso, "", lec.camino, dentro), tam

    def abrir(self, al_acabar=None):
        d, args, tam = self._seleccion()
        if d is None:
            return
        nombre = d["r"].rsplit("/", 1)[-1]
        destino = os.path.join(boveda.carpeta_datos(), "abiertos", datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"), nombre)

        def fin(r, err):
            if err:
                self.estado(f"No se pudo abrir: {err}", "mal")
            else:
                self.estado(f"Abierto «{nombre}» (copia temporal descifrada).", "bien")
                if self.abrir_con:
                    try:
                        self.abrir_con(r)
                    except OSError as ex:
                        self.estado(f"Bajado, pero Windows no sabe abrirlo: {ex}", "mal")
            if al_acabar:
                al_acabar(r, err)
        self.en_hilo(lambda: self.nav.bajar_archivo(*args, tam, destino), fin, f"Abriendo «{nombre}»…")

    def guardar(self, destino=None):
        d, args, tam = self._seleccion()
        if d is None:
            return
        nombre = d["r"].rsplit("/", 1)[-1]
        if destino is None:
            destino = filedialog.asksaveasfilename(parent=self.v, title="Guardar en mi PC", initialfile=nombre,
                                                   confirmoverwrite=False)
        if not destino:
            return
        destino = os.path.normpath(destino)
        if os.path.exists(destino):
            self.error("Guardar", f"Ya existe «{destino}». No se pisa: elige otro nombre.")
            return
        que = "la versión anterior de " if d.get("e") in ("c", "b") else ""
        self.en_hilo(lambda: self.nav.bajar_archivo(*args, tam, destino),
                     lambda r, err: self.estado(f"No se pudo guardar: {err}", "mal") if err else
                     self.estado(f"Guardado {que}«{nombre}» en {r}.", "bien"), f"Guardando {que}«{nombre}»…")


# =====================================================================================================
class BarraTiempo(_Base):
    """v2.5: elegir una fecha (una de las
    copias hechas) y ver el aparato TAL COMO ESTABA ese día, reconstruido con el catálogo; restaurar archivos o todo
    lo que se ve a una carpeta NUEVA (nunca pisa nada), cogiendo cada archivo de la copia actual o de _versiones."""
    MAX_FILAS = 5000

    def __init__(self, app, recurso, base="", lectores=None):
        v = self._ventana(app, "Barra de tiempo", "1000x680")
        tema.tope_minimo(v, 780, 430)
        px = tema.px
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.recurso, self.base = recurso, base
        self.nav = app.navegador_nuevo()
        self.lectores = lectores or []
        self.opciones = []        # [(lector, trabajo)]
        self.pasadas = []         # sellos del trabajo elegido
        self.ubic = {}            # {ruta: dict} en la fecha elegida
        self.vista = []           # rutas que se ven (tras el filtro)
        self.ultimo_destino = None

        cab = ttk.Frame(v, padding=(px(18), px(14), px(18), px(4)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Barra de tiempo", "historial", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        tema.envolver(ttk.Label(cab, text="Elige un aparato y mueve la barra a cualquier copia anterior: verás todo lo que "
                                "tenía ese día, aunque después lo cambiaras o borraras. Puedes restaurarlo a una carpeta "
                                "nueva (no se pisa nada).", style="Sub.TLabel", wraplength=px(940), justify="left"),
                      cab, px(40)).pack(anchor="w", pady=(px(2), 0))
        f1 = ttk.Frame(v, padding=(px(18), px(8), px(18), px(2)))
        f1.pack(fill="x")
        ttk.Label(f1, text="Aparato y carpeta:").pack(side="left")
        self.combo = ttk.Combobox(f1, state="readonly", width=20)
        self.combo.pack(side="left", padx=px(8), fill="x", expand=True)
        self.combo.bind("<<ComboboxSelected>>", lambda _e: self.elegir_trabajo(self.combo.current()))
        f2 = ttk.Frame(v, padding=(px(18), px(4), px(18), px(2)))
        f2.pack(fill="x")
        # la fecha y las flechas primero: la barra se queda con lo que sobre
        self.lbl_fecha = ttk.Label(f2, text="", style="Grande.TLabel", anchor="e")
        self.lbl_fecha.pack(side="right", padx=(px(10), 0))
        b_ant = ttk.Button(f2, style="Mini.TButton", command=lambda: self.mover(-1))
        tema.poner_icono(b_ant, "atras", 16)
        b_ant.pack(side="left")
        b_sig = ttk.Button(f2, style="Mini.TButton", command=lambda: self.mover(1))
        tema.poner_icono(b_sig, "adelante", 16)
        b_sig.pack(side="right")
        self.escala = tk.Scale(f2, from_=0, to=0, orient="horizontal", showvalue=False, resolution=1,
                               command=lambda _x: self._al_mover())
        tema.fondo_tk(self.escala)
        self.escala.pack(side="left", fill="x", expand=True, padx=px(6))
        self.escala.bind("<ButtonRelease-1>", lambda _e: self.pintar_fecha())
        f3 = ttk.Frame(v, padding=(px(18), px(4), px(18), px(4)))
        f3.pack(fill="x")
        ttk.Label(f3, text="Filtrar (nombre o carpeta):").pack(side="left")
        self.filtro = tk.StringVar()
        self.lbl_resumen = ttk.Label(f3, text="", style="Sub.TLabel")
        self.lbl_resumen.pack(side="right")
        ttk.Button(f3, text="Filtrar", style="Mini.TButton", command=self.filtrar).pack(side="right", padx=px(8))
        e = ttk.Entry(f3, textvariable=self.filtro, width=12)
        e.pack(side="left", padx=(px(8), 0), fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.filtrar())

        marco = ttk.Frame(v, padding=(px(18), px(4)))
        marco.pack(fill="both", expand=True)
        self.arbol = ttk.Treeview(marco, columns=("tam", "fecha", "de"), show="tree headings", selectmode="extended", height=4)
        for col, txt, ancho, ali in (("#0", "Archivo (como estaba ese día)", 400, "w"), ("tam", "Tamaño", 90, "e"),
                                     ("fecha", "Modificado", 130, "w"), ("de", "Se recupera de", 240, "w")):
            self.arbol.heading(col, text=txt)
            self.arbol.column(col, width=px(ancho), anchor=ali)
        sb = ttk.Scrollbar(marco, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")  # antes que la lista: si falta sitio encoge la lista, no desaparece la barra
        self.arbol.pack(side="left", fill="both", expand=True)

        pie = ttk.Frame(v, padding=(px(18), px(8), px(18), px(12)))
        pie.pack(fill="x", side="bottom", before=marco)
        botones = ttk.Frame(pie)
        botones.pack(fill="x")
        ttk.Button(botones, text="Cerrar", command=self.cerrar).pack(side="right")
        ttk.Button(botones, text="Restaurar todo lo que se ve…", command=lambda: self.restaurar(todo=True)).pack(side="right", padx=px(6))
        tema.boton(botones, "Restaurar lo elegido…", "bajar", "Acento.TButton", command=self.restaurar).pack(side="right")
        self.lbl_estado = tema.envolver(ttk.Label(pie, text="", style="Sub.TLabel", wraplength=px(900), justify="left"),
                                        pie, px(40))
        self.lbl_estado.pack(fill="x", pady=(px(6), 0))
        v.deiconify()
        v.lift()
        if self.lectores:
            self._preparar()
        else:
            self.cargar()

    def estado(self, texto, tipo=""):
        self.lbl_estado.config(text=texto, style={"mal": "Aviso.TLabel", "bien": "Bien.TLabel"}.get(tipo, "Sub.TLabel"))

    def cerrar(self):
        try:
            self.nav.parar()
            self.nav.olvidar()
        except Exception:
            pass
        self.v.destroy()

    def cargar(self):
        cache = os.path.join(boveda.carpeta_datos(), "catalogos")

        def fin(r, err):
            if err:
                self.estado(f"No se pudo leer el catálogo: {err}", "mal")
                return
            self.lectores = r or []
            self._preparar()
        self.en_hilo(lambda: self.nav.lectores(self.recurso, cache, base=self.base), fin, "Leyendo los catálogos de tus aparatos…")

    def _preparar(self):
        self.opciones = [(l, t) for l in self.lectores for t in sorted(l.trabajos) if l.pasadas(t)]
        if not self.opciones:
            self.estado("Todavía no hay catálogo: se crea en la próxima copia de cada aparato (v2.4 / móvil v0.6).", "mal")
            return
        self.combo.config(values=[f"{l.nombre}  ›  {t or '(todo)'}" for l, t in self.opciones])
        self.combo.current(0)
        self.elegir_trabajo(0)

    @staticmethod
    def _fecha(s):
        return Buscador._fecha_sello(s)

    def elegir_trabajo(self, i):
        self.lec, self.trabajo = self.opciones[i]
        self.pasadas = self.lec.pasadas(self.trabajo)
        self.escala.config(from_=0, to=max(0, len(self.pasadas) - 1))
        self.escala.set(len(self.pasadas) - 1)
        self.pintar_fecha()

    def _al_mover(self):
        if self.pasadas:
            self.lbl_fecha.config(text=self._fecha(self.pasadas[int(self.escala.get())]))

    def mover(self, d):
        if not self.pasadas:
            return
        self.escala.set(min(len(self.pasadas) - 1, max(0, int(self.escala.get()) + d)))
        self.pintar_fecha()

    def elegir_pasada(self, sello):
        """Para las pruebas: poner la barra en la copia de ese sello (o la última anterior)."""
        i = max([k for k, s in enumerate(self.pasadas) if s <= sello] or [0])
        self.escala.set(i)
        self.pintar_fecha()
        return self.pasadas[i]

    @property
    def sello(self):
        return self.pasadas[int(self.escala.get())] if self.pasadas else None

    def pintar_fecha(self):
        if not self.pasadas:
            return
        s = self.sello
        self.lbl_fecha.config(text=self._fecha(s))
        try:
            self.ubic = self.lec.ubicaciones(self.trabajo, s)
        except Exception as ex:  # noqa
            self.estado(f"No se pudo reconstruir esa fecha: {ex}", "mal")
            return
        self.filtrar()
        n_ver = sum(1 for x in self.ubic.values() if x["version"])
        tot = sum(x.get("t", 0) for x in self.ubic.values())
        ultima = s == self.pasadas[-1]
        self.estado(f"{self.lec.nombre} › {self.trabajo} el {self._fecha(s)}: {len(self.ubic)} archivos "
                    f"({conexion.texto_tamano(tot)})." + ("" if ultima else f" {n_ver} se cambiaron o borraron después: "
                                                          "se recuperan de la versión guardada."), "bien")

    def filtrar(self, texto=None):
        import catalogo
        if texto is not None:
            self.filtro.set(texto)
        clave = catalogo._plano(self.filtro.get().strip())
        self.vista = sorted(r for r in self.ubic if not clave or clave in catalogo._plano(r))
        self.arbol.delete(*self.arbol.get_children())
        for k, r in enumerate(self.vista[: self.MAX_FILAS]):
            x = self.ubic[r]
            de = ("versión guardada el " + self._fecha(x["version"])) if x["version"] else "copia actual"
            self.arbol.insert("", "end", iid=f"r{k}", text=("🕓  " if x["version"] else "📄  ") + r,
                              values=(conexion.texto_tamano(x.get("t", 0)), (x.get("m") or "").replace("T", " ")[:16], de))
        mas = f" (se enseñan {self.MAX_FILAS}; filtra para ver el resto)" if len(self.vista) > self.MAX_FILAS else ""
        self.lbl_resumen.config(text=f"{len(self.vista)} de {len(self.ubic)}{mas}")
        return self.vista

    def elegir(self, rutas):
        """Para las pruebas: seleccionar por ruta."""
        ids = [f"r{k}" for k, r in enumerate(self.vista[: self.MAX_FILAS]) if r in rutas]
        self.arbol.selection_set(ids)
        return len(ids)

    def restaurar(self, todo=False, carpeta_madre=None, al_acabar=None):
        if todo:
            rutas = list(self.vista)
        else:
            rutas = [self.vista[int(i[1:])] for i in self.arbol.selection()]
        if not rutas:
            self.avisar("Restaurar", "Elige uno o varios archivos de la lista (o usa «Restaurar todo lo que se ve»).")
            return
        if carpeta_madre is None:
            carpeta_madre = filedialog.askdirectory(parent=self.v, title="¿Dónde creo la carpeta con lo restaurado?")
        if not carpeta_madre:
            return
        fecha = self._fecha(self.sello).replace(":", "h")
        nombre = f"Restaurado {self.lec.nombre} {fecha}"
        destino = os.path.join(carpeta_madre, nombre)
        k = 2
        while os.path.exists(destino):
            destino = os.path.join(carpeta_madre, f"{nombre} ({k})")
            k += 1
        ubic = {r: self.ubic[r] for r in rutas}
        tot = sum(x.get("t", 0) for x in ubic.values())

        def fin(r, err):
            if err:
                self.estado(f"No se pudo restaurar: {err}", "mal")
            else:
                self.ultimo_destino = r[0]
                self.estado(f"Restaurados y comprobados {r[1]} archivo(s) ({conexion.texto_tamano(tot)}) como estaban el "
                            f"{self._fecha(self.sello)}, en «{r[0]}».", "bien")
            if al_acabar:
                al_acabar(r, err)
        self.en_hilo(lambda: self.nav.bajar_lista(self.recurso, self.lec.camino, ubic, destino), fin,
                     f"Restaurando {len(ubic)} archivo(s) ({conexion.texto_tamano(tot)})…")


# =====================================================================================================
class Ajustes(_Base):
    """v2.9: página con tarjetas y desplazamiento, pie fijo con «Cerrar». Tarjeta nueva «Contraseñas guardadas»: cada contraseña con su nombre, para qué es, si está guardada y
    «Cambiar» / «Borrar»; y «Borrar todas»."""
    TEXTO_ANIOS = {0: "Para siempre", "escalonado": "Escalonado", 1: "1 año", 2: "2 años", 5: "5 años"}

    def __init__(self, app):
        px = tema.px
        v = self._ventana(app, "Ajustes", "780x760")
        tema.tope_minimo(v, 640, 420)
        v.protocol("WM_DELETE_WINDOW", self.cerrar)
        # pie fijo (siempre a la vista)
        pie = ttk.Frame(v, padding=(px(20), px(8), px(20), px(12)))
        pie.pack(fill="x", side="bottom")
        ttk.Frame(v, style="Linea.TFrame", height=1).pack(fill="x", side="bottom")
        ttk.Button(pie, text="Cerrar", command=self.cerrar).pack(side="right")
        self.lbl_estado = ttk.Label(pie, text="", style="Sub.TLabel", wraplength=px(560), justify="left")
        self.lbl_estado.pack(side="left", fill="x", expand=True)
        pie.bind("<Configure>", lambda e: self.lbl_estado.config(wraplength=max(px(160), e.width - px(170))))
        cab = ttk.Frame(v, padding=(px(20), px(14), px(20), px(8)))
        cab.pack(fill="x")
        tema.etiqueta_icono(cab, "Ajustes", "ajustes", "enlace", "Titulo.TLabel", 24).pack(anchor="w")
        ttk.Frame(v, style="Linea.TFrame", height=1).pack(fill="x")
        self.despl = tema.Desplazable(v, pagina=True, padding=(px(18), px(12), px(18), px(6)))
        self.despl.pack(fill="both", expand=True)
        self.lienzo = self.despl.lienzo
        caja = self.despl.interior

        # --- conexión y destino ---
        t1 = self._tarjeta(caja, "Conexión y destino", "servidor")
        self.lbl_destino = ttk.Label(t1, text="", wraplength=px(640), justify="left")
        self.lbl_destino.pack(anchor="w")
        ttk.Button(t1, text="Cambiar configuración…", command=self.cambiar_configuracion).pack(anchor="w", pady=(px(8), 0))
        ttk.Label(t1, text="Dirección, destino, qué copiar y copia automática. No se borra nada de lo guardado: solo cambia lo "
                  "que toques, y te pide confirmación (o «Volver a lo que tenía»).", style="Sub.TLabel",
                  wraplength=px(640), justify="left").pack(anchor="w", pady=(px(4), 0))

        # --- v2.13: copia automática, cada cuánto ---
        ta = self._tarjeta(caja, "Copia automática", "reloj")
        self.lbl_auto = ttk.Label(ta, text="", wraplength=px(640), justify="left")
        self.lbl_auto.pack(anchor="w")
        self.var_auto = tk.BooleanVar(value=automatico.activa())
        ttk.Checkbutton(ta, text="Copiar automáticamente", variable=self.var_auto,
                        command=self._auto_marcada).pack(anchor="w", pady=(px(6), px(2)))
        self.sel_periodo = selector_periodo.Selector(ta, periodo.de_config(self.app.config), ancho_texto=px(600)).pack(
            anchor="w", padx=px(12), fill="x")
        fila_a = ttk.Frame(ta)
        fila_a.pack(anchor="w", pady=(px(8), 0))
        ttk.Button(fila_a, text="Guardar copia automática", style="Acento.TButton",
                   command=self.guardar_automatica).pack(side="left")
        ttk.Label(ta, text="Si la activas, la contraseña de cifrado se guarda protegida por Windows (solo tu usuario en "
                  "este equipo puede abrirla). Con red y enchufado; si el equipo estaba apagado, al encenderlo.",
                  style="Sub.TLabel", wraplength=px(640), justify="left").pack(anchor="w", pady=(px(4), 0))
        self._poner_auto()
        self._auto_marcada()

        # --- contraseñas guardadas ---
        t2 = self._tarjeta(caja, "Contraseñas guardadas", "llave")
        ttk.Label(t2, text="Lo que este equipo tiene guardado para no preguntártelo cada vez. «Borrar» solo hace que este "
                  "equipo lo olvide: no cambia la contraseña de verdad ni borra ninguna copia.", style="Sub.TLabel",
                  wraplength=px(640), justify="left").pack(anchor="w")

        # 1) TrueNAS
        self._subtitulo(t2, "Contraseña del TrueNAS", "Para entrar al NAS: tu usuario y contraseña del TrueNAS.")
        rej = ttk.Frame(t2)
        rej.pack(fill="x")
        self.var_usuario = tk.StringVar(value=app._usuario())
        self.var_pass = tk.StringVar(value=(app.datos_boveda or {}).get("centro_smb", ""))
        ttk.Label(rej, text="Usuario del TrueNAS:").grid(row=0, column=0, sticky="w", pady=px(3))
        ttk.Entry(rej, textvariable=self.var_usuario, width=30).grid(row=0, column=1, sticky="we", padx=px(8), pady=px(3))
        ttk.Label(rej, text="Contraseña del TrueNAS:").grid(row=1, column=0, sticky="w", pady=px(3))
        self.campo_pass = tema.CampoClave(rej, self.var_pass, ancho=30)
        self.campo_pass.grid(row=1, column=1, sticky="we", padx=px(8), pady=px(3))
        rej.columnconfigure(1, weight=1)
        fila = ttk.Frame(t2)
        fila.pack(fill="x", pady=(px(6), 0))
        ttk.Button(fila, text="Comprobar y guardar", style="Acento.TButton", command=self.comprobar_y_guardar).pack(side="left")
        self.b_borrar_nas = tema.boton(fila, "Borrar", "papelera", "Peligro.TButton", command=self.borrar_truenas)
        self.b_borrar_nas.pack(side="left", padx=px(6))
        self.lbl_pass = ttk.Label(t2, text="", style="Bien.TLabel", wraplength=px(640), justify="left")
        self.lbl_pass.pack(anchor="w", pady=(px(4), 0))
        self._poner_truenas()

        # 2) cifrado
        self._subtitulo(t2, "Contraseña de cifrado", "La que cifra tus copias; sin ella no se pueden leer.")
        self.lbl_maestra = ttk.Label(t2, text="", wraplength=px(640), justify="left")
        self.lbl_maestra.pack(anchor="w")
        fila3 = ttk.Frame(t2)
        fila3.pack(fill="x", pady=(px(6), 0))
        self.b_maestra = ttk.Button(fila3, text="", command=self.alternar_recordar)
        self.b_maestra.pack(side="left")
        ttk.Button(fila3, text="Cambiar…", command=self.cambiar_cifrado).pack(side="left", padx=px(6))
        self._poner_maestra()

        # 3) VeraCrypt
        self._subtitulo(t2, "Contraseña de VeraCrypt", "La de tus discos cifrados con VeraCrypt (la misma para todos los volúmenes).")
        self.lbl_vc = ttk.Label(t2, text="", wraplength=px(640), justify="left")
        self.lbl_vc.pack(anchor="w")
        fila4 = ttk.Frame(t2)
        fila4.pack(fill="x", pady=(px(6), 0))
        self.b_vc_guardar = ttk.Button(fila4, text="Guardar…", command=self.guardar_veracrypt)
        self.b_vc_guardar.pack(side="left")
        self.b_vc_borrar = tema.boton(fila4, "Borrar", "papelera", "Peligro.TButton", command=self.borrar_veracrypt)
        self.b_vc_borrar.pack(side="left", padx=px(6))
        self._poner_veracrypt()

        ttk.Frame(t2, style="Linea.TFrame", height=1).pack(fill="x", pady=(px(14), px(10)))
        fila5 = ttk.Frame(t2)
        fila5.pack(fill="x")
        self.b_borrar_todas = tema.boton(fila5, "Borrar todas…", "papelera", "Peligro.TButton", command=self.borrar_todas)
        self.b_borrar_todas.pack(side="left")
        lbl5 = ttk.Label(fila5, text="Este equipo olvida las tres y desactiva la copia automática. No toca el TrueNAS.",
                         style="Sub.TLabel", wraplength=px(440), justify="left")
        lbl5._ancho_propio = lambda a: a - px(36 + 32 + 190)
        lbl5.pack(side="left", padx=px(10))

        # --- aviso de copia atrasada ---
        t5 = self._tarjeta(caja, "Aviso de copia atrasada", "reloj")
        fila5b = ttk.Frame(t5)
        fila5b.pack(anchor="w")
        ttk.Label(fila5b, text="Avisarme si pasan").pack(side="left")
        try:
            import sys as _sys
            plazo = _sys.modules[type(app).__module__].dias_aviso_config(app.config)
        except Exception:
            plazo = 15
        self.var_plazo = tk.StringVar(value=str(plazo))
        cb = ttk.Combobox(fila5b, textvariable=self.var_plazo, values=("3", "7", "15", "30", "60"), width=4, state="readonly")
        cb.pack(side="left", padx=px(6))
        cb.bind("<<ComboboxSelected>>", lambda e: self.cambiar_plazo())
        # la rueda sobre el desplegable desplaza la ventana, no cambia los días sin querer
        cb.bind("<MouseWheel>", lambda e: (self.lienzo.yview_scroll(int(-e.delta / 120), "units"), "break")[1])
        ttk.Label(fila5b, text="días sin una copia completa y verificada.").pack(side="left")
        ttk.Label(t5, text="15 días es lo recomendado. Lo vigila esta app (no el TrueNAS): aviso de Windows cada día y el "
                  "inicio en rojo.", style="Sub.TLabel", wraplength=px(640), justify="left").pack(anchor="w", pady=(px(4), 0))

        # --- cuánto se guardan las versiones antiguas ---
        t6 = self._tarjeta(caja, "Versiones antiguas", "historial")
        fila6 = ttk.Frame(t6)
        fila6.pack(anchor="w")
        ttk.Label(fila6, text="Guardar lo cambiado o borrado:").pack(side="left")
        try:
            import sys as _sys
            anios = _sys.modules[type(app).__module__].anios_versiones_config(app.config)
        except Exception:
            anios = 0
        self.var_versiones = tk.StringVar(value=self.TEXTO_ANIOS[anios])
        cb6 = ttk.Combobox(fila6, textvariable=self.var_versiones, values=tuple(self.TEXTO_ANIOS.values()), width=13,
                           state="readonly")
        cb6.pack(side="left", padx=px(6))
        cb6.bind("<<ComboboxSelected>>", lambda e: self.cambiar_versiones())
        cb6.bind("<MouseWheel>", lambda e: (self.lienzo.yview_scroll(int(-e.delta / 120), "units"), "break")[1])
        ttk.Label(t6, text="«Para siempre» (recomendado): nunca se borra nada solo. «Escalonado»: todas las del último mes, "
                  "una al mes durante 6 meses y una cada 6 meses para siempre. Con un plazo, al acabar cada copia se "
                  "borran del TrueNAS las versiones más viejas que ese plazo (y dejan de salir en la barra de tiempo). "
                  "Para quitar algo concreto: «Ver mis copias» › «Borrar de la copia».",
                  style="Sub.TLabel", wraplength=px(640), justify="left").pack(anchor="w", pady=(px(4), 0))

        fila6b = ttk.Frame(t6)
        fila6b.pack(anchor="w", pady=(px(8), 0))
        self.var_verif = tk.BooleanVar(value=bool(int(app.config.get("verificar_todo_cada_dias", 0) or 0)))
        ttk.Checkbutton(fila6b, text="Comprobar cada vez solo lo nuevo, y la copia entera una vez al mes (más rápido)",
                        variable=self.var_verif, command=self.cambiar_verificacion).pack(side="left")

        # --- volúmenes VeraCrypt ---
        try:
            import ventanas_locales
            ventanas_locales.tarjeta_volumenes(self, caja)
        except Exception as e:
            ttk.Label(caja, text=f"(No se pudo mostrar la tarjeta de volúmenes: {e})", style="Aviso.TLabel").pack(anchor="w")

        # --- aspecto ---
        t4 = self._tarjeta(caja, "Aspecto", "ojo")
        self.var_tema = tk.StringVar(value=app.config.get("tema", "auto"))
        fila4b = ttk.Frame(t4)
        fila4b.pack(anchor="w")
        for texto, val in (("Como Windows", "auto"), ("Claro", "claro"), ("Oscuro", "oscuro")):
            ttk.Radiobutton(fila4b, text=texto, value=val, variable=self.var_tema,
                            command=self.cambiar_tema).pack(side="left", padx=(0, px(14)))
        import sys as _sys
        ttk.Label(caja, text=f"Copias de seguridad {getattr(_sys.modules[type(app).__module__], 'VERSION', '')}",
                  style="Pequena.Pagina.TLabel").pack(anchor="e", pady=(0, px(4)))
        self.despl.al_cambiar_ancho = lambda a: tema.ajustar_textos(caja, a, margen=px(36 + 32 + 20))
        self._poner_destino()
        v.deiconify()
        v.lift()

    # ---- piezas ----
    def _tarjeta(self, padre, titulo, icono=None):
        return tema.tarjeta(padre, titulo, icono)

    def _subtitulo(self, padre, nombre, para_que):
        """Nombre de la contraseña y PARA QUÉ es, siempre igual en toda la app."""
        px = tema.px
        ttk.Frame(padre, style="Linea.TFrame", height=1).pack(fill="x", pady=(px(14), px(10)))
        ttk.Label(padre, text=nombre, style="Negrita.TLabel").pack(anchor="w")
        ttk.Label(padre, text=para_que, style="Sub.TLabel", wraplength=px(640), justify="left").pack(
            anchor="w", pady=(0, px(6)))

    def estado(self, texto, tipo=""):
        self.lbl_estado.config(text=texto, style={"mal": "Aviso.TLabel", "bien": "Bien.TLabel"}.get(tipo, "Sub.TLabel"))

    def cerrar(self):
        self.var_pass.set("")
        self.v.destroy()

    def _poner_destino(self):
        c = self.app.config.get("centro") or {}
        if c.get("recurso"):
            dest = c.get("recurso", "") + ("/" + c["carpeta"] if c.get("carpeta") else "")
            self.lbl_destino.config(text=f"TrueNAS: {' / '.join(c.get('direcciones', [])) or '?'}\n"
                                         f"Usuario del TrueNAS: «{self.app._usuario()}»\nDestino de las copias: {dest}")
        else:
            self.lbl_destino.config(text="Destino de las copias: " + (" | ".join(c.get("rutas", [])) or "sin elegir"))

    def cambiar_versiones(self):
        import sys as _sys
        _app = _sys.modules[type(self.app).__module__]
        antes = _app.anios_versiones_config(self.app.config)
        nuevo = next((k for k, t in self.TEXTO_ANIOS.items() if t == self.var_versiones.get()), 0)
        if nuevo == antes:
            return
        if nuevo == "escalonado":
            if not self.preguntar("Versiones antiguas",
                                  "Desde ahora, al acabar cada copia se quedan en el TrueNAS todas las versiones del último "
                                  "mes, una al mes durante 6 meses y una cada 6 meses para siempre. Las intermedias se "
                                  "quitan y no se pueden recuperar.\n\n¿Seguro?"):
                self.var_versiones.set(self.TEXTO_ANIOS[antes])
                self.estado("No se ha cambiado nada.")
                return
        elif nuevo and (not antes or antes == "escalonado" or nuevo < antes):
            if not self.preguntar("Versiones antiguas",
                                  f"Desde ahora, al acabar cada copia se BORRARÁN del TrueNAS las versiones antiguas de más "
                                  f"de {self.TEXTO_ANIOS[nuevo]} (lo que cambiaste o borraste hace más de ese tiempo). "
                                  "También desaparecen de la barra de tiempo. Lo borrado no se puede recuperar.\n\n"
                                  "¿Seguro?"):
                self.var_versiones.set(self.TEXTO_ANIOS[antes])
                self.estado("No se ha cambiado nada.")
                return
        self.app.config["versiones_guardar_anios"] = nuevo
        _app.escribir_config(self.app.config)
        self.estado("Las versiones antiguas se guardan para siempre." if not nuevo else
                    "Versiones escalonadas: último mes, una al mes y una cada 6 meses." if nuevo == "escalonado" else
                    f"Se guardan {self.TEXTO_ANIOS[nuevo]}; lo más viejo se borra al acabar cada copia.", "bien")

    def cambiar_verificacion(self):
        import sys as _sys
        self.app.config["verificar_todo_cada_dias"] = 30 if self.var_verif.get() else 0
        _sys.modules[type(self.app).__module__].escribir_config(self.app.config)
        self.estado("Se comprueba lo nuevo en cada copia y todo una vez al mes." if self.var_verif.get() else
                    "Se comprueba la copia entera cada vez.", "bien")

    def cambiar_plazo(self):
        import sys as _sys
        _app = _sys.modules[type(self.app).__module__]
        self.app.config["avisar_si_mas_de_dias"] = int(self.var_plazo.get())
        self.app.config["aviso_elegido"] = True
        _app.escribir_config(self.app.config)
        self.estado(f"Aviso a los {self.var_plazo.get()} días.", "bien")
        try:
            self.app._poner_resumen()
        except Exception:
            pass

    # ---- v2.13: copia automática ----
    def _poner_auto(self):
        if automatico.activa():
            p = periodo.de_config(self.app.config)
            self.lbl_auto.config(text=f"✓ Activada: {periodo.texto(p)}. Próxima: {periodo.texto_proxima(p)}.",
                                 style="Bien.TLabel")
        else:
            self.lbl_auto.config(text="Desactivada: las copias se hacen solo cuando pulsas «Copia de seguridad».",
                                 style="TLabel")

    def _auto_marcada(self):
        self.sel_periodo.activar(self.var_auto.get())

    def guardar_automatica(self):
        activa = bool(self.var_auto.get())
        p = None
        if activa:
            pr = self.sel_periodo.problema()
            if pr:
                self.lbl_estado.config(text=pr)
                return
            p = self.sel_periodo.valor()
        error = self.app.guardar_automatica(activa, p)
        self._poner_auto()
        if error:
            self.lbl_estado.config(text="✗ " + error)
        else:
            self.lbl_estado.config(text="✓ Guardado: " + (f"copia automática {periodo.texto(p)}." if activa
                                                          else "copia automática desactivada."))

    def cambiar_configuracion(self):
        self.app._asistente(primera_vez=False)
        try:
            self.var_auto.set(automatico.activa())
            self._poner_auto()
        except Exception:
            pass
        self._poner_destino()
        self.var_usuario.set(self.app._usuario())
        self.var_pass.set((self.app.datos_boveda or {}).get("centro_smb", ""))
        self._poner_truenas()
        self._poner_maestra()

    # ---- contraseña del TrueNAS ----
    def _poner_truenas(self):
        if (self.app.datos_boveda or {}).get("centro_smb"):
            self.lbl_pass.config(text=f"✓ Guardada para «{self.app._usuario()}», cifrada en este equipo.", style="Bien.TLabel")
            self.b_borrar_nas.state(["!disabled"])
        else:
            self.lbl_pass.config(text="No guardada: escríbela y pulsa «Comprobar y guardar».", style="Sub.TLabel")
            self.b_borrar_nas.state(["disabled"])

    def comprobar_y_guardar(self):
        u, c = self.var_usuario.get().strip(), self.var_pass.get()
        if not u or not c:
            self.lbl_pass.config(text="Faltan el usuario o la contraseña del TrueNAS.", style="Aviso.TLabel")
            return
        antes_u = self.app._usuario()
        antes_c = (self.app.datos_boveda or {}).get("centro_smb", "")
        dirs = (self.app.config.get("centro") or {}).get("direcciones") or []

        def fin(host, err):
            if err:
                self.lbl_pass.config(text=f"No se pudo entrar: {str(err).rstrip('.')}. No se ha cambiado nada.", style="Aviso.TLabel")
                return
            if (u, c) == (antes_u, antes_c):
                self.lbl_pass.config(text=f"✓ Conecta bien con {host}. Ya estaba guardada: nada que cambiar.",
                                     style="Bien.TLabel")
                return
            if not self.preguntar("Cambiar usuario o contraseña del TrueNAS",
                                  f"Conecta bien con {host} como «{u}».\n\n¿Guardar este usuario y contraseña del TrueNAS "
                                  f"en lugar de los anteriores («{antes_u}»)?"):
                self.lbl_pass.config(text="No se ha cambiado nada.", style="Sub.TLabel")
                return
            self.app.guardar_usuario_truenas(u, c)
            self.app._poner_resumen()
            self._poner_destino()
            self.b_borrar_nas.state(["!disabled"])
            self.lbl_pass.config(text="✓ Guardados (cifrados en este equipo).", style="Bien.TLabel")
        self.en_hilo(lambda: conexion.ConexionTrueNAS(dirs, u, c).conectar(), fin, "Comprobando con el TrueNAS…")

    def borrar_truenas(self):
        if not self.preguntar("Borrar la contraseña del TrueNAS",
                              "Este equipo olvidará la contraseña del TrueNAS (el usuario se queda escrito).\n\n"
                              "No se podrá copiar ni ver las copias hasta que la vuelvas a escribir aquí. La copia "
                              "automática fallará mientras tanto. No se borra nada del TrueNAS.\n\n¿Borrarla?"):
            return
        self.app.datos_boveda = dict(self.app.datos_boveda or {})
        self.app.datos_boveda.pop("centro_smb", None)
        boveda.guardar(self.app.maestra, self.app.datos_boveda)
        self.app.motor.olvidar_clave()
        self.app._crear_motor()
        self.app.log("Contraseña del TrueNAS borrada de este equipo.")
        self.var_pass.set("")
        self._poner_truenas()
        self.estado("Contraseña del TrueNAS borrada de este equipo.", "bien")

    # ---- contraseña de cifrado ----
    def _poner_maestra(self):
        if automatico.recordada():
            self.lbl_maestra.config(text="Recordada en este equipo, protegida por Windows (solo tu usuario de Windows en este "
                                         "PC puede abrirla). Al abrir el programa no te la pide.")
            self.b_maestra.config(text="Borrar de este equipo")
        else:
            txt = "No está recordada: se pide cada vez que abres el programa."
            if automatico.activa():
                txt += " (La copia automática sí la guarda, protegida por Windows, para poder copiar sola.)"
            self.lbl_maestra.config(text=txt)
            self.b_maestra.config(text="Recordarla en este equipo")

    def alternar_recordar(self):
        if automatico.recordada():
            msg = "Se olvidará en este equipo y te la pedirá al abrir el programa."
            if automatico.activa():
                msg += ("\n\nOjo: la copia automática la sigue guardando para poder copiar sola. Si quieres que no quede "
                        "guardada en ningún sitio, desactiva también la copia automática en «Cambiar configuración».")
            if not self.preguntar("Borrar la contraseña de cifrado de este equipo", msg + "\n\n¿Olvidarla?"):
                return
            automatico.olvidar_recordada()
            self.estado("Contraseña de cifrado olvidada en este equipo.", "bien")
        else:
            automatico.recordar_maestra(self.app.maestra)
            self.estado("Contraseña de cifrado recordada (protegida por Windows).", "bien")
        self._poner_maestra()

    TEXTO_CAMBIAR_CIFRADO = (
        "La contraseña de cifrado es la llave de tus copias. Cambiarla aquí hace que ESTE equipo cifre con la nueva a "
        "partir de ahora.\n\n"
        "· Las copias que ya haya en el TrueNAS NO cambian: se siguen abriendo solo con la contraseña anterior.\n"
        "· Si este equipo ya había copiado, las copias nuevas irán a una carpeta nueva, al lado de la anterior, para no "
        "mezclar dos contraseñas (la primera copia volverá a subirlo todo).\n"
        "· Si quieres ver desde aquí las copias del móvil u otro PC, pon la MISMA que usan ellos.\n\n"
        "Apúntala en un sitio seguro: si se pierde, las copias no se pueden recuperar.")

    def cambiar_cifrado(self, nueva=None):
        """«Cambiar…» la contraseña de cifrado (nueva= para las pruebas)."""
        if nueva is None:
            if not self.preguntar("Cambiar la contraseña de cifrado", self.TEXTO_CAMBIAR_CIFRADO + "\n\n¿Seguir?"):
                return None
            nueva = tema.dialogo_clave(self.v, "Contraseña de cifrado nueva",
                                       "Es la que cifrará tus copias desde ahora; sin ella no se pueden leer. Mínimo 10 "
                                       "caracteres; mejor una frase de varias palabras. Sin ñ ni tildes.", repetir=True,
                                       boton_ok="Cambiar", minimo=10, texto_campo="Contraseña de cifrado nueva:",
                                       validar=motor.problema_clave_cifrado)
            if not nueva:
                self.estado("No se ha cambiado nada.")
                return None
        try:
            texto = self.app.cambiar_cifrado(nueva)
        except Exception as e:
            self.error("Cambiar la contraseña de cifrado", f"No se ha podido cambiar: {e}")
            return None
        self._poner_maestra()
        self._poner_destino()
        self._poner_veracrypt()
        self.estado(texto, "bien")
        if "carpeta" in texto.lower():
            self.avisar("Contraseña de cifrado cambiada", texto)
        return texto

    # ---- contraseña de VeraCrypt ----
    def _poner_veracrypt(self):
        donde = self.app.clave_vc_guardada()
        if donde == "truenas":
            self.lbl_vc.config(text="Guardada en el TrueNAS, cifrada con una llave que solo tiene este equipo (protegida por "
                                    "Windows). «Copia de seguridad» y «Sincronizar pen» montan sin preguntar; sin conexión "
                                    "con el TrueNAS te la pide a mano.")
        elif donde == "pc":
            self.lbl_vc.config(text="Guardada en este equipo, protegida por Windows (forma de las versiones anteriores). Se "
                                    "pasará sola al TrueNAS, cifrada con una llave de este equipo, en cuanto haya conexión.")
        else:
            self.lbl_vc.config(text="No guardada: la app la pide UNA vez al pulsar «Copia de seguridad» o «Sincronizar pen» "
                                    "(vale para todos los volúmenes de ese momento) y luego la olvida.")
        self.b_vc_guardar.config(text="Cambiar…" if donde else "Guardar…")
        self.b_vc_borrar.state(["!disabled"] if donde else ["disabled"])

    def guardar_veracrypt(self, clave=None, al_acabar=None):
        """Guarda (o cambia) la contraseña de VeraCrypt: al TrueNAS, cifrada con una llave de este equipo."""
        if clave is None:
            clave = tema.dialogo_clave(
                self.v, "Contraseña de VeraCrypt",
                "Es la de tus discos cifrados (la misma para todos los volúmenes). Se guarda en el TrueNAS, cifrada con "
                "una llave que se queda en este equipo protegida por Windows: hacen falta las dos cosas para abrirla.\n\n"
                "No cambia la contraseña de tus discos: solo lo que la app recuerda.", boton_ok="Guardar",
                texto_campo="Contraseña de VeraCrypt:")
        if not clave:
            return

        def fin(_r, err):
            if err:
                self.estado(f"No se ha guardado: {err}. (Hace falta llegar al TrueNAS: en casa o con la VPN.)", "mal")
            else:
                self.estado("Contraseña de VeraCrypt guardada en el TrueNAS (cifrada con la llave de este equipo).", "bien")
            self._poner_veracrypt()
            if al_acabar:
                al_acabar(_r, err)
        self.en_hilo(lambda: self.app.guardar_clave_vc(clave), fin, "Guardando en el TrueNAS…")

    def borrar_veracrypt(self, al_acabar=None):
        if not self.preguntar("Borrar la contraseña de VeraCrypt",
                              "Este equipo olvidará la contraseña de VeraCrypt: se borra el archivo cifrado del TrueNAS y "
                              "la llave de este equipo. La app la pedirá cada vez que tenga que montar algo, y la copia "
                              "automática no copiará lo cifrado que no esté montado.\n\nNo cambia la contraseña de tus "
                              "discos.\n\n¿Borrarla?"):
            return

        def fin(avisos, err):
            self._poner_veracrypt()
            if err:
                self.estado(f"No se pudo borrar del todo: {err}", "mal")
            else:
                self.estado("Contraseña de VeraCrypt olvidada. " + " ".join(avisos or []), "bien")
            if al_acabar:
                al_acabar(avisos, err)
        self.en_hilo(self.app.borrar_clave_vc, fin, "Borrando…")

    def borrar_todas(self, al_acabar=None):
        if not self.preguntar("Borrar todas las contraseñas guardadas",
                              "Este equipo olvidará:\n\n  · la contraseña del TrueNAS\n  · la contraseña de cifrado "
                              "recordada (te la pedirá al abrir)\n  · la contraseña de VeraCrypt\n\ny se desactiva la copia "
                              "automática.\n\nNo se borra nada del TrueNAS ni de tus discos, y no cambia ninguna contraseña "
                              "de verdad. (Para cambiar la contraseña de cifrado está «Cambiar…».)\n\n¿Borrarlas?"):
            return

        def fin(r, err):
            self.var_pass.set("")
            self._poner_truenas()
            self._poner_maestra()
            self._poner_veracrypt()
            if err:
                self.estado(f"No se pudo borrar todo: {err}", "mal")
            else:
                hecho, avisos = r
                self.estado("Borradas de este equipo: " + ", ".join(hecho) + ". " + " ".join(avisos), "bien")
            try:
                self.app.refrescar_panel()
            except Exception:
                pass
            if al_acabar:
                al_acabar(r, err)
        self.en_hilo(self.app.borrar_todas_las_claves, fin, "Borrando…")

    # ---- aspecto ----
    def cambiar_tema(self):
        val = self.var_tema.get()
        self.app.config["tema"] = val
        self.app.guardar_config()
        self.app.aplicar_tema()
        # esta ventana se vuelve a abrir para que salga entera con los colores nuevos
        self.v.destroy()
        nueva = self.app.ajustes()
        nueva.estado("Aspecto cambiado.", "bien")
        try:
            nueva.lienzo.yview_moveto(1.0)
        except Exception:
            pass
