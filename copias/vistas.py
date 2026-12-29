"""
vistas.py — v2.17: las cuatro vistas de «Ver mis copias», como en el Explorador de Windows (y como el móvil 1.3.7).
La lista (Treeview) sigue siendo el MODELO: guarda los elementos y la selección. «Lista» y «Detalles» son la propia
tabla; «Iconos grandes» e «Iconos pequeños» la tapan con una cuadrícula que selecciona en la tabla, así que abrir,
guardar y borrar funcionan igual en las cuatro.
"""
import tkinter as tk
from tkinter import ttk

import tema

VISTAS = (("grandes", "Iconos grandes"), ("pequenos", "Iconos pequeños"), ("lista", "Lista"), ("detalles", "Detalles"))
# (ancho de celda, alto de celda, tamaño del icono), «a 100 %»
_MEDIDAS = {"grandes": (132, 116, 48), "pequenos": (96, 74, 24)}


def vista_guardada(config):
    v = config.get("vista_archivos")
    return v if v in dict(VISTAS) else "detalles"


class Vistas:
    def __init__(self, marco, arbol, barra, al_abrir, inicial="detalles", al_cambiar=None):
        self.marco, self.arbol, self.barra = marco, arbol, barra
        self.al_abrir, self.al_cambiar = al_abrir, al_cambiar
        self.iconos, self.nombres = {}, {}   # por iid
        self.celdas = {}   # iid -> (marco de selección, columna, fila)
        self.columnas = 1
        self.actual = "detalles"
        self.lienzo = tk.Canvas(marco, bg=tema.C["campo"] if "campo" in tema.C else tema.C.get("registro", "white"),
                                highlightthickness=0, takefocus=1)
        self.lienzo.bind("<Configure>", self._cambio_de_ancho)
        self.lienzo.bind("<Button-1>", self._pulsar)
        self.lienzo.bind("<Double-1>", self._doble)
        self.lienzo.bind("<MouseWheel>", self._rueda)
        self.lienzo.bind("<Return>", lambda e: self.al_abrir())
        for tecla in ("<Left>", "<Right>", "<Up>", "<Down>"):
            self.lienzo.bind(tecla, self._flecha)
        arbol.bind("<<TreeviewSelect>>", lambda e: self.marcar(), add="+")
        self.poner(inicial, avisar=False)

    @property
    def en_cuadricula(self):
        return self.actual in _MEDIDAS

    def poner(self, vista, avisar=True):
        if vista not in dict(VISTAS):
            return
        self.actual = vista
        if self.en_cuadricula:
            self.arbol.pack_forget()
            self.lienzo.pack(side="left", fill="both", expand=True)
            self.lienzo.config(yscrollcommand=self.barra.set)
            self.arbol.config(yscrollcommand="")
            self.barra.config(command=self.lienzo.yview)
            self.dibujar()
        else:
            self.lienzo.pack_forget()
            self.lienzo.config(yscrollcommand="")
            self.arbol.pack(side="left", fill="both", expand=True)
            self.arbol.config(yscrollcommand=self.barra.set, show="tree headings" if vista == "detalles" else "tree",
                              displaycolumns=("tam", "fecha") if vista == "detalles" else ())
            self.barra.config(command=self.arbol.yview)
            self.arbol.yview_moveto(0)
        if avisar and self.al_cambiar:
            self.al_cambiar(vista)

    def nueva_lista(self, iconos, nombres):
        """Tras rellenar la tabla: {iid: nombre de icono} y {iid: nombre a enseñar}."""
        self.iconos, self.nombres = iconos, nombres
        self.lienzo.yview_moveto(0)
        if self.en_cuadricula:
            self.dibujar()

    def dibujar(self):
        c = self.lienzo
        c.delete("all")
        c.config(bg=tema.C["campo"])
        self.celdas = {}
        an, al, ico = (tema.px(n) for n in _MEDIDAS[self.actual])
        ancho = max(c.winfo_width(), an)
        self.columnas = max(1, ancho // an)
        tam_icono = _MEDIDAS[self.actual][2]
        hijos = self.arbol.get_children()
        for i, iid in enumerate(hijos):
            fila, col = divmod(i, self.columnas)
            x, y = col * an, fila * al
            gris = "gris" in self.arbol.item(iid, "tags")
            color = tema.C["suave"] if gris else tema.C["texto"]
            marca = c.create_rectangle(x + 2, y + 2, x + an - 2, y + al - 2, outline="", fill="")
            nombre = self.iconos.get(iid, "archivo")
            c.create_image(x + an // 2, y + tema.px(6), anchor="n",
                           image=tema.icono(nombre, tam_icono, tema.C["suave"] if gris else tema.C["acento"]))
            c.create_text(x + an // 2, y + tema.px(10) + ico, anchor="n", width=an - tema.px(10), justify="center",
                          fill=color, font=("Segoe UI", 9 if self.actual == "grandes" else 8),
                          text=_recortar(self.nombres.get(iid, ""), 36 if self.actual == "grandes" else 24))
            self.celdas[iid] = (marca, col, fila)
        filas = (len(hijos) + self.columnas - 1) // self.columnas
        c.config(scrollregion=(0, 0, ancho, max(filas * al, c.winfo_height())))
        self.marcar()

    def marcar(self):
        if not self.en_cuadricula:
            return
        elegidos = set(self.arbol.selection())
        for iid, (marca, _c, _f) in self.celdas.items():
            si = iid in elegidos
            self.lienzo.itemconfig(marca, outline=tema.C["acento"] if si else "", width=2 if si else 1)

    def _en(self, evento):
        an, al, _ = (tema.px(n) for n in _MEDIDAS[self.actual])
        col = int(self.lienzo.canvasx(evento.x) // an)
        fila = int(self.lienzo.canvasy(evento.y) // al)
        hijos = self.arbol.get_children()
        i = fila * self.columnas + col
        return hijos[i] if 0 <= col < self.columnas and 0 <= i < len(hijos) else None

    def _elegir(self, iid):
        self.arbol.selection_set(iid)
        self.arbol.focus(iid)
        self.marcar()

    def _pulsar(self, evento):
        self.lienzo.focus_set()
        iid = self._en(evento)
        if iid:
            self._elegir(iid)
        else:
            self.arbol.selection_set(())
            self.marcar()

    def _doble(self, evento):
        iid = self._en(evento)
        if iid:
            self._elegir(iid)
            self.al_abrir()

    def _rueda(self, evento):
        if self.lienzo.yview() != (0.0, 1.0):
            self.lienzo.yview_scroll(-1 if evento.delta > 0 else 1, "units")

    def _flecha(self, evento):
        hijos = self.arbol.get_children()
        if not hijos:
            return "break"
        sel = self.arbol.selection()
        if not sel:
            self._elegir(hijos[0])
            return "break"
        paso = {"Left": -1, "Right": 1, "Up": -self.columnas, "Down": self.columnas}[evento.keysym]
        i = hijos.index(sel[0]) + paso
        if 0 <= i < len(hijos):
            self._elegir(hijos[i])
            _m, _c, fila = self.celdas[hijos[i]]
            al = tema.px(_MEDIDAS[self.actual][1])
            alto_total = float(self.lienzo.cget("scrollregion").split()[3])
            arriba, abajo = (v * alto_total for v in self.lienzo.yview())
            if fila * al < arriba:
                self.lienzo.yview_moveto(fila * al / alto_total)
            elif (fila + 1) * al > abajo:
                self.lienzo.yview_moveto(((fila + 1) * al - (abajo - arriba)) / alto_total)
        return "break"

    def _cambio_de_ancho(self, evento):
        if self.en_cuadricula and max(1, evento.width // tema.px(_MEDIDAS[self.actual][0])) != self.columnas:
            self.dibujar()


def _recortar(nombre, tope):
    """Acorta por el medio para que se vean el principio y la extensión."""
    if len(nombre) <= tope:
        return nombre
    mitad = (tope - 1) // 2
    return nombre[:tope - 1 - mitad] + "…" + nombre[-mitad:]


def menu_vista(padre, vistas):
    """Botón «Vista» con las cuatro opciones."""
    boton = ttk.Menubutton(padre, text="Vista")
    menu = tk.Menu(boton, tearoff=False)
    elegido = tk.StringVar(master=boton, value=vistas.actual)
    for clave, texto in VISTAS:
        menu.add_radiobutton(label=texto, value=clave, variable=elegido, command=lambda k=clave: vistas.poner(k))
    boton["menu"] = menu
    boton.elegido = elegido
    return boton
