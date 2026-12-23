"""
tema.py — Aspecto de la app.

Misma familia que la app del móvil (Material 3): su azul (#2A5F96), sus verdes y rojos de estado, tarjetas y botones
con las esquinas redondeadas, iconos de línea y letra Segoe UI. Claro u oscuro según Windows (o lo elegido en Ajustes).

Cómo está hecho (para poder tocarlo):
- Se parte del tema «clam» de Tk y se sustituyen botones, campos, tarjetas, barras y letreros por elementos de IMAGEN
  con esquinas redondeadas («9 trozos»: las esquinas no se estiran). Las imágenes se pintan aquí mismo, al arrancar,
  con los colores del tema y al tamaño de la escala de Windows: no hay archivos de imagen sueltos ni programas extra.
- Los iconos son máscaras (iconos_datos.py) que se tiñen del color que toque: icono(nombre, tamaño, color).
- TODO el fondo es de un solo color («fondo» = «tarjeta»); solo la franja entre tarjetas del inicio y de Ajustes
  lleva el color «pagina». Así no quedan parches de otro color detrás de los textos.
- Las medidas se escriben «a 100 %» y se pasan por px(): con la escala de Windows al 125/150/175 % crecen solas.
"""
import base64
import math
import os
import struct
import tkinter as tk
import weakref
import zlib
from tkinter import ttk

CLARO = {
    "pagina": "#eef1f8", "fondo": "#ffffff", "tarjeta": "#ffffff", "borde": "#d5dbe6", "texto": "#191c20",
    "suave": "#565d6b", "acento": "#2a5f96", "acento_hover": "#224f7e", "acento_pulsado": "#1b4068",
    "acento_texto": "#ffffff", "acento_suave": "#dbe8fb", "acento_suave_hover": "#c8dcf8", "sobre_suave": "#0f2f52",
    "bien": "#1b6d33", "bien_fondo": "#dff3e2", "mal": "#ad1f1a", "mal_fondo": "#fde4e1",
    "aviso": "#7a5200", "aviso_fondo": "#fff0cf", "campo": "#ffffff", "sel": "#cfe0f7", "registro": "#f4f6fa",
    "neutro": "#ffffff", "neutro_hover": "#eef3fb", "neutro_pulsado": "#dfe8f6", "apagado": "#f1f3f7",
    "apagado_texto": "#9aa1ad", "pulgar": "#c3cad6", "pulgar_hover": "#9aa3b2",
}
OSCURO = {
    "pagina": "#111418", "fondo": "#1d2024", "tarjeta": "#1d2024", "borde": "#3a3f48", "texto": "#e3e5ea",
    "suave": "#a9b0bc", "acento": "#9ecaff", "acento_hover": "#b6d6ff", "acento_pulsado": "#cfe4ff",
    "acento_texto": "#003258", "acento_suave": "#1f3d5e", "acento_suave_hover": "#294c73", "sobre_suave": "#d6e6ff",
    "bien": "#8bd89c", "bien_fondo": "#18381f", "mal": "#ffb4ab", "mal_fondo": "#4a1c18",
    "aviso": "#ffcf70", "aviso_fondo": "#3d3013", "campo": "#262a31", "sel": "#2f4a6b", "registro": "#16181c",
    "neutro": "#262a31", "neutro_hover": "#2f343d", "neutro_pulsado": "#394050", "apagado": "#22252a",
    "apagado_texto": "#6f7682", "pulgar": "#4a505b", "pulgar_hover": "#69707d",
}

C = dict(CLARO)  # paleta activa (se rellena en aplicar)
F = 1.0          # escala de Windows con la que se pintó el tema (1.0 = 100 %)
LETRA = "Segoe UI"
_IMAGENES = []   # las imágenes de Tk se pierden si nadie las guarda
_ICONOS = {}     # caché de iconos teñidos
_CON_ICONO = weakref.WeakSet()  # botones y etiquetas con icono (para volver a teñirlos al cambiar de tema)
_N = [0]
_RAIZ = [None]


def px(n):
    """Medida «a 100 %» → píxeles con la escala de Windows actual."""
    return int(round(n * F))


def windows_oscuro():
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


# ---------------- dibujar imágenes sin programas extra (PNG hecho a mano) ----------------
def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mezcla(a, b, t):
    a, b = _hex(a), _hex(b)
    return "#%02x%02x%02x" % tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def _png(ancho, alto, rgba):
    """PNG de 8 bits con transparencia a partir de los bytes RGBA."""
    def trozo(tipo, datos):
        c = struct.pack(">I", len(datos)) + tipo + datos
        return c + struct.pack(">I", zlib.crc32(tipo + datos) & 0xFFFFFFFF)
    paso = ancho * 4
    crudo = b"".join(b"\x00" + rgba[f * paso:(f + 1) * paso] for f in range(alto))
    return (b"\x89PNG\r\n\x1a\n" + trozo(b"IHDR", struct.pack(">IIBBBBB", ancho, alto, 8, 6, 0, 0, 0)) +
            trozo(b"IDAT", zlib.compress(crudo, 6)) + trozo(b"IEND", b""))


def _foto(ancho, alto, rgba):
    img = tk.PhotoImage(master=_RAIZ[0], data=base64.b64encode(_png(ancho, alto, rgba)))
    _IMAGENES.append(img)
    return img


def _redondo(ancho, alto, radio, relleno=None, borde=None, grosor=1.0, fuera=None):
    """Bytes RGBA de un rectángulo de esquinas redondeadas (bordes suavizados). relleno/borde: '#rrggbb' o None.
    fuera: color de lo que hay detrás. Si se da, la imagen sale OPACA (ya mezclada con ese color): Tk pinta las
    imágenes opacas muchísimo más deprisa que las que llevan transparencia, y aquí el fondo siempre se conoce."""
    cf = _hex(fuera) if fuera else None
    cr = _hex(relleno) if relleno else (cf or (0, 0, 0))
    cb = _hex(borde) if borde else cr
    radio = min(radio, ancho / 2.0, alto / 2.0)
    hx, hy = ancho / 2.0, alto / 2.0
    hay_relleno = bool(relleno) or cf is not None
    # una fila «del medio» (sin esquinas) es igual para todas: se calcula una vez
    out = bytearray(ancho * alto * 4)
    fila_media = None
    for y in range(alto):
        qy = abs(y + 0.5 - hy) - (hy - radio)
        if qy < -grosor - 1.0 and fila_media is not None:
            out[y * ancho * 4:(y + 1) * ancho * 4] = fila_media
            continue
        for x in range(ancho):
            qx = abs(x + 0.5 - hx) - (hx - radio)
            d = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - radio
            dentro_forma = min(1.0, max(0.0, 0.5 - d))        # cuánto del punto cae dentro de la forma
            i = (y * ancho + x) * 4
            if dentro_forma <= 0.0:
                if cf:
                    out[i], out[i + 1], out[i + 2], out[i + 3] = cf[0], cf[1], cf[2], 255
                continue
            dentro_borde = min(1.0, max(0.0, 0.5 - (d + grosor))) if borde else dentro_forma
            if hay_relleno:
                t_ = dentro_borde / dentro_forma
                col = [cb[k] + (cr[k] - cb[k]) * t_ for k in range(3)]
                a = dentro_forma
            else:
                col = list(cb)
                a = dentro_forma - dentro_borde
            if cf:
                col = [cf[k] + (col[k] - cf[k]) * a for k in range(3)]
                a = 1.0
            out[i], out[i + 1], out[i + 2], out[i + 3] = int(col[0] + 0.5), int(col[1] + 0.5), int(col[2] + 0.5), int(a * 255 + 0.5)
        if qy < -grosor - 1.0:
            fila_media = bytes(out[y * ancho * 4:(y + 1) * ancho * 4])
    return bytes(out)


def _parche(radio, relleno=None, borde=None, grosor=1.0, margen=None, fuera=None, centro=None, alto=None):
    """Imagen para estirar en «9 trozos» (las esquinas no se estiran; el centro se repite). Devuelve
    (imagen, borde_que_no_se_estira).
    margen: grosor máximo de borde de la FAMILIA (todas las imágenes de un mismo elemento deben medir igual).
    centro: lado del trozo central.
    alto: imagen de ese alto exacto que solo se estira a lo ancho (barras)."""
    r = max(1, int(round(radio)))
    g = int(math.ceil(grosor if margen is None else margen)) if (borde or margen) else 0
    lado = 2 * (r + g + 1) + (centro or px(24))
    if alto:
        return _foto(lado, alto, _redondo(lado, alto, r, relleno, borde, grosor if borde else 0, fuera)), (r + g + 1, 0)
    return _foto(lado, lado, _redondo(lado, lado, r, relleno, borde, grosor if borde else 0, fuera)), r + g + 1


# ---------------- iconos y logo ----------------
def icono(nombre, tam=18, color=None):
    """Icono teñido del color pedido (por defecto, el del texto). tam = tamaño «a 100 %»."""
    import iconos_datos
    color = color or C["texto"]
    quiero = px(tam)
    real = min(iconos_datos.TAMANOS, key=lambda t: (abs(t - quiero), t))
    clave = (nombre, real, color)
    img = _ICONOS.get(clave)
    if img is None:
        alfa = zlib.decompress(base64.b64decode(iconos_datos.MASCARAS[nombre][real]))
        r, g, b = _hex(color)
        rgba = bytearray(real * real * 4)
        rgba[0::4] = bytes([r]) * (real * real)
        rgba[1::4] = bytes([g]) * (real * real)
        rgba[2::4] = bytes([b]) * (real * real)
        rgba[3::4] = alfa
        img = _foto(real, real, bytes(rgba))
        _ICONOS[clave] = img
    return img


def logo(tam=32):
    """El logo de la app (el del móvil) como imagen de Tk, al tamaño «a 100 %» pedido."""
    import logo_datos
    quiero = px(tam)
    real = min(logo_datos.PNG, key=lambda t: (abs(t - quiero), t))
    clave = ("__logo__", real, "")
    if clave not in _ICONOS:
        _ICONOS[clave] = tk.PhotoImage(master=_RAIZ[0], data=logo_datos.PNG[real])
    return _ICONOS[clave]


def poner_icono_ventana(raiz):
    """Logo propio en la barra de título y la barra de tareas de TODAS las ventanas (fuera la pluma de Tk)."""
    try:
        import logo_datos
        fotos = [tk.PhotoImage(master=raiz, data=logo_datos.PNG[t]) for t in (256, 64, 48, 32, 24, 16)]
        _IMAGENES.extend(fotos)
        raiz.iconphoto(True, *fotos)
    except Exception:
        pass


def _color_de_papel(papel, apagado=False):
    if apagado:
        return C["apagado_texto"]
    return {"acento": C["acento_texto"], "suave": C["sobre_suave"], "enlace": C["acento"], "peligro": C["mal"],
            "bien": C["bien"], "aviso": C["aviso"], "mal": C["mal"], "gris": C["suave"]}.get(papel, C["texto"])


def _papel_de_estilo(estilo):
    e = estilo or ""
    if "Acento" in e:
        return "acento"
    if "Suave" in e:
        return "suave"
    if "Enlace" in e:
        return "enlace"
    if "Peligro" in e:
        return "peligro"
    return "texto"


def poner_icono(widget, nombre, tam=18, papel=None):
    """Pone (o cambia) el icono de un botón o etiqueta, a la izquierda del texto, del color que le toca a su estilo."""
    if papel is None:
        papel = _papel_de_estilo(str(widget.cget("style")))
    widget._icono = (nombre, tam, papel)
    normal = icono(nombre, tam, _color_de_papel(papel))
    try:
        if isinstance(widget, ttk.Button):
            widget.configure(image=[normal, "disabled", icono(nombre, tam, _color_de_papel(papel, True))])
        else:
            widget.configure(image=normal)
        if not str(widget.cget("compound")) or str(widget.cget("compound")) == "none":
            widget.configure(compound="left" if str(widget.cget("text")) else "image")
    except tk.TclError:
        return
    _CON_ICONO.add(widget)


def boton(padre, texto="", icono=None, estilo="TButton", tam=None, **kw):
    """ttk.Button con icono a la izquierda (opcional). estilo: TButton, Acento.TButton, Suave.TButton, Enlace.TButton…"""
    b = ttk.Button(padre, text=("  " + texto) if (icono and texto) else texto, style=estilo, **kw)
    if icono:
        grande = "Enorme" in estilo
        poner_icono(b, icono, tam or (26 if grande else 20 if "Grande" in estilo else 17))
    return b


def etiqueta_icono(padre, texto, nombre, papel="texto", estilo="TLabel", tam=17, **kw):
    """ttk.Label con un icono delante."""
    e = ttk.Label(padre, text="  " + texto if texto else "", style=estilo, compound="left", **kw)
    poner_icono(e, nombre, tam, papel)
    return e


def retintar():
    """Tras cambiar de tema: vuelve a teñir los iconos de lo que ya está en pantalla."""
    for w in list(_CON_ICONO):
        try:
            if w.winfo_exists():
                poner_icono(w, *w._icono)
        except Exception:
            pass


# ---------------- el tema ----------------
FALLO = None     # si el aspecto nuevo no se pudo pintar en este equipo: el motivo (la app sigue con el sencillo)


def aplicar(raiz, oscuro=None):
    """Aplica el tema a toda la aplicación. oscuro=None -> lo que diga Windows.
    Red de seguridad: si el aspecto nuevo (esquinas redondeadas hechas con imágenes) fallara en algún equipo, la app NO
    se queda sin abrir: se pinta con un aspecto sencillo, con los mismos colores, y el motivo queda apuntado."""
    global FALLO
    try:
        estilo = _aplicar(raiz, oscuro)
        FALLO = None
        return estilo
    except Exception as e:
        import traceback
        FALLO = f"{type(e).__name__}: {e}"
        try:
            carpeta = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "CopiasSeguridad")
            os.makedirs(carpeta, exist_ok=True)
            with open(os.path.join(carpeta, "error_aspecto.txt"), "a", encoding="utf-8") as fh:
                fh.write(traceback.format_exc() + "\n")
        except Exception:
            pass
        return _aplicar_basico(raiz, oscuro)


def _aplicar_basico(raiz, oscuro=None):
    """Aspecto sencillo de reserva: mismos colores y letras, sin imágenes (botones y cajas rectos)."""
    global F
    if oscuro is None:
        oscuro = windows_oscuro()
    C.clear()
    C.update(OSCURO if oscuro else CLARO)
    C["es_oscuro"] = oscuro
    _RAIZ[0] = raiz
    F = factor(raiz)
    _ICONOS.clear()
    s = ttk.Style(raiz)
    try:
        s.theme_use("alt")   # un tema limpio: sin los elementos con imágenes que hayan podido quedar a medias en «clam»
    except tk.TclError:
        pass
    f = LETRA
    semi = f + " Semibold"
    try:
        raiz.configure(background=C["fondo"])
    except tk.TclError:
        pass
    s.configure(".", background=C["fondo"], foreground=C["texto"], font=(f, 10), bordercolor=C["borde"],
                troughcolor=C["borde"], focuscolor=C["acento"], selectbackground=C["sel"], selectforeground=C["texto"],
                fieldbackground=C["campo"], insertcolor=C["texto"])
    for nombre, fondo in (("TFrame", "fondo"), ("Pagina.TFrame", "pagina"), ("Linea.TFrame", "borde"),
                          ("Tarjeta.TFrame", "tarjeta"), ("Barra.TFrame", "fondo")):
        s.configure(nombre, background=C[fondo])
    s.configure("TLabel", background=C["fondo"], foreground=C["texto"])
    s.configure("Pagina.TLabel", background=C["pagina"])
    s.configure("Tarjeta.TLabel", background=C["tarjeta"])
    for nombre, fuente, color in (("Titulo", (semi, 17), "texto"), ("Seccion", (semi, 12), "texto"),
                                  ("Sub", (f, 10), "suave"), ("Aviso", (f, 10), "mal"), ("Bien", (f, 10), "bien"),
                                  ("Grande", (semi, 14), "texto"), ("Negrita", (semi, 10), "texto"),
                                  ("Pequena", (f, 9), "suave")):
        s.configure(f"{nombre}.TLabel", font=fuente, foreground=C[color], background=C["fondo"])
        s.configure(f"{nombre}.Tarjeta.TLabel", font=fuente, foreground=C[color], background=C["tarjeta"])
        s.configure(f"{nombre}.Pagina.TLabel", font=fuente, foreground=C[color], background=C["pagina"])
    s.configure("TButton", padding=(px(14), px(7)), background=C["neutro"], foreground=C["texto"], width=-8)
    s.map("TButton", background=[("disabled", C["apagado"]), ("pressed", C["neutro_pulsado"]), ("active", C["neutro_hover"])],
          foreground=[("disabled", C["apagado_texto"])])
    for nombre, fondo, encima, texto in (("Acento", "acento", "acento_hover", "acento_texto"),
                                         ("Suave", "acento_suave", "acento_suave_hover", "sobre_suave"),
                                         ("Enlace", "fondo", "acento_suave", "acento"), ("Peligro", "neutro", "mal_fondo", "mal")):
        for pre, relleno, letra in (("", (px(14), px(7)), (semi, 10)), ("Grande", (px(18), px(13)), (semi, 11)),
                                    ("Enorme", (px(20), px(18)), (semi, 14)), ("Mini", (px(10), px(4)), (f, 9))):
            if pre and nombre in ("Enlace", "Peligro"):
                continue
            estilo = f"{pre}{nombre}.TButton" if pre else f"{nombre}.TButton"
            s.configure(estilo, padding=relleno, font=letra, background=C[fondo], foreground=C[texto])
            s.map(estilo, background=[("disabled", C["apagado"]), ("active", C[encima])],
                  foreground=[("disabled", C["apagado_texto"])])
    s.configure("Grande.TButton", padding=(px(18), px(13)), font=(semi, 11))
    s.configure("Enorme.TButton", padding=(px(20), px(18)), font=(semi, 14))
    s.configure("Mini.TButton", padding=(px(10), px(4)), font=(f, 9), width=-5)
    s.configure("TEntry", fieldbackground=C["campo"], foreground=C["texto"], padding=(px(6), px(4)))
    s.configure("TCombobox", fieldbackground=C["campo"], foreground=C["texto"], padding=(px(6), px(4)))
    s.map("TCombobox", fieldbackground=[("readonly", C["campo"])], foreground=[("readonly", C["texto"])])
    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=C["fondo"], foreground=C["texto"])
        s.map(w, background=[("active", C["fondo"])])
        s.configure("Tarjeta." + w, background=C["tarjeta"])
    s.configure("Treeview", background=C["campo"], fieldbackground=C["campo"], foreground=C["texto"], rowheight=px(28))
    s.map("Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["texto"])])
    s.configure("Treeview.Heading", background=C["registro"], foreground=C["suave"], font=(semi, 9))
    s.configure("Horizontal.TProgressbar", background=C["acento"], troughcolor=C["borde"])
    for tipo, color in (("Bien", "bien"), ("Aviso", "aviso"), ("Mal", "mal")):
        for fam, letra in (("Estado", (semi, 11)), ("Letrero", (semi, 10)), ("Renglon", (f, 10))):
            s.configure(f"{fam}.{tipo}.TLabel", background=C[color + "_fondo"] if not (fam == "Renglon" and tipo == "Bien")
                        else C["fondo"], foreground=C[color] if not (fam == "Renglon" and tipo == "Bien") else C["texto"],
                        font=letra, padding=(px(12), px(6)))
    s.configure("Letrero.Gris.TLabel", background=C["registro"], foreground=C["suave"], padding=(px(12), px(7)))
    s.configure("Renglon.Gris.TLabel", background=C["fondo"], foreground=C["suave"], padding=(px(12), px(5)))
    s.configure("Elegido.TLabel", background=C["acento_suave"], foreground=C["sobre_suave"], font=(semi, 10),
                padding=(px(12), px(7)))
    return s


def _aplicar(raiz, oscuro=None):
    """El aspecto de la v2.9 (ver la cabecera del módulo)."""
    global F
    if oscuro is None:
        oscuro = windows_oscuro()
    C.clear()
    C.update(OSCURO if oscuro else CLARO)
    C["es_oscuro"] = oscuro
    _RAIZ[0] = raiz
    F = factor(raiz)
    _ICONOS.clear()
    _N[0] += 1
    n = _N[0]
    s = ttk.Style(raiz)
    s.theme_use("clam")
    f, ft = LETRA, (LETRA, 10)
    semi = f + " Semibold"
    # Ojo: NO usar option_add("*Font"): pisa la letra de los estilos ttk (títulos pequeños en la v2.1).
    # Se cambian las letras con nombre de Tk, que son las que usan por defecto todos los controles.
    from tkinter import font as tkfont
    for nombre in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
        try:
            tkfont.nametofont(nombre, root=raiz).configure(family=f, size=10)
        except (tk.TclError, TypeError):
            try:
                tkfont.nametofont(nombre).configure(family=f, size=10)
            except tk.TclError:
                pass
    raiz.option_add("*TCombobox*Listbox.background", C["campo"])
    raiz.option_add("*TCombobox*Listbox.foreground", C["texto"])
    raiz.option_add("*TCombobox*Listbox.selectBackground", C["sel"])
    raiz.option_add("*TCombobox*Listbox.selectForeground", C["texto"])
    raiz.option_add("*TCombobox*Listbox.borderWidth", 0)
    try:
        raiz.configure(background=C["fondo"])
    except tk.TclError:
        pass
    s.configure(".", background=C["fondo"], foreground=C["texto"], font=ft, bordercolor=C["borde"],
                lightcolor=C["fondo"], darkcolor=C["fondo"], troughcolor=C["borde"], focuscolor=C["acento"],
                selectbackground=C["sel"], selectforeground=C["texto"], fieldbackground=C["campo"],
                insertcolor=C["texto"])
    s.configure("TFrame", background=C["fondo"])
    s.configure("Pagina.TFrame", background=C["pagina"])
    s.configure("Linea.TFrame", background=C["borde"])
    s.configure("TLabel", background=C["fondo"], foreground=C["texto"])
    s.configure("Tarjeta.TLabel", background=C["tarjeta"])
    for nombre, fuente, color in (("Titulo", (semi, 17), "texto"), ("Seccion", (semi, 12), "texto"),
                                  ("Sub", (f, 10), "suave"), ("Aviso", (f, 10), "mal"), ("Bien", (f, 10), "bien"),
                                  ("Grande", (semi, 14), "texto"), ("Negrita", (semi, 10), "texto"),
                                  ("Pequena", (f, 9), "suave")):
        s.configure(f"{nombre}.TLabel", font=fuente, foreground=C[color], background=C["fondo"])
        s.configure(f"{nombre}.Tarjeta.TLabel", font=fuente, foreground=C[color], background=C["tarjeta"])
        s.configure(f"{nombre}.Pagina.TLabel", font=fuente, foreground=C[color], background=C["pagina"])
    s.configure("Pagina.TLabel", background=C["pagina"])

    # --- tarjeta: caja redondeada con borde fino (va sobre el color «pagina») ---
    img, b = _parche(px(12), C["tarjeta"], C["borde"], max(1.0, F * 0.9), fuera=C["pagina"], centro=px(96))
    s.element_create(f"T{n}.tarjeta", "image", img, border=b, sticky="nsew", width=2 * b, height=2 * b, padding=0)
    s.layout("Tarjeta.TFrame", [(f"T{n}.tarjeta", {"sticky": "nswe"})])
    s.configure("Tarjeta.TFrame", background=C["pagina"])
    # franja de arriba y de abajo del inicio (mismo color que las tarjetas, sin borde)
    s.configure("Barra.TFrame", background=C["fondo"])

    # --- botones ---
    r_boton = px(8)

    fino, gordo = max(1.0, F * 0.9), max(2.0, F * 1.6)
    mg = int(math.ceil(gordo))

    def familia(nombre, normal, encima, pulsado, apagado, foco_borde):
        """Crea el elemento de fondo de una familia de botones. Cada estado: (relleno, borde)."""
        img = {}
        for clave, (rel, bor) in (("n", normal), ("e", encima), ("p", pulsado), ("a", apagado)):
            img[clave], b_fijo = _parche(r_boton, rel, bor, fino, mg, C["fondo"])
        foco, b_fijo = _parche(r_boton, normal[0], foco_borde, gordo, mg, C["fondo"])
        elem = f"B{n}.{nombre}"
        s.element_create(elem, "image", img["n"], ("disabled", img["a"]), ("pressed", img["p"]),
                         ("active", img["e"]), ("focus", foco), border=b_fijo, sticky="nsew",
                         width=2 * b_fijo, height=2 * b_fijo, padding=0)
        return [(elem, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})]

    capa_neutro = familia("neutro", (C["neutro"], C["borde"]), (C["neutro_hover"], C["pulgar"]),
                          (C["neutro_pulsado"], C["pulgar"]), (C["apagado"], C["apagado"]), C["acento"])
    capa_acento = familia("acento", (C["acento"], None), (C["acento_hover"], None), (C["acento_pulsado"], None),
                          (C["apagado"], C["apagado"]), C["texto"])
    capa_suave = familia("suave", (C["acento_suave"], None), (C["acento_suave_hover"], None), (C["sel"], None),
                         (C["apagado"], C["apagado"]), C["acento"])
    capa_enlace = familia("enlace", (None, None), (C["acento_suave"], None), (C["sel"], None), (None, None), C["acento"])
    capa_peligro = familia("peligro", (C["neutro"], C["borde"]), (C["mal_fondo"], C["mal"]), (C["mal_fondo"], C["mal"]),
                           (C["apagado"], C["apagado"]), C["mal"])
    relleno = (px(14), px(7))
    s.layout("TButton", capa_neutro)
    s.configure("TButton", padding=relleno, background=C["fondo"], foreground=C["texto"], anchor="center",
                font=(f, 10), relief="flat", borderwidth=0, focusthickness=0, width=-8)
    s.map("TButton", foreground=[("disabled", C["apagado_texto"])], background=[])
    for nombre, capa, color in (("Acento", capa_acento, C["acento_texto"]), ("Suave", capa_suave, C["sobre_suave"]),
                                ("Enlace", capa_enlace, C["acento"]), ("Peligro", capa_peligro, C["mal"])):
        s.layout(f"{nombre}.TButton", capa)
        s.configure(f"{nombre}.TButton", foreground=color, font=(semi, 10) if nombre != "Peligro" else (f, 10),
                    padding=relleno if nombre != "Enlace" else (px(8), px(4)))
        s.map(f"{nombre}.TButton", foreground=[("disabled", C["apagado_texto"])], background=[])
    grande, enorme = (px(18), px(13)), (px(20), px(18))
    s.configure("Grande.TButton", padding=grande, font=(semi, 11))
    s.layout("GrandeAcento.TButton", capa_acento)
    s.configure("GrandeAcento.TButton", padding=grande, font=(semi, 11), foreground=C["acento_texto"])
    s.layout("GrandeSuave.TButton", capa_suave)
    s.configure("GrandeSuave.TButton", padding=grande, font=(semi, 11), foreground=C["sobre_suave"])
    s.configure("Enorme.TButton", padding=enorme, font=(semi, 14))
    s.layout("EnormeAcento.TButton", capa_acento)
    s.configure("EnormeAcento.TButton", padding=enorme, font=(semi, 14), foreground=C["acento_texto"])
    s.layout("EnormeSuave.TButton", capa_suave)
    s.configure("EnormeSuave.TButton", padding=enorme, font=(semi, 14), foreground=C["sobre_suave"])
    for e in ("GrandeAcento", "GrandeSuave", "EnormeAcento", "EnormeSuave"):
        s.map(f"{e}.TButton", foreground=[("disabled", C["apagado_texto"])], background=[])
    s.configure("Mini.TButton", padding=(px(10), px(4)), font=(f, 9), width=-5)
    s.layout("MiniSuave.TButton", capa_suave)
    s.configure("MiniSuave.TButton", padding=(px(10), px(4)), font=(f, 9), foreground=C["sobre_suave"], width=-5)
    s.map("MiniSuave.TButton", foreground=[("disabled", C["apagado_texto"])], background=[])

    # --- campos de texto y desplegables ---
    c_n, b_c = _parche(r_boton, C["campo"], C["borde"], fino, mg, C["fondo"])
    c_f, b_c = _parche(r_boton, C["campo"], C["acento"], gordo, mg, C["fondo"])
    c_a, b_c = _parche(r_boton, C["apagado"], C["borde"], fino, mg, C["fondo"])
    s.element_create(f"K{n}.campo", "image", c_n, ("disabled", c_a), ("focus", c_f), border=b_c, sticky="nsew",
                     width=2 * b_c, height=2 * b_c, padding=0)
    s.layout("TEntry", [(f"K{n}.campo", {"sticky": "nswe", "children": [
        ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])
    s.configure("TEntry", foreground=C["texto"], padding=(px(9), px(6)), background=C["fondo"],
                fieldbackground=C["campo"], insertcolor=C["texto"], borderwidth=0)
    s.map("TEntry", foreground=[("disabled", C["apagado_texto"])])
    lado_f = px(16)
    s.element_create(f"K{n}.Combobox.downarrow", "image", icono("abajo", 16, C["suave"]),
                     ("disabled", icono("abajo", 16, C["apagado_texto"])), sticky="", width=lado_f + px(10))
    s.layout("TCombobox", [(f"K{n}.campo", {"sticky": "nswe", "children": [
        (f"K{n}.Combobox.downarrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])
    s.configure("TCombobox", foreground=C["texto"], padding=(px(9), px(5)), background=C["fondo"],
                fieldbackground=C["campo"], selectbackground=C["campo"], selectforeground=C["texto"], borderwidth=0)
    s.map("TCombobox", fieldbackground=[("readonly", C["campo"])], foreground=[("disabled", C["apagado_texto"]),
                                                                              ("readonly", C["texto"])],
          selectbackground=[("readonly", C["campo"])], selectforeground=[("readonly", C["texto"])])
    s.configure("TSpinbox", fieldbackground=C["campo"], foreground=C["texto"], arrowcolor=C["texto"],
                background=C["neutro"], bordercolor=C["borde"], padding=(px(6), px(4)))
    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=C["fondo"], foreground=C["texto"], indicatorcolor=C["campo"],
                    indicatorbackground=C["campo"])
        s.map(w, indicatorcolor=[("selected", C["acento"])], background=[("active", C["fondo"])])
        s.configure("Tarjeta." + w, background=C["tarjeta"])
        s.map("Tarjeta." + w, background=[("active", C["tarjeta"])])

    # --- listas ---
    s.configure("Treeview", background=C["campo"], fieldbackground=C["campo"], foreground=C["texto"],
                rowheight=px(28), bordercolor=C["borde"], lightcolor=C["borde"], darkcolor=C["borde"], borderwidth=1)
    s.map("Treeview", background=[("selected", C["sel"])], foreground=[("selected", C["texto"])])
    s.configure("Treeview.Heading", background=C["registro"], foreground=C["suave"], relief="flat",
                font=(semi, 9), padding=(px(6), px(5)), bordercolor=C["borde"], lightcolor=C["registro"],
                darkcolor=C["registro"])
    s.map("Treeview.Heading", background=[("active", C["acento_suave"])])
    s.configure("TSeparator", background=C["borde"])

    # --- barra de desplazamiento fina y barra de progreso redondeadas ---
    ancho_b, r_b = px(8), px(4)
    lado = 2 * r_b + 3
    hueco = px(3)

    def pulgar(color, vertical, detras):
        largo = lado + px(20)
        w, h = (ancho_b + 2 * hueco, largo) if vertical else (largo, ancho_b + 2 * hueco)
        cd = _hex(detras)
        datos = bytearray(bytes([cd[0], cd[1], cd[2], 255]) * (w * h))
        fw, fh = (ancho_b, largo) if vertical else (largo, ancho_b)
        forma = _redondo(fw, fh, r_b, color, fuera=detras)
        ox, oy = (hueco, 0) if vertical else (0, hueco)
        for y in range(fh):
            i = ((y + oy) * w + ox) * 4
            datos[i:i + fw * 4] = forma[y * fw * 4:(y + 1) * fw * 4]
        return _foto(w, h, bytes(datos))
    for ori, vertical in (("Vertical", True), ("Horizontal", False)):
        for prefijo, detras in (("", C["fondo"]), ("Pagina.", C["pagina"])):
            elem = f"S{n}{'p' if prefijo else ''}.{ori}.Scrollbar.thumb"
            s.element_create(elem, "image", pulgar(C["pulgar"], vertical, detras),
                             ("pressed", pulgar(C["pulgar_hover"], vertical, detras)),
                             ("active", pulgar(C["pulgar_hover"], vertical, detras)),
                             border=((0, r_b + 1) if vertical else (r_b + 1, 0)), sticky="nswe")
            s.layout(f"{prefijo}{ori}.TScrollbar", [(f"{ori}.Scrollbar.trough", {"sticky": "ns" if vertical else "we",
                                                    "children": [(elem, {"expand": "1", "sticky": "nswe"})]})])
            s.configure(f"{prefijo}{ori}.TScrollbar", background=detras, troughcolor=detras, bordercolor=detras,
                        lightcolor=detras, darkcolor=detras, borderwidth=0, relief="flat", arrowsize=0)
    alto_p = px(8)
    canal, bc = _parche(alto_p / 2.0, C["borde"], fuera=C["fondo"], centro=px(40), alto=alto_p)
    relleno_p, bp = _parche(alto_p / 2.0, C["acento"], fuera=C["borde"], centro=px(40), alto=alto_p)
    s.element_create(f"P{n}.Horizontal.Progressbar.trough", "image", canal, border=bc, sticky="we", width=px(24))
    s.element_create(f"P{n}.Horizontal.Progressbar.pbar", "image", relleno_p, border=bp, sticky="we", width=alto_p)
    s.layout("Horizontal.TProgressbar", [(f"P{n}.Horizontal.Progressbar.trough", {"sticky": "we", "children": [
        (f"P{n}.Horizontal.Progressbar.pbar", {"sticky": "nswe"})]})])
    s.configure("Horizontal.TProgressbar", background=C["fondo"], borderwidth=0)

    # --- indicadores de opción y casilla ---
    try:
        _indicadores(raiz, s)
    except tk.TclError:
        pass

    # --- letreros (pastillas de color con las esquinas redondeadas) ---
    def pastilla(nombre, relleno_c):
        img_p, b_p = _parche(px(8), relleno_c, fuera=C["fondo"], centro=px(64))
        s.element_create(f"L{n}.{nombre}", "image", img_p, border=b_p, sticky="nsew", width=2 * b_p, height=2 * b_p, padding=0)
        return [(f"L{n}.{nombre}", {"sticky": "nswe", "children": [
            ("Label.padding", {"sticky": "nswe", "children": [("Label.label", {"sticky": "nswe"})]})]})]
    capas = {"Bien": pastilla("bien", C["bien_fondo"]), "Aviso": pastilla("aviso", C["aviso_fondo"]),
             "Mal": pastilla("mal", C["mal_fondo"]), "Elegido": pastilla("elegido", C["acento_suave"]),
             "Gris": pastilla("gris", C["registro"])}
    for tipo, color in (("Bien", "bien"), ("Aviso", "aviso"), ("Mal", "mal")):
        for fam, letra in (("Estado", (semi, 11)), ("Letrero", (semi, 10))):
            s.layout(f"{fam}.{tipo}.TLabel", capas[tipo])
            s.configure(f"{fam}.{tipo}.TLabel", background=C["fondo"], foreground=C[color], font=letra,
                        padding=(px(12), px(7)))
    s.layout("Letrero.Gris.TLabel", capas["Gris"])
    s.configure("Letrero.Gris.TLabel", background=C["fondo"], foreground=C["suave"], font=(f, 10), padding=(px(12), px(7)))
    s.layout("Elegido.TLabel", capas["Elegido"])
    s.configure("Elegido.TLabel", background=C["fondo"], foreground=C["sobre_suave"], font=(semi, 10),
                padding=(px(12), px(7)))
    # renglones de estado del inicio: sin fondo los que van bien, pastilla los que piden atención
    s.configure("Renglon.Bien.TLabel", background=C["fondo"], foreground=C["texto"], font=(f, 10), padding=(px(12), px(5)))
    s.configure("Renglon.Gris.TLabel", background=C["fondo"], foreground=C["suave"], font=(f, 10), padding=(px(12), px(5)))
    for tipo, color in (("Aviso", "aviso"), ("Mal", "mal")):
        s.layout(f"Renglon.{tipo}.TLabel", capas[tipo])
        s.configure(f"Renglon.{tipo}.TLabel", background=C["fondo"], foreground=C[color], font=(semi, 10),
                    padding=(px(12), px(6)))
    return s


# ---------------- tamaño según pantalla y escala de Windows ----------------
PANTALLA_PRUEBA = None  # las pruebas ponen (x, y, ancho, alto) en píxeles para simular otra pantalla


def factor(w):
    """Escala de Windows (1.0 = 100 %, 1.5 = 150 %...). El programa es «DPI aware»: Tk ya agranda las letras,
    pero los tamaños de ventana en píxeles hay que agrandarlos aquí."""
    try:
        return max(1.0, float(w.winfo_fpixels("1i")) / 96.0)
    except Exception:
        return 1.0


def area_util(w):
    """(x, y, ancho, alto) de la pantalla sin la barra de tareas."""
    if PANTALLA_PRUEBA:
        return tuple(PANTALLA_PRUEBA)
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
    return 0, 0, w.winfo_screenwidth(), w.winfo_screenheight()


def ajustar_ventana(v, ancho, alto, min_ancho=None, min_alto=None):
    """Pone la ventana a ancho x alto (medidas «a 100 %»), agrandada según la escala y SIEMPRE dentro de la
    pantalla (deja sitio a la barra de título). Devuelve (ancho, alto) en píxeles."""
    f = factor(v)
    x0, y0, aw, ah = area_util(v)
    tit = int(40 * f)
    W = min(int(ancho * f), aw - 16)
    H = min(int(alto * f), ah - tit - 8)
    mw = min(int((min_ancho or ancho * 0.8) * f), W)
    mh = min(int((min_alto or alto * 0.7) * f), H)
    v.minsize(max(200, mw), max(200, mh))
    v.maxsize(aw, ah - tit)
    x = x0 + max(0, (aw - W) // 2)
    y = y0 + max(0, (ah - H - tit) // 2)
    v.geometry(f"{W}x{H}+{x}+{y}")
    v._tam_pedido = (ancho, alto, min_ancho, min_alto)
    return W, H


def tope_minimo(v, min_ancho, min_alto):
    """minsize «a 100 %» que nunca pasa de la pantalla (antes había minsize fijos en píxeles que, con la escala
    alta en una pantalla pequeña, podían dejar la ventana más grande que la pantalla)."""
    f = factor(v)
    _x, _y, aw, ah = area_util(v)
    v.minsize(max(200, min(int(min_ancho * f), aw - 16)), max(200, min(int(min_alto * f), ah - int(40 * f) - 8)))


def tope_propio(v):
    """Para los diálogos pequeños que toman el tamaño de su contenido: se pueden agrandar y maximizar, pero no
    encoger por debajo de lo que piden (así los botones no se tapan), y nunca más que la pantalla."""
    _x, _y, aw, ah = area_util(v)
    f = factor(v)
    v.minsize(max(200, min(v.winfo_reqwidth(), aw - 16)), max(120, min(v.winfo_reqheight(), ah - int(40 * f) - 8)))


def alto_segun_contenido(v, alto_contenido, ancho=None):
    """Ajusta el ALTO de la ventana a lo que ocupa su contenido (en píxeles), sin pasar de la pantalla. Si no cabe,
    se queda con el máximo (y el contenido se desplaza). Mantiene el ancho y centra en vertical."""
    f = factor(v)
    x0, y0, aw, ah = area_util(v)
    tit = int(40 * f)
    v.update_idletasks()
    W = ancho or v.winfo_width()
    H = max(200, min(int(alto_contenido), ah - tit - 8))
    x = x0 + max(0, (aw - W) // 2)
    y = y0 + max(0, (ah - H - tit) // 2)
    v.geometry(f"{W}x{H}+{x}+{y}")
    return W, H


class Desplazable(ttk.Frame):
    """Marco con barra de desplazamiento vertical (aparece solo si hace falta). Poner los controles en .interior.
    pagina=True: con el color de la franja entre tarjetas (inicio y Ajustes)."""

    def __init__(self, padre, pagina=False, **kw):
        relleno = kw.pop("padding", 0)
        super().__init__(padre, style="Pagina.TFrame" if pagina else "TFrame", **kw)
        self.pagina = pagina
        self.lienzo = tk.Canvas(self, highlightthickness=0, borderwidth=0,
                                background=C["pagina"] if pagina else C["fondo"])
        self.barra = ttk.Scrollbar(self, orient="vertical", command=self.lienzo.yview,
                                   style="Pagina.Vertical.TScrollbar" if pagina else "Vertical.TScrollbar")
        self.interior = ttk.Frame(self.lienzo, style="Pagina.TFrame" if pagina else "TFrame", padding=relleno)
        self._id = self.lienzo.create_window(0, 0, window=self.interior, anchor="nw")
        self.lienzo.configure(yscrollcommand=self.barra.set)
        self.lienzo.pack(side="left", fill="both", expand=True)
        self._con_barra = False
        self.al_cambiar_ancho = None
        self.interior.bind("<Configure>", self._recolocar)
        self.lienzo.bind("<Configure>", self._recolocar)
        # v2.11: rueda del ratón. Antes se ponía/quitaba con Enter/Leave del marco y en Windows se perdía (Leave al
        # pasar a un control de dentro, varias páginas pisándose el bind_all). Ahora hay UN solo manejador global que
        # mira qué hay debajo del puntero y desplaza el Desplazable que lo contiene.
        if not Desplazable._rueda_puesta:
            Desplazable._rueda_puesta = True
            self.bind_all("<MouseWheel>", Desplazable._rueda_global, add="+")
            self.bind_all("<Button-4>", lambda e: Desplazable._rueda_global(e, 120), add="+")
            self.bind_all("<Button-5>", lambda e: Desplazable._rueda_global(e, -120), add="+")

    _rueda_puesta = False

    @staticmethod
    def _rueda_global(ev, delta=None):
        try:
            w = ev.widget.winfo_containing(ev.x_root, ev.y_root) or ev.widget
        except Exception:
            w = getattr(ev, "widget", None)
        if not hasattr(w, "winfo_class"):
            return None
        if isinstance(w, (tk.Listbox, tk.Text, ttk.Treeview)):
            return None  # se desplazan solos
        while w is not None:
            if isinstance(w, Desplazable):
                if w._con_barra:
                    d = delta if delta is not None else ev.delta
                    w.lienzo.yview_scroll(int(-d / 120) or (-1 if d > 0 else 1), "units")
                return "break"
            w = getattr(w, "master", None)
        return None

    def color(self):
        """Tras cambiar de tema."""
        self.lienzo.configure(background=C["pagina"] if self.pagina else C["fondo"])

    def _recolocar(self, _ev=None):
        ancho = self.lienzo.winfo_width()
        if ancho > 1:
            self.lienzo.itemconfigure(self._id, width=ancho)
            if self.al_cambiar_ancho and ancho != getattr(self, "_ancho_visto", None):
                self._ancho_visto = ancho
                try:
                    self.al_cambiar_ancho(ancho)
                except tk.TclError:
                    pass
        self.lienzo.configure(scrollregion=(0, 0, ancho, self.interior.winfo_reqheight()))
        falta = self.interior.winfo_reqheight() > self.lienzo.winfo_height() + 1
        if falta and not self._con_barra:
            self.barra.pack(side="right", fill="y", before=self.lienzo)
            self._con_barra = True
        elif not falta and self._con_barra:
            self.barra.pack_forget()
            self.lienzo.yview_moveto(0)
            self._con_barra = False

    def ver(self, widget):
        """Desplaza para que se vea 'widget' (por ejemplo, un aviso al final)."""
        self.update_idletasks()
        y = widget.winfo_rooty() - self.interior.winfo_rooty()
        alto = max(1, self.interior.winfo_reqheight())
        self.lienzo.yview_moveto(max(0.0, min(1.0, (y - 20) / alto)))


def ajustar_textos(contenedor, ancho, margen=40):
    """Parte los textos largos (los que tienen «wraplength») al ancho REAL disponible. Los que llevan el atributo
    _ancho_propio (función ancho_total -> ancho del texto) lo usan; los demás, ancho - margen."""
    pila = list(contenedor.winfo_children())
    while pila:
        w = pila.pop()
        pila.extend(w.winfo_children())
        if isinstance(w, ttk.Label):
            try:
                if int(str(w.cget("wraplength")) or 0) > 0:
                    propio = getattr(w, "_ancho_propio", None)
                    w.configure(wraplength=max(px(140), int(propio(ancho)) if propio else ancho - margen))
            except (tk.TclError, ValueError):
                pass


def envolver(etiqueta, contenedor=None, margen=0):
    """La etiqueta parte su texto al ancho de su contenedor (menos 'margen' píxeles), también al cambiar el tamaño de
    la ventana. Así ningún texto largo se sale por la derecha."""
    c = contenedor or etiqueta.master

    def al(e, lbl=etiqueta):
        try:
            lbl.configure(wraplength=max(px(140), e.width - margen))
        except tk.TclError:
            pass
    c.bind("<Configure>", al, add="+")
    return etiqueta


# ---------------- indicadores de opción y casilla bien visibles ----------------
def _dibujar(raiz, lado, forma, hueco=0):
    """Imagen lado x lado (+ hueco transparente a la derecha). forma(x, y) -> color o None, x/y en 0..1 (4x4 muestras)."""
    ancho = lado + hueco
    out = bytearray(ancho * lado * 4)
    for py in range(lado):
        for px_ in range(lado):
            cols = []
            for sy in range(4):
                for sx in range(4):
                    c = forma((px_ + (sx + 0.5) / 4) / lado, (py + (sy + 0.5) / 4) / lado)
                    if c:
                        cols.append(c)
            if not cols:
                continue
            rgb = [sum(_hex(c)[i] for c in cols) / len(cols) for i in range(3)]
            i = (py * ancho + px_) * 4
            out[i], out[i + 1], out[i + 2], out[i + 3] = int(rgb[0]), int(rgb[1]), int(rgb[2]), int(round(len(cols) / 16.0 * 255))
    return _foto(ancho, lado, bytes(out))


def _indicadores(raiz, s):
    lado = max(16, px(18))
    sep = px(8)
    grosor = max(0.09, 1.8 * F / lado)
    borde_off = C["suave"]
    relleno = C["campo"]
    ac, ac_txt = C["acento"], C["acento_texto"]
    gris, gris_borde = C["apagado_texto"], _mezcla(C["fondo"], C["suave"], 0.45)

    def radio(borde, dentro, punto):
        def forma(x, y):
            d = ((x - 0.5) ** 2 + (y - 0.5) ** 2) ** 0.5
            if d > 0.47:
                return None
            if d > 0.47 - grosor:
                return borde
            if punto and d < 0.24:
                return punto
            return dentro
        return forma

    def casilla(borde, dentro, marca):
        rr = 0.22  # esquinas redondeadas

        def fuera(x, y, m):
            qx, qy = abs(x - 0.5) - (0.5 - m - rr), abs(y - 0.5) - (0.5 - m - rr)
            return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - rr

        def forma(x, y):
            if fuera(x, y, 0.04) > 0:
                return None
            if marca:
                def cerca(ax, ay, bx, by):
                    dx, dy = bx - ax, by - ay
                    t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
                    return ((x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2) ** 0.5 < 0.07
                if cerca(0.26, 0.52, 0.43, 0.69) or cerca(0.43, 0.69, 0.76, 0.33):
                    return marca
                return dentro
            if fuera(x, y, 0.04 + grosor) > 0:
                return borde
            return dentro
        return forma

    r_off = _dibujar(raiz, lado, radio(borde_off, relleno, None), sep)
    r_on = _dibujar(raiz, lado, radio(ac, relleno, ac), sep)
    r_doff = _dibujar(raiz, lado, radio(gris_borde, C["apagado"], None), sep)
    r_don = _dibujar(raiz, lado, radio(gris_borde, C["apagado"], gris), sep)
    c_off = _dibujar(raiz, lado, casilla(borde_off, relleno, None), sep)
    c_on = _dibujar(raiz, lado, casilla(ac, ac, ac_txt), sep)
    c_doff = _dibujar(raiz, lado, casilla(gris_borde, C["apagado"], None), sep)
    c_don = _dibujar(raiz, lado, casilla(gris, gris, C["apagado"]), sep)
    n = _N[0]
    s.element_create(f"Vivo{n}.Radiobutton.indicator", "image", r_off,
                     ("disabled", "selected", r_don), ("disabled", r_doff), ("selected", r_on),
                     sticky="")
    s.element_create(f"Vivo{n}.Checkbutton.indicator", "image", c_off,
                     ("disabled", "selected", c_don), ("disabled", c_doff), ("selected", c_on),
                     sticky="")
    for w, nombre in (("TRadiobutton", "Radiobutton"), ("TCheckbutton", "Checkbutton")):
        s.layout(w, [(f"{nombre}.padding", {"sticky": "nswe", "children": [
            (f"Vivo{n}.{nombre}.indicator", {"side": "left", "sticky": ""}),
            (f"{nombre}.focus", {"side": "left", "sticky": "w", "children": [(f"{nombre}.label", {"sticky": "nswe"})]})]})])
        s.configure(w, padding=(px(2), px(4)))
        s.map(w, foreground=[("disabled", C["apagado_texto"])])


def fondo_tk(widget, campo=False):
    """Colores para widgets tk clásicos (Text, Listbox, Toplevel, Canvas, Scale)."""
    try:
        if isinstance(widget, (tk.Text, tk.Listbox)):
            # la Listbox NO tiene «insertbackground»: se pone solo en Text
            extra = {"insertbackground": C["texto"]} if isinstance(widget, tk.Text) else {}
            widget.configure(background=C["registro"] if not campo else C["campo"], foreground=C["texto"],
                             selectbackground=C["sel"], selectforeground=C["texto"],
                             highlightthickness=1, highlightbackground=C["borde"], highlightcolor=C["acento"],
                             relief="flat", borderwidth=0, **extra)
        elif isinstance(widget, tk.Scale):
            widget.configure(background=C["fondo"], troughcolor=C["borde"], highlightthickness=0, borderwidth=0,
                             activebackground=C["acento"], sliderrelief="flat")
        else:
            widget.configure(background=C["fondo"])
    except tk.TclError:
        pass


class CampoClave(ttk.Frame):
    """Campo de contraseña con •••• y un botón «ojo» para verla."""

    def __init__(self, padre, variable, ancho=36, **kw):
        super().__init__(padre, **kw)
        self.var = variable
        self.entrada = ttk.Entry(self, textvariable=variable, width=ancho, show="•")
        self.entrada.pack(side="left", fill="x", expand=True)
        self.boton = ttk.Button(self, command=self.alternar, style="Enlace.TButton", takefocus=0)
        poner_icono(self.boton, "ojo", 18, "gris")
        self.boton.pack(side="left", padx=(px(4), 0))
        self.visible = False

    def alternar(self):
        self.visible = not self.visible
        self.entrada.config(show="" if self.visible else "•")
        poner_icono(self.boton, "ojo_no" if self.visible else "ojo", 18, "gris")

    def focus_set(self):
        self.entrada.focus_set()


# ---------------- piezas de ventana que se repiten ----------------
def tarjeta(padre, titulo=None, icono_nombre=None, relleno=(16, 12), separacion=(0, 10)):
    """Tarjeta redondeada sobre la «pagina». Devuelve el marco donde poner los controles (ya con su título)."""
    t = ttk.Frame(padre, style="Tarjeta.TFrame", padding=(px(relleno[0]), px(relleno[1])))
    t.pack(fill="x", pady=(px(separacion[0]), px(separacion[1])))
    if titulo:
        if icono_nombre:
            etiqueta_icono(t, titulo, icono_nombre, "enlace", "Seccion.TLabel", 18).pack(anchor="w", pady=(0, px(6)))
        else:
            ttk.Label(t, text=titulo, style="Seccion.TLabel").pack(anchor="w", pady=(0, px(6)))
    return t


def dialogo_clave(padre, titulo, explicacion, repetir=False, boton_ok="Guardar", minimo=1, texto_campo="Contraseña:",
                  validar=None):
    """Pide una contraseña con •••• y ojo, diciendo PARA QUÉ es. repetir=True la pide dos
    veces. Devuelve la contraseña o None."""
    res = {"v": None}
    v = tk.Toplevel(padre)
    v.title(titulo)
    fondo_tk(v)
    caja = ttk.Frame(v, padding=px(22))
    caja.pack(fill="both", expand=True)
    etiqueta_icono(caja, titulo, "llave", "enlace", "Seccion.TLabel", 20).pack(anchor="w")
    ttk.Label(caja, text=explicacion, style="Sub.TLabel", wraplength=px(430), justify="left").pack(anchor="w", pady=(px(4), px(12)))
    ttk.Label(caja, text=texto_campo, style="Negrita.TLabel").pack(anchor="w")
    v1 = tk.StringVar()
    c1 = CampoClave(caja, v1, ancho=38)
    c1.pack(fill="x", pady=(px(2), 0))
    v2 = tk.StringVar()
    if repetir:
        ttk.Label(caja, text="Repítela:", style="Negrita.TLabel").pack(anchor="w", pady=(px(10), 0))
        CampoClave(caja, v2, ancho=38).pack(fill="x", pady=(px(2), 0))
    lbl = ttk.Label(caja, text="", style="Aviso.TLabel", wraplength=px(430), justify="left")
    lbl.pack(anchor="w", pady=(px(6), 0))
    fila = ttk.Frame(caja)
    fila.pack(fill="x", pady=(px(8), 0))

    def aceptar(_e=None):
        a = v1.get()
        if len(a) < minimo:
            lbl.config(text=f"Tiene que tener al menos {minimo} caracteres." if minimo > 1 else "Escribe la contraseña.")
            return
        problema = validar(a) if validar else None
        if problema:  # v2.10: p. ej. contraseña de cifrado solo ASCII
            lbl.config(text=problema)
            return
        if repetir and a != v2.get():
            lbl.config(text="Las dos no son iguales.")
            return
        res["v"] = a
        v.destroy()
    ttk.Button(fila, text=boton_ok, style="Acento.TButton", command=aceptar).pack(side="right")
    ttk.Button(fila, text="Cancelar", command=v.destroy).pack(side="right", padx=px(6))
    v.bind("<Return>", aceptar)
    v.bind("<Escape>", lambda e: v.destroy())
    try:
        if padre.winfo_viewable():
            v.transient(padre)
        v.update_idletasks()
        x0, y0, aw, ah = area_util(v)
        v.geometry(f"+{x0 + max(0, (aw - v.winfo_reqwidth()) // 2)}+{y0 + max(0, (ah - v.winfo_reqheight()) // 3)}")
        tope_propio(v)
        v.deiconify()
        v.lift()
        v.focus_force()
        c1.focus_set()
        v.grab_set()
    except tk.TclError:
        pass
    padre.wait_window(v)
    return res["v"]
