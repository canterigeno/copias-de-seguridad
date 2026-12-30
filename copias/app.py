"""app.py — Ventana del programa «Copias de seguridad»."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import asistente
import actualizar
import automatico
import periodo
import boveda
import conexion
import locales
import motor
import navegador
import sistema
import tema
import veracrypt

VERSION = "2.18.2"
CARPETA_PROGRAMA = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
# v2.14: la versión INSTALADA (instalador, en «Archivos de programa»,
# donde no se puede escribir) lleva «instalada.txt» junto al .exe y guarda config.json en la carpeta de datos del
# usuario (%LOCALAPPDATA%\CopiasSeguridad, la misma de la bóveda). La PORTABLE (pen) sigue con config.json a su lado.
INSTALADA = os.path.isfile(os.path.join(CARPETA_PROGRAMA, "instalada.txt"))
CARPETA_CONFIG = boveda.carpeta_datos() if INSTALADA else CARPETA_PROGRAMA
RUTA_CONFIG = os.path.join(CARPETA_CONFIG, "config.json")


def config_de_la_portable():
    """v2.14: al estrenar la versión instalada, busca el config.json de la portable que se usaba antes: la de la
    copia automática (la tarea de Windows dice dónde está su .exe). Devuelve la ruta o None."""
    try:
        prog = automatico.programa_de_la_tarea()
    except Exception:
        prog = None
    if not prog:
        return None
    c = os.path.join(os.path.dirname(prog), "config.json")
    if os.path.normcase(os.path.abspath(c)) == os.path.normcase(os.path.abspath(RUTA_CONFIG)):
        return None
    return c if os.path.isfile(c) else None


def cargar_config():
    """config.json es TUYO (lo que elegiste). v2.9: los ZIP ya no lo traen; traen una configuración de partida
    (config_inicial.json o config_ejemplo.json) que solo se usa la primera vez, así que al ACTUALIZAR en la misma
    carpeta nunca se pisa lo que tenías. v2.14: la instalada, la primera vez, trae la de la portable si la hay."""
    if INSTALADA and not os.path.isfile(RUTA_CONFIG):
        vieja = config_de_la_portable()
        if vieja:
            shutil.copy2(vieja, RUTA_CONFIG)
    if not os.path.isfile(RUTA_CONFIG):
        partida = next((p for p in (os.path.join(CARPETA_PROGRAMA, "config_inicial.json"),
                                    os.path.join(CARPETA_PROGRAMA, "config_ejemplo.json")) if os.path.isfile(p)), None)
        if partida:
            with open(partida, encoding="utf-8") as fh, open(RUTA_CONFIG, "w", encoding="utf-8") as out:
                out.write(fh.read())
        else:
            with open(RUTA_CONFIG, "w", encoding="utf-8") as out:
                json.dump({"modo": "sencillo", "centro": {}, "trabajos": []}, out)
    with open(RUTA_CONFIG, encoding="utf-8") as fh:
        return quitar_direcciones_retiradas(json.load(fh))


# v2.15.3: la red ZeroTier antigua ya no existe; su dirección solo estorbaba (espera y mensaje de error).
DIRECCIONES_RETIRADAS = {"10.128.56.14"}


def quitar_direcciones_retiradas(config):
    """Quita las direcciones retiradas de lo guardado, solo si queda alguna otra (nunca deja el destino vacío)."""
    centro = config.get("centro") or {}
    dirs = centro.get("direcciones") or []
    quedan = [d for d in dirs if conexion.limpiar_direccion(d) not in DIRECCIONES_RETIRADAS]
    if quedan and len(quedan) < len(dirs):
        centro["direcciones"] = quedan
    return config


def escribir_config(config):
    tmp = RUTA_CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, RUTA_CONFIG)


def destino_configurado(config):
    c = config.get("centro") or {}
    return bool(c.get("recurso") and c.get("direcciones")) or bool(c.get("rutas"))


def destino_con_otra_clave(mot):
    """v2.9: True si la carpeta de destino YA tiene cosas que NO se abren con esta contraseña de cifrado (copias hechas
    con otra contraseña, o archivos que no son de la app). False si está vacía, si se abre o si no se puede saber."""
    import llavero
    try:
        llavero._conectar(mot)
        c1, crudo, _e = llavero._rc(mot, ["lsf", mot.crudo, "--max-depth", "1"], tiempo=60)
        if c1 != 0 or not any(l.strip() for l in crudo.splitlines()):
            return False
        c2, claro, _e = llavero._rc(mot, ["lsf", "centro:", "--max-depth", "1"], tiempo=60)
        return c2 == 0 and not any(l.strip() for l in claro.splitlines())
    except Exception:
        return False


def carpeta_nueva_al_lado(config, dir_estado):
    """v2.9: las copias nuevas de ESTE equipo pasan a una carpeta nueva al lado de la que tenía («… (desde fecha)»), para
    no mezclar dos contraseñas de cifrado en la misma carpeta. No borra nada: lo anterior sigue donde estaba y el
    estado local (última copia, catálogo…) se aparta. Devuelve el texto de lo hecho (o "" si no hay destino)."""
    sello = datetime.datetime.now().strftime("%Y-%m-%d")
    c = dict(config.get("centro") or {})
    if c.get("recurso"):
        vieja = (c.get("carpeta") or "").rstrip("/")
        c["carpeta"] = (vieja + f" (desde {sello})") if vieja else f"copias (desde {sello})"
        texto = (f"Las copias nuevas van a «{c['recurso']}/{c['carpeta']}». Las anteriores siguen en "
                 f"«{c['recurso']}/{vieja}» y se abren con la contraseña anterior.")
    elif c.get("rutas"):
        c["rutas"] = [r.rstrip("\\/") + f" (desde {sello})" for r in c["rutas"]]
        for r in c["rutas"]:  # con ruta de carpeta (no SMB con usuario) la carpeta tiene que existir
            try:
                os.makedirs(r, exist_ok=True)
            except OSError:
                pass
        texto = "Las copias nuevas van a una carpeta nueva al lado de la anterior: " + " | ".join(c["rutas"])
    else:
        return ""
    config["centro"] = c
    escribir_config(config)
    for nombre in ("estado.json", "bisync", "catalogos"):
        p = os.path.join(dir_estado, nombre)
        if os.path.exists(p):
            try:
                os.replace(p, os.path.join(dir_estado, f"{nombre}.anterior-{datetime.datetime.now():%Y%m%d-%H%M%S}"))
            except OSError:
                pass
    return texto


class DialogoMaestra:
    """Pide la CONTRASEÑA DE CIFRADO al abrir (•••• y ojo), dice para qué es y deja «Recordar en este equipo»
    marcado. v2.9: enlace «No la recuerdo / empezar de cero» (self.empezar_de_cero = True)."""

    def __init__(self, raiz, error=""):
        self.valor, self.recordar, self.empezar_de_cero = None, True, False
        px = tema.px
        v = self.v = tk.Toplevel(raiz)
        v.title("Copias de seguridad")
        tema.fondo_tk(v)
        v.protocol("WM_DELETE_WINDOW", v.destroy)
        caja = ttk.Frame(v, padding=px(24))
        caja.pack(fill="both", expand=True)
        cab = ttk.Frame(caja)
        cab.pack(fill="x")
        ttk.Label(cab, image=tema.logo(40)).pack(side="left", padx=(0, px(12)))
        tit = ttk.Frame(cab)
        tit.pack(side="left")
        ttk.Label(tit, text="Contraseña de cifrado", style="Seccion.TLabel").pack(anchor="w")
        ttk.Label(tit, text="Copias de seguridad", style="Sub.TLabel").pack(anchor="w")
        ttk.Label(caja, text="Es la que cifra tus copias: sin ella no se pueden leer.\n(No es la del TrueNAS ni la de "
                  "VeraCrypt.)", style="Sub.TLabel", justify="left").pack(anchor="w", pady=(px(12), px(8)))
        self.var = tk.StringVar()
        self.campo = tema.CampoClave(caja, self.var, ancho=36)
        self.campo.pack(fill="x")
        self.var_rec = tk.BooleanVar(value=True)
        ttk.Checkbutton(caja, text="Recordarla en este equipo (protegida por Windows)", variable=self.var_rec).pack(
            anchor="w", pady=(px(10), 0))
        self.lbl = ttk.Label(caja, text=error, style="Aviso.TLabel", wraplength=px(380), justify="left")
        self.lbl.pack(anchor="w", pady=(px(6), 0))
        fila = ttk.Frame(caja)
        fila.pack(fill="x", pady=(px(10), 0))
        ttk.Button(fila, text="Abrir", style="Acento.TButton", command=self.aceptar).pack(side="right")
        ttk.Button(fila, text="Salir", command=v.destroy).pack(side="right", padx=px(6))
        self.b_cero = ttk.Button(fila, text="No la recuerdo…", style="Enlace.TButton", command=self.cero)
        self.b_cero.pack(side="left")
        v.bind("<Return>", lambda e: self.aceptar())
        if raiz.winfo_viewable():
            v.transient(raiz)
        try:
            v.update_idletasks()
            x0, y0, aw, ah = tema.area_util(v)
            v.geometry(f"+{x0 + max(0, (aw - v.winfo_reqwidth()) // 2)}+{y0 + max(0, (ah - v.winfo_reqheight()) // 3)}")
            tema.tope_propio(v)      # se puede agrandar, pero no encoger hasta tapar los botones
        except tk.TclError:
            pass
        v.deiconify()
        v.lift()
        try:
            v.focus_force()
            self.campo.focus_set()
            v.grab_set()
        except tk.TclError:
            pass

    def aceptar(self):
        self.valor, self.recordar = self.var.get(), bool(self.var_rec.get())
        self.v.destroy()

    def cero(self):
        self.empezar_de_cero = True
        self.v.destroy()


TEXTO_EMPEZAR_DE_CERO = (
    "Vas a hacer que este equipo OLVIDE todo lo que tiene guardado de la app:\n\n"
    "  · la contraseña de cifrado (y la bóveda donde se guardan las demás)\n"
    "  · el usuario y la contraseña del TrueNAS\n"
    "  · la contraseña de VeraCrypt\n"
    "  · la copia automática\n\n"
    "NO se borra nada del TrueNAS ni de tus discos: las copias que ya hay siguen ahí y se abren con la contraseña de "
    "cifrado con la que se hicieron. Lo que elegiste (destino, volúmenes, qué copiar) también se conserva.\n\n"
    "Después el asistente te pide otra vez el usuario del TrueNAS y una contraseña de cifrado.")


def empezar_de_cero(registro=None):
    """Borra de ESTE equipo todas las contraseñas guardadas y la bóveda. No toca el TrueNAS ni la configuración.
    Devuelve la lista de lo que ha quitado."""
    import llavero
    hecho = []
    try:
        if automatico.activa():
            automatico.desprogramar()
            hecho.append("copia automática desactivada")
    except Exception as e:
        hecho.append(f"(no pude quitar la tarea de la copia automática: {e})")
    for nombre, f in (("contraseña de cifrado recordada", automatico.olvidar_recordada),
                      ("contraseña de cifrado de la copia automática", automatico.olvidar_maestra),
                      ("contraseña de VeraCrypt (forma antigua)", automatico.olvidar_veracrypt),
                      ("llave de la contraseña de VeraCrypt", llavero.borrar_llave)):
        try:
            f()
            hecho.append(nombre)
        except Exception as e:
            hecho.append(f"(no pude quitar: {nombre}: {e})")
    try:
        ruta = boveda.ruta_por_defecto()
        if os.path.isfile(ruta):
            os.replace(ruta, ruta + ".anterior")  # no se pierde: sin su contraseña no sirve de nada, pero queda
            hecho.append("bóveda (usuario y contraseña del TrueNAS)")
    except Exception as e:
        hecho.append(f"(no pude quitar la bóveda: {e})")
    if registro:
        registro("Empezar de cero: " + "; ".join(hecho))
    return hecho


def pedir_maestra(raiz):
    """Abre la bóveda: con la contraseña RECORDADA en este equipo si la hay; si no, la pide (con opción de recordarla).
    Devuelve (maestra, datos) · (None, None) si se sale · ("__CERO__", None) si eligió empezar de cero."""
    try:
        guardada = automatico.leer_recordada()
    except Exception:
        guardada = None
    if guardada:
        try:
            return guardada, boveda.abrir(guardada)
        except boveda.ContrasenaIncorrecta:
            automatico.olvidar_recordada()  # ya no vale (se cambió): se vuelve a pedir
    error = ""
    for _ in range(5):
        d = DialogoMaestra(raiz, error)
        raiz.wait_window(d.v)
        if getattr(d, "empezar_de_cero", False):
            if messagebox.askyesno("Empezar de cero", TEXTO_EMPEZAR_DE_CERO + "\n\n¿Seguir?", parent=raiz) and \
                    messagebox.askyesno("Empezar de cero", "Segunda confirmación: ¿olvidar en este equipo todas las "
                                        "contraseñas guardadas y volver al asistente?", parent=raiz):
                empezar_de_cero()
                return "__CERO__", None
            error = ""
            continue
        if d.valor is None:
            return None, None
        try:
            datos = boveda.abrir(d.valor)
        except boveda.ContrasenaIncorrecta:
            error = "Contraseña de cifrado incorrecta. Prueba otra vez."
            continue
        if d.recordar:
            try:
                automatico.recordar_maestra(d.valor)
            except Exception:
                pass
        return d.valor, datos
    return None, None


def preparar_trabajos(config, nombres=None, registro=print):
    """Lista de trabajos listos para el motor (resuelve discos por etiqueta y expande «PC completo»)."""
    res = []
    for t in config.get("trabajos", []):
        if nombres is not None and t["nombre"] not in nombres:
            continue
        if nombres is None and not t.get("activo", True):
            continue
        t = dict(t)
        if t.get("tipo") == "pc_completo":
            res.extend(motor.expandir_pc_completo(t))
            continue
        for k in ("origen", "destino"):
            if t.get(k):
                r = sistema.resolver_ruta(t[k])
                if r is None:
                    registro(f"{t['nombre']}: el disco «{t[k]}» no está conectado; se salta.")
                    t = None
                    break
                t[k] = r
        if t:
            res.append(t)
    return res


def montador_volumenes(config, clave, registro, montados_app, automatica=False):
    """v2.7: para trabajos del TrueNAS con origen «vol:Nombre\\…»: monta en SOLO LECTURA si hace falta.
    Devuelve una función trabajo -> (sesion, origen_real o None, frenos)."""
    def montar(t):
        nombre, _ = locales.partir(t.get("origen", ""))
        v = locales.volumen(config, nombre)
        if automatica and not clave and v and not veracrypt.montado(v["letra"]):
            return None, None, [(f"«{nombre}» no está montado y la contraseña de VeraCrypt no está guardada: la copia "
                                 "automática no lo copia (ábrelo con la app o guarda la contraseña en Ajustes).", True)]
        ses = locales.Sesion(config, {}, clave, registro, montados_app)
        frenos = []
        o = ses.resolver(t["origen"], True, t["nombre"], "origen", frenos)
        return ses, o, frenos

    def remontar(t):
        """v2.13: el volumen se montó en SOLO LECTURA para copiar; para traer novedades del NAS hace falta escribir.
        Solo si lo montó la app: se desmonta (sin forzar) y se vuelve a montar con escritura. Devuelve la ruta o None."""
        nombre, sub = locales.partir(t.get("origen", ""))
        v = locales.volumen(config, nombre) if nombre else None
        if not v:
            return None
        L = v["letra"]
        if L not in montados_app:
            registro(f"{L}: lo montaste tú (no la app): no lo vuelvo a montar con escritura.")
            return None
        origen = locales.origen_para_montar(v)
        if origen is None:
            return None
        ok, motivo = veracrypt.desmontar(L, registro=registro)
        registro(motivo)
        if not ok:
            return None
        ok, motivo = veracrypt.montar(origen, L, clave, solo_lectura=False, registro=registro)
        registro(f"{nombre} (con escritura, para traer novedades del NAS): {motivo}")
        if not ok:
            ok2, m2 = veracrypt.montar(origen, L, clave, solo_lectura=True, registro=registro)
            registro(f"{nombre} (otra vez en solo lectura): {m2}")
            if not ok2:
                montados_app.pop(L, None)
            return None
        return os.path.join(L + ":\\", sub) if sub else L + ":\\"
    montar.remontar = remontar
    return montar


def paso_novedades(mot, t, registro, decidir, remontar=None):
    """v2.13: ANTES de copiar un trabajo al TrueNAS, mira si en el NAS hay novedades hechas desde
    otro aparato (móvil), pregunta («decidir») y trae al PC lo elegido. Lo que se deja «Ahora no» se excluye de esta
    copia (el NAS lo conserva). Devuelve el trabajo listo para copiar."""
    import novedades
    if t.get("tipo", "copia") != "copia" or not decidir:
        return t
    try:
        novs = novedades.revisar(mot, t, t["origen"], registro)
    except Exception as e:
        if mot.cancelado:
            raise
        registro(f"AVISO: no pude mirar las novedades del NAS ({e}); la copia sigue como siempre.")
        return t
    if not novs:
        return t
    novs = decidir(t, novs) or novedades.todo_ahora_no(novs)
    t = dict(t)
    if novedades.necesita_escribir(novs) and not novedades.se_puede_escribir(t["origen"]):
        nuevo = remontar(t) if remontar else None
        if nuevo:
            t["origen"] = nuevo
        if not nuevo or not novedades.se_puede_escribir(t["origen"]):
            registro("AVISO: el origen no deja escribir (solo lectura): no se trae nada al PC; todo queda «Ahora no».")
            novedades.todo_ahora_no(novs)
    hechos, problemas = novedades.aplicar(mot, t["origen"], novs, registro)
    ex = novedades.exclusiones(novs)
    if ex:
        t["exclusiones_extra"] = list(t.get("exclusiones_extra", [])) + ex
        t["_conservar"] = novedades.conservar(novs)
        registro(f"Novedades del NAS: {len(ex)} ruta(s) se quedan como están en el NAS (no se tocan en esta copia).")
    t["_novedades"] = {"hechos": hechos, "problemas": problemas,
                       "pendientes": sum(1 for d in novs if d["decision"] == "ahora_no")}
    registro(f"Novedades del NAS: {hechos} hecha(s) en el PC" + (f", {len(problemas)} sin poder hacer" if problemas else "")
             + ".")
    return t


def decidir_automatica(avisos):
    """Copia automática (nadie delante): no se trae ni se borra nada; todo «Ahora no» y aviso de Windows al final."""
    import novedades

    def decidir(t, novs):
        avisos.append((t["nombre"], len(novs)))
        return novedades.todo_ahora_no(novs)
    return decidir


def ejecutar_lista(mot, trabajos, forzar, registro, al_frenar=None, al_empezar=None, montador=None, decidir=None):
    """Lanza los trabajos uno detrás de otro. Devuelve (ok, frenados, errores).
    v2.13: «decidir(trabajo, novedades) -> novedades con decisión» activa las novedades del NAS → PC."""
    ok, frenados, errores = 0, [], []
    mot.cancelado = False
    for i, t in enumerate(trabajos, 1):
        if mot.cancelado:
            break
        if al_empezar:
            al_empezar(t["nombre"] + (f" (copia {i} de {len(trabajos)})" if len(trabajos) > 1 else ""))
        registro(f"=== {t['nombre']} ({t.get('tipo', 'copia')}) ===")
        sesion = None
        if locales.partir(t.get("origen", ""))[0]:
            # v2.7: volumen VeraCrypt (p. ej. E: «MiVolumen»): se monta en solo lectura y se desmonta al acabar
            fr = [("No hay cómo montar volúmenes aquí.", True)]
            o = None
            if montador:
                sesion, o, fr = montador(t)
            if o is None or any(d for _, d in fr):
                motivo = "; ".join(x for x, _ in fr) or "no se pudo montar"
                registro(f"SALTADA {t['nombre']}: {motivo}")
                errores.append((t, motivo))
                mot.guardar_estado(t["nombre"], {"ok": False, "error": ("SALTADA: " + motivo)[:150],
                                                 "fecha": datetime.datetime.now().isoformat(timespec="seconds")})
                if sesion:
                    for a in sesion.cerrar():
                        registro(a)
                continue
            t_vol = dict(t)
            t = dict(t)
            t["origen"] = o
        else:
            t_vol = None
        try:
            if decidir and not forzar:
                rem = getattr(montador, "remontar", None)
                t = paso_novedades(mot, t, registro, decidir,
                                   (lambda _t: rem(t_vol)) if (rem and t_vol) else None)
            _un_trabajo(mot, t, forzar, registro)
            ok += 1
        except motor.FrenoActivado as e:
            frenados.append((t, str(e)))
            registro(f"DETENIDA {t['nombre']}: {e}")
            mot.guardar_estado(t["nombre"], {"ok": False, "error": "DETENIDA: " + str(e)[:120],
                                             "fecha": datetime.datetime.now().isoformat(timespec="seconds")})
            if al_frenar:
                al_frenar(t, str(e))
        except Exception as e:
            errores.append((t, str(e)))
            registro(f"ERROR {t['nombre']}: {e}")
            mot.guardar_estado(t["nombre"], {"ok": False, "error": str(e)[:150],
                                             "fecha": datetime.datetime.now().isoformat(timespec="seconds")})
        finally:
            if sesion:
                for a in sesion.cerrar():  # desmonta SIEMPRE lo que montó para esta copia (sin forzar)
                    registro("AVISO: " + a)
    return _despues_de_lista(mot, trabajos, ok, frenados, errores, registro)


def _un_trabajo(mot, t, forzar, registro):
    if t.get("modo_pc_completo") and t.get("guardar_lista_programas", True) and t["nombre"].endswith("usuario"):
        f = motor.lista_programas_instalados(os.path.join(t["origen"], "Documents", "_lista_programas"))
        if f:
            registro(f"Lista de programas instalados guardada en {f}")
    r = mot.ejecutar(t, forzar_borrados=forzar)
    registro(f"OK {t['nombre']}: {r.get('segundos')} s" + (" · verificado" if r.get("verificado") else ""))


def _despues_de_lista(mot, trabajos, ok, frenados, errores, registro):
    hechos = [t.get("carpeta_centro", t["nombre"]) for t in trabajos
              if (mot.leer_estado().get(t["nombre"]) or {}).get("catalogo") is not None]
    if hechos and not mot.cancelado and mot.config.get("catalogo", True):
        try:  # v2.4: ficha del aparato para el buscador común
            import catalogo
            catalogo.escribir_aparato(mot, VERSION, hechos)
        except Exception as e:
            registro(f"AVISO: no pude subir la ficha del aparato al catálogo: {e}")
    # v2.6: las versiones antiguas se guardan PARA SIEMPRE salvo que el usuario elija un plazo en Ajustes. La clave vieja
    # «borrar_versiones_de_mas_de_dias» (180/365 de fábrica, nunca elegida) ya NO se usa.
    anios = anios_versiones_config(mot.config)
    if anios == "escalonado" and not mot.cancelado and not errores and not frenados:
        try:
            quitadas, zips = mot.escalonar_versiones()
            if quitadas or zips:
                registro(f"Versiones escalonadas: {len(quitadas)} intermedia(s) juntada(s) con la anterior"
                         + (f" y {zips} ZIP de nombres largos quitado(s)" if zips else "") + ".")
        except Exception as e:
            registro(f"No pude escalonar las versiones: {e}")
    elif anios and not mot.cancelado and not errores:
        try:
            b = mot.caducar_versiones(anios)
            if b:
                registro(f"Versiones de más de {anios} año(s) borradas (plazo elegido en Ajustes): {len(b)}")
        except Exception as e:
            registro(f"No pude limpiar versiones: {e}")
    return ok, frenados, errores


def anios_versiones_config(config):
    """v2.6: 0 = para siempre (por defecto); 1, 2 o 5 = años elegidos en Ajustes."""
    if config.get("versiones_guardar_anios") == "escalonado":   # v2.16
        return "escalonado"
    try:
        v = int(config.get("versiones_guardar_anios", 0) or 0)
    except Exception:
        return 0
    return v if v in (1, 2, 5) else 0


def _proceso_vivo(pid, creado=None):
    """v2.15: ¿sigue vivo ese proceso (y es el mismo, no un PID reutilizado)? Solo Windows; si no se puede saber, True."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5 or ctypes.GetLastError() == 5  # acceso denegado = existe
        try:
            cod = wintypes.DWORD()
            if k.GetExitCodeProcess(h, ctypes.byref(cod)) and cod.value != 259:
                return False
            if creado:
                c, e, n, u = (wintypes.FILETIME() for _ in range(4))
                if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(n), ctypes.byref(u)):
                    if abs(((c.dwHighDateTime << 32) | c.dwLowDateTime) - int(creado)) > 10_000_000:
                        return False  # mismo número, otro proceso
            return True
        finally:
            k.CloseHandle(h)
    except Exception:
        return True


def _creacion_proceso(pid):
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return 0
        try:
            c, e, n, u = (wintypes.FILETIME() for _ in range(4))
            if k.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(n), ctypes.byref(u)):
                return (c.dwHighDateTime << 32) | c.dwLowDateTime
        finally:
            k.CloseHandle(h)
    except Exception:
        pass
    return 0


class Cerrojo:
    """Evita que la copia automática y la ventana copien a la vez.
    v2.15: el bloqueo guarda PID, hora de creación del proceso, inicio y quién lo puso;
    si ese proceso ya no existe se libera solo; «quien()» dice qué copia es y desde cuándo; «quitar()» lo borra a mano."""

    def __init__(self, ruta=None):
        self.ruta = ruta or os.path.join(boveda.carpeta_datos(), "en_marcha.lock")
        self.tengo = False
        self.motivo = ""

    def _leer(self):
        try:
            with open(self.ruta, "r", encoding="utf-8") as fh:
                d = json.loads(fh.read())
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def quien(self):
        """Texto para el aviso: qué copia y desde cuándo."""
        d = self._leer()
        try:
            desde = datetime.datetime.fromtimestamp(os.path.getmtime(self.ruta)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            desde = "?"
        return (f"la que puso {d.get('quien', 'otro proceso')} (proceso {d.get('pid', '?')}) a las {d.get('desde', desde)}")

    def huerfano(self):
        """True si el bloqueo existe pero su proceso ya no vive (o es viejo de más de 12 h)."""
        if not os.path.exists(self.ruta):
            return False
        d = self._leer()
        pid = d.get("pid")
        if pid is None:
            try:  # formato antiguo: solo el PID en texto
                with open(self.ruta, "r") as fh:
                    pid = int(fh.read().strip())
            except Exception:
                pid = None
        try:
            if (datetime.datetime.now().timestamp() - os.path.getmtime(self.ruta)) > 12 * 3600:
                return True
        except OSError:
            return False
        if pid is None:
            return True
        return not _proceso_vivo(pid, d.get("creado"))

    def coger(self, quien="ventana"):
        try:
            if self.huerfano():
                try:
                    os.remove(self.ruta)  # se quedó de una ejecución que murió
                except OSError:
                    pass
            fd = os.open(self.ruta, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            info = {"pid": os.getpid(), "creado": _creacion_proceso(os.getpid()), "quien": quien,
                    "desde": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
            os.write(fd, json.dumps(info).encode())
            os.close(fd)
            self.tengo = True
            self.motivo = ""
        except FileExistsError:
            self.tengo = False
            self.motivo = self.quien()
        return self.tengo

    def soltar(self):
        if self.tengo:
            try:
                os.remove(self.ruta)
            except OSError:
                pass
            self.tengo = False

    def quitar(self):
        """Botón «Quitar bloqueo»: borra el fichero aunque no sea nuestro (la app solo lo ofrece si no hay copia propia)."""
        try:
            os.remove(self.ruta)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False


class App:
    def __init__(self, raiz):
        self.raiz = raiz
        raiz.title(f"Copias de seguridad {VERSION}")
        raiz.withdraw()
        self.config = cargar_config()
        asistente.estilo(raiz, {"claro": False, "oscuro": True}.get(self.config.get("tema", "auto")))
        tema.poner_icono_ventana(raiz)  # v2.9: logo propio en todas las ventanas (fuera la pluma)
        tema.ajustar_ventana(raiz, 980, 720, 720, 420)  # según pantalla y escala; el alto se afina al contenido
        self.montados = {}  # v2.7: letra -> "usuario" (Solo montar) o "copia" (montado para una copia)
        self.motor = None
        self.maestra, self.datos_boveda = None, None
        self._clave_vc = None  # v2.9: contraseña de VeraCrypt leída del TrueNAS en esta sesión (solo en memoria)
        primera = not boveda.existe()
        if not primera:
            self.maestra, self.datos_boveda = pedir_maestra(raiz)
            if self.maestra == "__CERO__":  # v2.9: «No la recuerdo / empezar de cero»
                self.maestra, primera = None, True
            elif not self.maestra:
                raiz.destroy()
                return
        if primera:
            if not self._asistente(primera_vez=True):
                raiz.destroy()
                return
        elif not destino_configurado(self.config) or (
                (self.config.get("centro") or {}).get("recurso") and not self._usuario()):
            if not self._asistente(primera_vez=False):
                raiz.destroy()
                return
        self._crear_motor()
        self.trabajando = False
        self.ultimo_frenado = None
        self.cerrojo = Cerrojo()
        self._construir()
        self._ajustar_alto()
        raiz.deiconify()
        raiz.protocol("WM_DELETE_WINDOW", self.cerrar)
        self.guardia = sistema.GuardiaApagado(raiz, self.hay_algo_abierto, self.limpiar_todo, self.log)
        self.log("Guardia de apagado: " + ("activa" if self.guardia.ok else "no disponible (no es Windows)"))
        if tema.FALLO:
            self.log(f"Aspecto sencillo: el aspecto nuevo no se pudo pintar en este equipo ({tema.FALLO}). Todo lo demás "
                     "funciona igual. El detalle está en «error_aspecto.txt», en la carpeta de datos de la app.")
        self.refrescar_panel()
        # v2.7: ya NO se monta nada al abrir salvo que se pida expresamente (montar_al_abrir: true en config.json)
        if self.config.get("montar_al_abrir", False) and self.config.get("volumenes_veracrypt"):
            self.en_hilo(self.montar_volumenes)

    # ---------------- bóveda / asistente ----------------
    def _usuario(self):
        return (self.datos_boveda or {}).get("centro_usuario") or (self.config.get("centro") or {}).get("usuario") or ""

    def _crear_motor(self):
        self.motor = motor.Motor(self.config, self.maestra, registro=self.log,
                                 contrasena_centro=(self.datos_boveda or {}).get("centro_smb"),
                                 usuario_centro=self._usuario())

    def _asistente(self, primera_vez):
        a = asistente.Asistente(self.raiz, self.config, primera_vez=primera_vez,
                                usuario="" if primera_vez else self._usuario(),
                                contrasena="" if primera_vez else (self.datos_boveda or {}).get("centro_smb", ""))
        self.raiz.wait_window(a.v)
        r = a.resultado
        if not r:
            if getattr(a, "sin_cambios", False):
                return True  # «Terminar» sin tocar nada: todo sigue igual
            return False
        self.aplicar_asistente(r)
        return True

    def aplicar_asistente(self, r):
        """Guarda lo elegido en el asistente: destino en config.json; usuario y contraseña en la bóveda."""
        if r.get("maestra"):
            self.maestra = r["maestra"]
            boveda.crear(self.maestra)
            self.datos_boveda = boveda.abrir(self.maestra)
            if r.get("recordar", True):
                try:
                    automatico.recordar_maestra(self.maestra)
                except Exception:
                    pass
        self.config["centro"] = {"direcciones": r["direcciones"], "recurso": r["recurso"], "carpeta": r["carpeta"]}
        if r["que"] != "mantener":
            self.config["trabajos"] = asistente.trabajos_desde(r)
        self.config["hora_automatica"] = r.get("hora", "13:00")
        if r.get("periodo"):
            self.config["periodo_automatico"] = r["periodo"]   # v2.13: cada cuánto
        escribir_config(self.config)
        self.datos_boveda = dict(self.datos_boveda or {})
        self.datos_boveda["centro_usuario"] = r["usuario"]
        self.datos_boveda["centro_smb"] = r["contrasena"]
        boveda.guardar(self.maestra, self.datos_boveda)
        if r.get("maestra"):
            self.estrenar_carpeta_si_otra_clave()
        try:
            if r.get("automatica"):
                automatico.guardar_maestra(self.maestra)
                automatico.programar(r.get("hora", "13:00"), periodo=periodo.de_config(self.config))
            elif automatico.activa():
                automatico.olvidar_maestra()
                automatico.desprogramar()
        except Exception as e:
            messagebox.showwarning("Copia automática", f"No se pudo programar la copia automática:\n{e}", parent=self.raiz)
        if self.motor:
            self.motor.olvidar_clave()
            self._crear_motor()
            self.refrescar_panel()
            self._poner_cabecera()
            self.log("Configuración cambiada y guardada.")

    # ---------------- interfaz ----------------
    # v2.9: cabecera fija (logo, título, «Ver mis copias» y «Ajustes» SIEMPRE a la vista), cuerpo con desplazamiento
    # (acciones, estado, discos, más) y pie fijo (qué está haciendo, barra, «Parar», «Detalles»).
    def estrenar_carpeta_si_otra_clave(self, avisar=True):
        """v2.9: al estrenar contraseña de cifrado en este equipo (primera vez, Windows reinstalado o «No la recuerdo /
        empezar de cero»): si la carpeta elegida ya tiene copias que NO se abren con ella, no se mezclan ni se tocan;
        las nuevas van a una carpeta nueva al lado. Devuelve el texto de lo hecho ("" si no hizo falta)."""
        try:
            mot = motor.Motor(self.config, self.maestra, registro=lambda _l: None,
                              contrasena_centro=(self.datos_boveda or {}).get("centro_smb"),
                              usuario_centro=self._usuario())
        except Exception:
            return ""
        try:
            if not destino_con_otra_clave(mot):
                return ""
            texto = carpeta_nueva_al_lado(self.config, mot.dir_estado)
        finally:
            mot.olvidar_clave()
        if texto and avisar:
            messagebox.showinfo("Copias anteriores con otra contraseña",
                                "En la carpeta elegida ya había copias que no se abren con esta contraseña de cifrado. "
                                "No se tocan.\n\n" + texto, parent=self.raiz)
        return texto

    def _construir(self):
        raiz, px = self.raiz, tema.px
        tema.fondo_tk(raiz)
        cab = self.cabecera = ttk.Frame(raiz, style="Barra.TFrame", padding=(px(20), px(12), px(16), px(10)))
        cab.pack(fill="x")
        ttk.Label(cab, image=tema.logo(40)).pack(side="left", padx=(0, px(12)))
        self.b_ajustes = tema.boton(cab, "Ajustes", "ajustes", command=self.ajustes)
        self.b_ajustes.pack(side="right")
        self.b_ver = tema.boton(cab, "Ver mis copias", "carpeta_abierta", "Suave.TButton", command=self.ver_copias)
        self.b_ver.pack(side="right", padx=px(8))
        tema.boton(cab, "Actualizar", command=self.actualizar_app).pack(side="right")
        tit = ttk.Frame(cab)
        tit.pack(side="left", fill="x", expand=True)
        ttk.Label(tit, text="Copias de seguridad", style="Titulo.TLabel").pack(anchor="w")
        self.lbl_destino = ttk.Label(tit, text="", style="Sub.TLabel", wraplength=px(560), justify="left")
        self.lbl_destino.pack(anchor="w")
        tit.bind("<Configure>", lambda e: self.lbl_destino.config(wraplength=max(px(160), e.width - px(8))))
        self._poner_cabecera()
        ttk.Frame(raiz, style="Linea.TFrame", height=1).pack(fill="x")

        # --- pie fijo ---
        pie = self.pie = ttk.Frame(raiz, style="Barra.TFrame", padding=(px(20), px(8), px(16), px(8)))
        pie.pack(fill="x", side="bottom")
        ttk.Frame(raiz, style="Linea.TFrame", height=1).pack(fill="x", side="bottom")
        self.b_avanzado = tema.boton(pie, "Detalles", "lista", "Enlace.TButton", command=self.alternar_avanzado)
        self.b_avanzado.pack(side="right")
        self.b_parar = tema.boton(pie, "Parar copia", "parar", command=self.parar)
        self.b_parar.pack(side="right", padx=px(6))
        self.b_parar.state(["disabled"])
        self.b_quitar_lock = tema.boton(pie, "Quitar bloqueo", "parar", command=self.quitar_bloqueo)
        self.b_quitar_lock.pack(side="right", padx=px(6))
        # v2.10: panel de progreso GRANDE encima del pie mientras se copia: barra a
        # todo lo ancho y «45 % · 1,20 GB de 3,40 GB · 120 de 800 archivos · 12,0 MB/s · quedan 3 min».
        self.panel_prog = ttk.Frame(pie)
        self.barra = ttk.Progressbar(self.panel_prog, mode="indeterminate", maximum=1000)
        self.barra.pack(side="top", fill="x")
        self.lbl_prog = ttk.Label(self.panel_prog, text="", style="Negrita.TLabel", wraplength=px(900), justify="left")
        self.lbl_prog.pack(side="top", anchor="w", pady=(px(4), px(2)))
        self.parado_por_ti = False
        self.estado = ttk.Label(pie, text="Listo.", style="Sub.TLabel", wraplength=px(520), justify="left")
        self.estado.pack(side="left", fill="x", expand=True)
        def _ancho_pie(e):
            self.estado.config(wraplength=max(px(160), e.width - px(470)))
            self.lbl_prog.config(wraplength=max(px(200), e.width - px(40)))
        pie.bind("<Configure>", _ancho_pie)

        # --- cuerpo con desplazamiento ---
        self.cuerpo = tema.Desplazable(raiz, pagina=True, padding=(px(18), px(14), px(18), px(4)))
        self.cuerpo.pack(fill="both", expand=True)
        c = self.cuerpo.interior
        self.tarjeta_flujos = ttk.Frame(c, style="Tarjeta.TFrame", padding=(px(16), px(14)))
        self.tarjeta_flujos.pack(fill="x", pady=(0, px(10)))
        self.tarjeta_estado = ttk.Frame(c, style="Tarjeta.TFrame", padding=(px(16), px(12)))
        self.tarjeta_estado.pack(fill="x", pady=(0, px(10)))
        self.tarjeta_discos = ttk.Frame(c, style="Tarjeta.TFrame", padding=(px(16), px(12)))
        self.tarjeta_mas = ttk.Frame(c, style="Tarjeta.TFrame", padding=(px(16), px(12)))
        self.tarjeta_mas.pack(fill="x", pady=(0, px(10)))
        # «Más»: lo secundario, a la vista
        tema.etiqueta_icono(self.tarjeta_mas, "Más", "mas", "enlace", "Seccion.TLabel", 18).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(6)))
        self.b_copiar = tema.boton(self.tarjeta_mas, "Copiar todo ahora", "refrescar", command=self.ejecutar_todos)
        self.b_copiar.grid(row=1, column=0, sticky="we", pady=px(2))
        self.lbl_mas_1 = ttk.Label(self.tarjeta_mas, text="Todo lo que se copia al TrueNAS, de una vez (también «PC "
                                   "completo»). Es lo mismo que hace la copia automática.", style="Sub.TLabel",
                                   wraplength=px(600), justify="left")
        self.lbl_mas_1.grid(row=1, column=1, sticky="w", padx=(px(12), 0))
        self.b_locales = tema.boton(self.tarjeta_mas, "Copias locales…", "copias", command=self.copias_locales)
        self.b_locales.grid(row=2, column=0, sticky="we", pady=px(2))
        self.lbl_mas_2 = ttk.Label(self.tarjeta_mas, text="Entre discos, pen y carpetas, siempre con vista previa y sin "
                                   "borrar nada.", style="Sub.TLabel", wraplength=px(600), justify="left")
        self.lbl_mas_2.grid(row=2, column=1, sticky="w", padx=(px(12), 0))
        self.b_tareas = tema.boton(self.tarjeta_mas, "Tareas programadas…", "refrescar", command=self.tareas_programadas)
        self.b_tareas.grid(row=3, column=0, sticky="we", pady=px(2))
        self.lbl_mas_3 = ttk.Label(self.tarjeta_mas, text="Carpetas o Google Drive a uno o dos destinos, con horario o "
                                   "una detrás de otra.", style="Sub.TLabel", wraplength=px(600), justify="left")
        self.lbl_mas_3.grid(row=3, column=1, sticky="w", padx=(px(12), 0))
        self.tarjeta_mas.columnconfigure(1, weight=1)
        for lbl in (self.lbl_mas_1, self.lbl_mas_2, self.lbl_mas_3):
            lbl._ancho_propio = lambda a: a - px(36 + 32 + 12) - self.b_locales.winfo_reqwidth()
        self._crear_detalles()
        self._pintar_flujos()
        self._pintar_estado()
        self._pintar_discos()
        self.cuerpo.al_cambiar_ancho = self._al_cambiar_ancho
        if self.config.get("detalles_al_iniciar"):
            self.raiz.after(300, self.alternar_avanzado)

    def _al_cambiar_ancho(self, ancho):
        self._ancho_cuerpo = ancho
        tema.ajustar_textos(self.cuerpo.interior, ancho, margen=tema.px(36 + 32))

    def _ajustar_textos(self):
        ancho = getattr(self, "_ancho_cuerpo", None) or self.cuerpo.lienzo.winfo_width()
        if ancho and ancho > 50:
            tema.ajustar_textos(self.cuerpo.interior, ancho, margen=tema.px(36 + 32))

    def _ajustar_alto(self):
        """El alto de la ventana = lo que ocupa el contenido, sin pasar nunca de la pantalla (si no cabe, se desplaza)."""
        try:
            px = tema.px
            f = tema.factor(self.raiz)
            _x, _y, aw, _ah = tema.area_util(self.raiz)
            ancho = min(int(980 * f), aw - 16)
            # los textos se parten al ancho que va a tener el cuerpo: así el alto que se pide es el de verdad
            self._ancho_cuerpo = ancho
            tema.ajustar_textos(self.cuerpo.interior, ancho, margen=px(36 + 32))
            self.raiz.update_idletasks()
            alto = (self.cabecera.winfo_reqheight() + self.pie.winfo_reqheight() + 2 +
                    self.cuerpo.interior.winfo_reqheight() + px(6))
            tema.alto_segun_contenido(self.raiz, alto, ancho)
        except tk.TclError:
            pass

    # --- «Detalles»: lo técnico (trabajos, registro y botones avanzados), en su propia ventana ---
    def _crear_detalles(self):
        px = tema.px
        v = self.v_detalles = tk.Toplevel(self.raiz)
        v.withdraw()
        v.title("Copias de seguridad — Detalles")
        tema.fondo_tk(v)
        tema.ajustar_ventana(v, 960, 620, 640, 380)
        v.protocol("WM_DELETE_WINDOW", self.alternar_avanzado)
        self.avanzado = ttk.Frame(v, padding=(px(18), px(14), px(18), px(14)))
        self.avanzado.pack(fill="both", expand=True)
        ttk.Label(self.avanzado, text="Detalles", style="Titulo.TLabel").pack(anchor="w")
        ttk.Label(self.avanzado, text="Lo que se copia al TrueNAS, con su último resultado, y el registro de lo que va "
                  "haciendo el programa.", style="Sub.TLabel").pack(anchor="w", pady=(0, px(8)))
        botones = ttk.Frame(self.avanzado)
        botones.pack(fill="x", pady=(0, px(4)))
        botones2 = ttk.Frame(self.avanzado)
        botones2.pack(fill="x", pady=(0, px(6)))
        for fila_b, texto, orden in ((botones, "Copiar seleccionados", self.ejecutar_seleccionados),
                                     (botones, "Continuar copia detenida…", self.forzar),
                                     (botones, "Restaurar por fecha…", self.restaurar),
                                     (botones2, "Montar volúmenes", lambda: self.en_hilo(self.montar_volumenes)),
                                     (botones2, "Editar configuración", self.abrir_config)):
            ttk.Button(fila_b, text=texto, style="Mini.TButton", command=orden).pack(side="left", padx=(0, px(4)))
        self.var_completo = tk.BooleanVar(value=self.config.get("modo", "sencillo") == "completo")
        self.var_detalles = tk.BooleanVar(value=bool(self.config.get("detalles_al_iniciar")))
        fila2 = ttk.Frame(self.avanzado)
        fila2.pack(fill="x", pady=(0, px(6)))
        self.var_no_saturar = tk.BooleanVar(value=bool(self.config.get("no_saturar")))
        self.var_pct = tk.IntVar(value=int(self.config.get("no_saturar_porcentaje", 70)))
        ttk.Checkbutton(fila2, text="No saturar mi conexión: usar como mucho el", variable=self.var_no_saturar,
                        command=self._guardar_no_saturar).pack(side="left")
        ttk.Spinbox(fila2, from_=10, to=100, increment=10, width=4, textvariable=self.var_pct,
                    command=self._guardar_no_saturar).pack(side="left", padx=px(4))
        ttk.Label(fila2, text="%").pack(side="left")
        ttk.Checkbutton(botones2, text="Abrir «Detalles» al iniciar", variable=self.var_detalles,
                        command=self._guardar_detalles).pack(side="right")
        cols = ("tipo", "origen", "ultima", "resultado")
        self.tabla = ttk.Treeview(self.avanzado, columns=cols, height=3, selectmode="extended")
        self.tabla.heading("#0", text="Qué se copia")
        for c, t, w in zip(cols, ("Tipo", "Origen", "Última copia", "Resultado"), (90, 300, 140, 240)):
            self.tabla.heading(c, text=t)
            self.tabla.column(c, width=px(w))
        self.tabla.column("#0", width=px(170))
        self.tabla.tag_configure("viejo", background=tema.C["mal_fondo"])
        self.tabla.tag_configure("ok", background=tema.C["bien_fondo"])
        self.tabla.pack(fill="both", expand=True)
        # v2.11: poder leer el registro aunque corra mucho y sacarlo a un archivo
        fila_reg = ttk.Frame(self.avanzado)
        fila_reg.pack(fill="x", pady=(px(8), 0))
        ttk.Label(fila_reg, text="Registro", style="Sub.TLabel").pack(side="left")
        self.var_pausa_reg = tk.BooleanVar(value=False)
        ttk.Checkbutton(fila_reg, text="Pausar (no seguir las líneas nuevas)", variable=self.var_pausa_reg,
                        command=self._pausa_registro).pack(side="left", padx=(px(12), 0))
        ttk.Button(fila_reg, text="Ir al final", style="Mini.TButton",
                   command=self._registro_al_final).pack(side="left", padx=(px(6), 0))
        ttk.Button(fila_reg, text="Guardar registro…", style="Mini.TButton",
                   command=self.guardar_registro).pack(side="right")
        marco = ttk.Frame(self.avanzado)
        marco.pack(fill="both", expand=True, pady=(px(4), 0))
        self.texto = tk.Text(marco, height=4, width=40, wrap="none", font=("Consolas", 9))
        tema.fondo_tk(self.texto)
        sb = ttk.Scrollbar(marco, orient="vertical", command=self.texto.yview)
        self.texto.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.texto.pack(side="left", fill="both", expand=True)
        self._avanzado_visible = False

    def _pausa_registro(self):
        if not self.var_pausa_reg.get():
            self._registro_al_final()

    def _registro_al_final(self):
        try:
            self.var_pausa_reg.set(False)
            self.texto.see("end")
        except (tk.TclError, AttributeError):
            pass

    def guardar_registro(self):
        """v2.11: guarda en un .txt todo el registro de las copias (el histórico completo de registro.txt)."""
        from tkinter import filedialog, messagebox
        origen = os.path.join(self.motor.dir_estado, "registro.txt")
        nombre = "Registro copias de seguridad " + datetime.datetime.now().strftime("%Y-%m-%d %H%M") + ".txt"
        escritorio = os.path.join(os.path.expanduser("~"), "Desktop")
        destino = filedialog.asksaveasfilename(parent=self.v_detalles, title="Guardar el registro de las copias",
                                               initialdir=escritorio if os.path.isdir(escritorio) else None,
                                               initialfile=nombre, defaultextension=".txt",
                                               filetypes=[("Texto", "*.txt"), ("Todos", "*.*")])
        if not destino:
            return
        try:
            if os.path.isfile(origen):
                with open(origen, "rb") as fo, open(destino, "wb") as fd:
                    fd.write(fo.read())
            else:  # sin archivo todavía: lo que se ve en la ventana
                with open(destino, "w", encoding="utf-8") as fd:
                    fd.write(self.texto.get("1.0", "end-1c"))
            self.log(f"Registro guardado en {destino}")
            messagebox.showinfo("Registro guardado", f"Guardado en:\n{destino}", parent=self.v_detalles)
        except Exception as e:
            messagebox.showerror("No se pudo guardar", str(e), parent=self.v_detalles)

    def _guardar_detalles(self):
        self.config["detalles_al_iniciar"] = bool(self.var_detalles.get())
        escribir_config(self.config)

    def _poner_cabecera(self):
        if not hasattr(self, "lbl_destino"):
            return
        c = self.config.get("centro") or {}
        if c.get("recurso"):
            dest = f"{c['recurso']}" + (f"\\{c['carpeta']}".replace("/", "\\") if c.get("carpeta") else "")
            dirs = " / ".join(c.get("direcciones", []))
            txt = f"TrueNAS {dirs}   ·   usuario «{self._usuario()}»   ·   destino {dest}"
        else:
            txt = f"Destino de las copias: {' | '.join(c.get('rutas', []))}"
        self.lbl_destino.config(text=txt)

    def alternar_avanzado(self):
        """Abre o cierra la ventana «Detalles» (antes era un panel dentro del inicio, que lo alargaba)."""
        if getattr(self, "_avanzado_visible", False):
            self.v_detalles.withdraw()
            self._avanzado_visible = False
        else:
            self.v_detalles.deiconify()
            self.v_detalles.lift()
            self._avanzado_visible = True

    def resumen_estado(self):
        """(texto, tipo) del estado general para la tarjeta del inicio. tipo: bien / aviso / mal."""
        est = self.motor.leer_estado() if self.motor else {}
        dias_aviso = dias_aviso_config(self.config)
        nombres = []
        for t in self.config.get("trabajos", []):
            if not t.get("activo", True):
                continue
            if t.get("tipo") == "pc_completo":
                nombres += [x["nombre"] for x in motor.expandir_pc_completo(t)]
            else:
                nombres.append(t["nombre"])
        datos = [est[n] for n in nombres if n in est]
        if not nombres:
            return "No hay nada que copiar: elige qué copiar en Ajustes › Cambiar configuración.", "aviso"
        if not datos:
            return "Todavía no se ha hecho ninguna copia. Pulsa «Copia de seguridad».", "aviso"
        malos = [n for n in nombres if n in est and not est[n].get("ok")]
        fechas = [datetime.datetime.fromisoformat(d["fecha"]) for d in datos if d.get("fecha")]
        ultima = max(fechas) if fechas else None
        hoy = datetime.date.today()
        if ultima:
            if ultima.date() == hoy:
                cuando = f"hoy a las {ultima:%H:%M}"
            elif ultima.date() == hoy - datetime.timedelta(days=1):
                cuando = f"ayer a las {ultima:%H:%M}"
            else:
                cuando = f"el {ultima:%d-%m-%Y} a las {ultima:%H:%M}"
        else:
            cuando = "?"
        if malos:
            return f"✗  La última copia ({cuando}) tuvo problemas en: {', '.join(malos)}. Mira «Detalles».", "mal"
        faltan = [n for n in nombres if n not in est]
        dias_sin = dias_sin_copia_completa(self.config, est)
        if dias_sin is not None and dias_sin >= dias_aviso:
            return (f"✗  Copia atrasada: {dias_sin} días sin una copia completa y verificada (aviso a los {dias_aviso}). "
                    "Pulsa «Copia de seguridad».", "mal")
        if faltan:
            return f"✓  Última copia {cuando}. Aún sin copiar: {', '.join(faltan)}.", "aviso"
        verif = all(d.get("verificado") for d in datos if d.get("tipo") != "replica_cifrada")
        return f"✓  Última copia {cuando}: todo bien" + (" y comprobado." if verif else "."), "bien"

    def _poner_resumen(self):
        """Renglón «TrueNAS» y renglón «Copia automática» del bloque de Estado."""
        if not hasattr(self, "lbl_resumen") or not self.lbl_resumen.winfo_exists():
            return
        texto, tipo = self.resumen_estado()
        self._renglon(self.lbl_resumen, "TrueNAS  ·  " + texto.lstrip("✓✗⚠ ").strip(), tipo, "servidor")
        if automatico.activa():
            p = periodo.de_config(self.config)
            prox = periodo.texto_proxima(p)
            auto = (f"Copia automática  ·  {periodo.texto(p)}" + (f"  ·  próxima: {prox}" if prox else "") +
                    " (o al encender el equipo si estaba apagado).")
        else:
            auto = "Copia automática  ·  desactivada (se activa en Ajustes › Cambiar configuración)."
        self._renglon(self.lbl_auto, auto, "gris", "reloj")

    def _renglon(self, lbl, texto, tipo, icono_gris="info"):
        """Pinta un renglón de estado: icono y color según vaya (bien / aviso / mal / gris)."""
        estilo = {"bien": "Renglon.Bien.TLabel", "aviso": "Renglon.Aviso.TLabel", "mal": "Renglon.Mal.TLabel"}.get(
            tipo, "Renglon.Gris.TLabel")
        lbl.config(text="  " + texto, style=estilo, compound="left")
        tema.poner_icono(lbl, {"bien": "bien", "aviso": "aviso", "mal": "mal"}.get(tipo, icono_gris), 17,
                         tipo if tipo in ("bien", "aviso", "mal") else "gris")

    def aplicar_tema(self):
        """Vuelve a pintar la app con el aspecto elegido en Ajustes (claro / oscuro / como Windows)."""
        tema.aplicar(self.raiz, {"claro": False, "oscuro": True}.get(self.config.get("tema", "auto")))
        tema.retintar()
        for w in (self.raiz, self.v_detalles, self.texto):
            tema.fondo_tk(w)
        self.cuerpo.color()
        try:
            self.tabla.tag_configure("viejo", background=tema.C["mal_fondo"])
            self.tabla.tag_configure("ok", background=tema.C["bien_fondo"])
        except Exception:
            pass
        self._pintar_discos()
        self.refrescar_panel()

    def _guardar_modo(self):
        self.config["modo"] = "completo" if self.var_completo.get() else "sencillo"
        escribir_config(self.config)

    def log(self, linea):
        sello = datetime.datetime.now().strftime("%H:%M:%S")

        def poner():
            try:
                # Solo se va al final si el usuario NO ha subido a leer y no ha marcado «Pausar»
                al_final = self.texto.yview()[1] >= 0.999
                self.texto.insert("end", f"{sello} {linea}\n")
                pausado = bool(getattr(self, "var_pausa_reg", None) and self.var_pausa_reg.get())
                if al_final and not pausado:
                    self.texto.see("end")
                    # no dejar crecer sin fin la ventana (el archivo registro.txt lo guarda todo)
                    n = int(self.texto.index("end-1c").split(".")[0])
                    if n > 20000:
                        self.texto.delete("1.0", f"{n - 15000}.0")
            except (tk.TclError, AttributeError):
                pass
        try:
            self.raiz.after(0, poner)
        except Exception:
            print(linea)
        try:
            with open(os.path.join(self.motor.dir_estado, "registro.txt"), "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.date.today()} {sello} {linea}\n")
        except Exception:
            pass

    def refrescar_panel(self):
        est = self.motor.leer_estado()
        dias_aviso = dias_aviso_config(self.config)
        viejos = []
        self.tabla.delete(*self.tabla.get_children())
        for t in self.config.get("trabajos", []):
            e = est.get(t["nombre"], {})
            fecha = e.get("fecha", "")
            res = ("OK" + (" · verificado" if e.get("verificado") else "")) if e.get("ok") else e.get("error", "Todavía no se ha copiado")
            tag = "ok" if e.get("ok") else ""
            if fecha:
                dias = (datetime.datetime.now() - datetime.datetime.fromisoformat(fecha)).days
                if dias > dias_aviso:
                    tag = "viejo"
                    viejos.append(t["nombre"])
            elif t.get("activo", True):
                tag = "viejo"
            tipo = {"pc_completo": "Todo el PC", "sincronizar": "Sincronizar", "replica_cifrada": "Réplica"}.get(t.get("tipo"), "Copia")
            origen = t.get("origen") or t.get("destino") or ("Tu usuario y demás discos" if t.get("tipo") == "pc_completo" else "")
            self.tabla.insert("", "end", iid=t["nombre"], text=t["nombre"],
                              values=(tipo, origen, fecha.replace("T", " "), res), tags=(tag,))
        avisar_si_atrasada(self.config, est)
        self._poner_resumen()

    def _progreso(self, p):
        """v2.3: pinta la barra con el % real y el texto «X de Y» desde el hilo de la copia."""
        self.raiz.after(0, lambda: self._pintar_progreso(p))

    def _pintar_progreso(self, p):
        texto = texto_progreso(p)
        if p["total_bytes"] or p["total_archivos"]:
            if str(self.barra.cget("mode")) != "determinate":
                self.barra.stop()
                self.barra.config(mode="determinate")
            self.barra.config(value=milesimas(p))
        self.lbl_prog.config(text=texto)

    def _guardar_no_saturar(self):
        self.config["no_saturar"] = bool(self.var_no_saturar.get())
        self.config["no_saturar_porcentaje"] = int(self.var_pct.get())
        escribir_config(self.config)

    # ---------------- v2.2: Ajustes y Ver mis copias ----------------
    def guardar_automatica(self, activa, p=None):
        """v2.13: activar / cambiar / quitar la copia automática desde Ajustes (sin pasar por el asistente).
        Devuelve "" si fue bien o el texto del problema."""
        try:
            if activa:
                p = periodo.normalizar(p or periodo.de_config(self.config))
                automatico.guardar_maestra(self.maestra)
                automatico.programar(p["hora"], periodo=p)
                self.config["periodo_automatico"] = p
                self.config["hora_automatica"] = p["hora"]
                escribir_config(self.config)
                self.log(f"Copia automática: {periodo.texto(p)} (próxima: {periodo.texto_proxima(p)}).")
            else:
                automatico.olvidar_maestra()
                automatico.desprogramar()
                self.log("Copia automática desactivada.")
        except Exception as e:
            return f"No se pudo programar la copia automática: {e}"
        finally:
            try:
                self._poner_resumen()
            except Exception:
                pass
        return ""

    def ajustes(self):
        import ventanas
        self.ventana_ajustes = ventanas.Ajustes(self)
        return self.ventana_ajustes

    def ver_copias(self):
        import ventanas
        if not self.datos_boveda or not self.maestra:
            messagebox.showerror("Ver mis copias", "Programa bloqueado: vuelve a abrirlo.", parent=self.raiz)
            return None
        self.ventana_copias = ventanas.VerCopias(self)
        return self.ventana_copias

    def navegador_nuevo(self):
        c = self.config.get("centro") or {}
        dirs = c.get("direcciones") or [conexion.limpiar_direccion(r) for r in c.get("rutas", [])]
        return navegador.Navegador(dirs, self._usuario(), (self.datos_boveda or {}).get("centro_smb", ""), self.maestra)

    def usuario_truenas(self):
        return self.ajustes()

    def guardar_config(self):
        escribir_config(self.config)

    def guardar_usuario_truenas(self, u, c):
        """Guarda usuario y contraseña del TrueNAS en la bóveda (los comprueba antes quien llama)."""
        self.datos_boveda = dict(self.datos_boveda or {})
        self.datos_boveda["centro_usuario"] = u.strip()
        self.datos_boveda["centro_smb"] = c
        boveda.guardar(self.maestra, self.datos_boveda)
        self.motor.olvidar_clave()
        self._crear_motor()
        self._poner_cabecera()
        self.log(f"Usuario del TrueNAS cambiado a «{u.strip()}» (guardado cifrado en la bóveda).")

    def abrir_config(self):
        messagebox.showinfo("Configuración", "Se abre config.json en el Bloc de notas.\n"
                            "Guarda, cierra el programa y vuelve a abrirlo para aplicar los cambios.", parent=self.raiz)
        subprocess.Popen(["notepad", RUTA_CONFIG])

    def en_hilo(self, funcion, *args):
        if self.trabajando:
            messagebox.showwarning("Ocupado", "Ya hay algo en marcha. Espera o pulsa «Parar».", parent=self.raiz)
            return

        def fin():
            self.estado.config(text="Parada por ti: la copia quedó INCOMPLETA (lo copiado hasta ahí queda bien)."
                               if self.parado_por_ti else "Listo.")
            self.barra.stop()
            self.panel_prog.pack_forget()
            self.b_copiar.state(["!disabled"])
            self.b_parar.state(["disabled"])

        def envoltura():
            self.trabajando = True
            try:
                funcion(*args)
            except Exception as e:
                self.log(f"ERROR: {e}")
            finally:
                self.trabajando = False
                self.raiz.after(0, self.refrescar_panel)
                self.raiz.after(0, fin)
        self.parado_por_ti = False
        self.barra.config(mode="indeterminate", value=0)
        self.lbl_prog.config(text="Preparando (contando lo que hay que copiar)…")
        self.panel_prog.pack(side="top", fill="x", pady=(0, tema.px(6)), before=self.b_avanzado)
        self.barra.start(12)
        if getattr(self, "motor", None) is not None:
            self.motor.progreso = self._progreso
        self.b_copiar.state(["disabled"])
        self.b_parar.state(["!disabled"])
        threading.Thread(target=envoltura, daemon=True).start()

    # ---------------- VeraCrypt ----------------
    # v2.7: «Solo montar» / «Desmontar» por volumen, «Desmontar todas» SIN forzar.
    def clave_veracrypt(self):
        """La contraseña de VeraCrypt guardada, o None (entonces se pide UNA vez por flujo).
        v2.9: se guarda en el TrueNAS, cifrada con una llave que se queda
        en este PC (llavero.py). Se lee una vez por sesión y vive solo en memoria. Si este PC aún la tiene de la forma
        antigua (v2.7/v2.8, en el propio PC), se usa y se pasa al TrueNAS en cuanto haya conexión."""
        import llavero
        if self._clave_vc:
            return self._clave_vc
        if llavero.hay_llave() and self.motor is not None:
            try:
                self._estado_rapido("Leyendo la contraseña de VeraCrypt del TrueNAS…")
                self._clave_vc = llavero.leer(self.motor)
                self.log("Contraseña de VeraCrypt leída del TrueNAS (cifrada con la llave de este PC).")
                return self._clave_vc
            except llavero.SinConexion as e:
                self.log(f"No llego al TrueNAS para leer la contraseña de VeraCrypt ({e}): se pedirá a mano.")
            except Exception as e:
                self.log(f"No pude leer la contraseña de VeraCrypt del TrueNAS ({e}): se pedirá a mano.")
            finally:
                self._estado_rapido(None)
            return None
        try:
            vieja = automatico.leer_veracrypt()
        except Exception:
            vieja = None
        if vieja:
            self._clave_vc = vieja
            self._migrar_clave_vc(vieja)
        return vieja

    def _estado_rapido(self, texto):
        """Texto del pie mientras se hace algo corto en el hilo de la interfaz (y se vuelve a poner el de antes)."""
        try:
            if texto is None:
                if getattr(self, "_estado_previo", None) is not None:
                    self.estado.config(text=self._estado_previo)
                    self._estado_previo = None
            else:
                self._estado_previo = self.estado.cget("text")
                self.estado.config(text=texto)
            self.raiz.update_idletasks()
        except Exception:
            pass

    def _migrar_clave_vc(self, clave):
        """Pasa la contraseña de VeraCrypt guardada en el PC (v2.7/v2.8) al TrueNAS, en otro hilo y sin molestar: si
        no hay conexión, se queda como estaba y se reintenta la próxima vez."""
        if getattr(self, "_migrando_vc", False) or self.motor is None:
            return
        self._migrando_vc = True

        def h():
            import llavero
            try:
                llavero.guardar(self.motor, clave)
                if llavero.leer(self.motor) == clave:
                    automatico.olvidar_veracrypt()
                    self.log("Contraseña de VeraCrypt pasada al TrueNAS (cifrada con una llave de este PC) y quitada "
                             "del PC.")
            except Exception as e:
                self.log(f"La contraseña de VeraCrypt sigue guardada en el PC como antes (no pude pasarla al TrueNAS: {e}).")
            finally:
                self._migrando_vc = False
        threading.Thread(target=h, daemon=True).start()

    def clave_vc_guardada(self):
        """'truenas' (v2.9), 'pc' (forma antigua, pendiente de pasar al TrueNAS) o ''."""
        import llavero
        if llavero.hay_llave():
            return "truenas"
        try:
            return "pc" if automatico.veracrypt_guardada() else ""
        except Exception:
            return ""

    def guardar_clave_vc(self, clave):
        """Guarda la contraseña de VeraCrypt en el TrueNAS (cifrada con la llave de este PC). Lanza error si no se puede."""
        import llavero
        llavero.guardar(self.motor, clave)
        if llavero.leer(self.motor) != clave:
            raise RuntimeError("al releerla del TrueNAS no coincide")
        self._clave_vc = clave
        try:
            automatico.olvidar_veracrypt()
        except Exception:
            pass
        self.log("Contraseña de VeraCrypt guardada en el TrueNAS (cifrada con la llave de este PC).")

    def borrar_clave_vc(self):
        """Olvida la contraseña de VeraCrypt: archivo del TrueNAS, llave del PC y la forma antigua. Devuelve avisos."""
        import llavero
        avisos = []
        self._clave_vc = None
        try:
            automatico.olvidar_veracrypt()
        except Exception as e:
            avisos.append(str(e))
        if llavero.hay_llave():
            avisos += llavero.borrar(self.motor)
        self.log("Contraseña de VeraCrypt olvidada." + (" " + " ".join(avisos) if avisos else ""))
        return avisos

    def quitar_bloqueo(self):
        """v2.15: quita en_marcha.lock cuando no hay ninguna copia real en marcha en esta ventana."""
        if getattr(self, "hilo_activo", None) and self.hilo_activo.is_alive() or self.cerrojo.tengo:
            messagebox.showinfo("Quitar bloqueo", "Esta ventana está copiando ahora mismo: usa «Parar copia».", parent=self.raiz)
            return
        if not os.path.exists(self.cerrojo.ruta):
            messagebox.showinfo("Quitar bloqueo", "No hay ningún bloqueo: ya puedes copiar.", parent=self.raiz)
            return
        txt = self.cerrojo.quien()
        if not messagebox.askyesno("Quitar bloqueo", f"Hay un bloqueo de copia: {txt}.\n\n¿Quitarlo? Hazlo solo si NO hay ninguna copia en marcha. "
                                   "Una copia a medias se podrá reanudar al copiar de nuevo.", parent=self.raiz, default="no"):
            return
        ok = self.cerrojo.quitar()
        self.log("Bloqueo quitado a mano." if ok else "No se pudo quitar el bloqueo.")

    def avisar(self, titulo, texto, malo=False):
        """Aviso en el hilo de la interfaz (las pruebas lo sustituyen)."""
        f = messagebox.showwarning if malo else messagebox.showinfo
        self.raiz.after(0, lambda: f(titulo, texto, parent=self.raiz))

    def solo_montar(self, nombre):
        v = locales.volumen(self.config, nombre)
        if not v:
            return False
        L = v["letra"]
        if veracrypt.montado(L):
            self.log(f"{L}: ya estaba montado.")
            return True
        origen = locales.origen_para_montar(v)  # v2.8: partición con huella → dónde está hoy
        if origen is None:
            self.avisar(f"Montar {L}:", f"«{nombre}» no aparece en este PC (¿disco o pen sin enchufar?). "
                        "Ajustes › Volúmenes › «Buscar volúmenes VeraCrypt».", True)
            return False
        ok, motivo = veracrypt.montar(origen, L, self.clave_veracrypt(), solo_lectura=False, registro=self.log)
        self.log(f"{nombre}: {motivo}")
        if ok:
            self.montados[L] = "usuario"
        else:
            self.avisar(f"Montar {L}:", motivo, True)
        self.refrescar_discos()
        return ok

    def desmontar_vol(self, nombre):
        v = locales.volumen(self.config, nombre)
        if not v:
            return False
        ok, motivo = veracrypt.desmontar(v["letra"], registro=self.log)
        self.log(motivo)
        if ok:
            self.montados.pop(v["letra"], None)
        else:
            self.avisar(f"Desmontar {v['letra']}:", motivo, True)
        self.refrescar_discos()
        return ok

    def desmontar_todas(self):
        """Desmonta TODOS los volúmenes de la lista que estén montados (también los que montaste tú), sin forzar."""
        malos = []
        for v in locales.volumenes(self.config):
            if veracrypt.montado(v["letra"]):
                ok, motivo = veracrypt.desmontar(v["letra"], registro=self.log)
                self.log(motivo)
                if ok:
                    self.montados.pop(v["letra"], None)
                else:
                    malos.append(motivo)
        if malos:
            self.avisar("Desmontar todas", "\n\n".join(malos), True)
        self.refrescar_discos()
        return not malos

    def montar_volumenes(self):
        for v in locales.volumenes(self.config):
            if v.get("origen"):
                self.solo_montar(v["nombre"])

    def desmontar_volumenes(self, tambien_usuario=True):
        """Al cerrar o al apagar Windows: desmonta lo que montó la app (sin forzar)."""
        for L, quien in list(self.montados.items()):
            if quien == "usuario" and not tambien_usuario:
                continue
            ok, motivo = veracrypt.desmontar(L, registro=self.log)
            self.log(motivo)
            if ok:
                self.montados.pop(L, None)

    def hay_algo_abierto(self):
        import unidad
        return bool(self.montados) or self.trabajando or bool(unidad.montadas())

    # ---- v2.7: estado de las copias locales y tarjeta del inicio ----
    def estado_locales(self):
        import espejo
        return espejo.leer_estado(locales.ruta_estado(self.motor.dir_estado if self.motor else boveda.carpeta_datos()))

    def guardar_estado_locales(self, est):
        import espejo
        espejo.guardar_estado(locales.ruta_estado(self.motor.dir_estado if self.motor else boveda.carpeta_datos()), est)

    def refrescar_discos(self):
        try:
            self.raiz.after(0, self._pintar_discos)
        except Exception:
            pass

    def _pintar_discos(self):
        """Repinta lo que cambia en el inicio: los dos botones, el bloque de estado y los discos cifrados."""
        for pintar in (self._pintar_flujos, self._pintar_estado):
            try:
                pintar()
            except Exception as e:
                self.log(f"No pude pintar el inicio: {e}")
        t = getattr(self, "tarjeta_discos", None)
        if t is None:
            return
        px = tema.px
        for w in t.winfo_children():
            w.destroy()
        vols = locales.volumenes(self.config)
        self.botones_vol = {}
        if not vols:
            t.pack_forget()
            self._ajustar_textos()
            return
        if not t.winfo_manager():
            t.pack(fill="x", pady=(0, px(10)), before=self.tarjeta_mas)
        cab = ttk.Frame(t)
        cab.pack(fill="x", pady=(0, px(4)))
        tema.etiqueta_icono(cab, "Discos cifrados", "candado", "enlace", "Seccion.TLabel", 18).pack(side="left")
        ttk.Button(cab, text="Desmontar todas", style="Mini.TButton",
                   command=lambda: self.en_hilo(self.desmontar_todas)).pack(side="right")
        for v in vols:
            L = v["letra"]
            fila = ttk.Frame(t)
            fila.pack(fill="x", pady=(px(3), 0))
            esta = veracrypt.montado(L)
            if esta:
                quien = self.montados.get(L)
                est = "montado" + {"usuario": " (con «Solo montar»)", "copia": " para una copia"}.get(quien, " (fuera de la app)")
            elif not v.get("origen"):
                est = "sin configurar (Ajustes › Volúmenes)"
            elif veracrypt.origen_presente(v["origen"]) is False:
                est = "no conectado"
            else:
                est = "sin montar"
            bd = ttk.Button(fila, text=f"Desmontar {L}:", style="Mini.TButton",
                            command=lambda n=v["nombre"]: self.en_hilo(self.desmontar_vol, n))
            bd.pack(side="right")
            bm = ttk.Button(fila, text=f"Solo montar {L}:", style="MiniSuave.TButton",
                            command=lambda n=v["nombre"]: self.en_hilo(self.solo_montar, n))
            bm.pack(side="right", padx=px(4))
            papel = locales.NOMBRE_PAPEL.get(v.get("papel", ""), "").split(" (")[0]
            if papel.lower() == v["nombre"].lower():
                papel = ""
            lbl = tema.etiqueta_icono(fila, f"{L}:  {v['nombre']}" + (f"  ·  {papel.lower()}" if papel else "") + f"  —  {est}",
                                      "candado_abierto" if esta else "candado", "bien" if esta else "gris", "TLabel", 16,
                                      wraplength=px(520), justify="left")
            lbl._ancho_propio = lambda a, bm=bm, bd=bd: a - px(36 + 32 + 44) - bm.winfo_reqwidth() - bd.winfo_reqwidth()
            lbl.pack(side="left", fill="x", expand=True)
            if esta:
                bm.state(["disabled"])
            else:
                bd.state(["disabled"])
            self.botones_vol[v["nombre"]] = (bm, bd, est)
        self._ajustar_textos()

    # --- v2.9: UN solo bloque de estado ---
    def _pintar_estado(self):
        t = getattr(self, "tarjeta_estado", None)
        if t is None:
            return
        px = tema.px
        for w in t.winfo_children():
            w.destroy()
        tema.etiqueta_icono(t, "Estado", "escudo", "enlace", "Seccion.TLabel", 18).pack(anchor="w", pady=(0, px(4)))
        ancho_renglon = lambda a: a - px(36 + 32 + 24 + 30)
        self.lbl_resumen = ttk.Label(t, text="", wraplength=px(820), justify="left")
        self.lbl_resumen._ancho_propio = ancho_renglon
        self.lbl_resumen.pack(fill="x", pady=(px(1), px(1)))
        self.letreros = {}
        self.lbl_disco_t, self.tipo_disco_t = None, None
        try:
            lineas = locales.letreros_inicio(self.config, self.estado_locales(),
                                             self.motor.leer_estado() if self.motor else None)
        except Exception as e:
            lineas = [("error", f"No pude leer el estado: {e}", "aviso")]
        hay_vc = bool(locales.volumenes(self.config))
        for clave, texto, tipo in lineas:
            self.letreros[clave] = (texto, tipo)
            if clave == "truenas":
                continue  # lo cuenta el renglón «TrueNAS» (que además sabe si la copia está atrasada o falló)
            if clave in ("disco", "pen") and not hay_vc and tipo == "gris":
                continue  # sin volúmenes VeraCrypt no se habla de disco de respaldo ni de pen
            lbl = ttk.Label(t, text="", wraplength=px(820), justify="left")
            lbl._ancho_propio = ancho_renglon
            self._renglon(lbl, locales.texto_renglon(clave, texto), tipo, {"disco": "disco", "pen": "pen"}.get(clave, "info"))
            lbl.pack(fill="x", pady=(px(1), px(1)))
            if clave == "disco":
                self.lbl_disco_t, self.tipo_disco_t = lbl, tipo
        self.lbl_auto = ttk.Label(t, text="", wraplength=px(820), justify="left")
        self.lbl_auto._ancho_propio = ancho_renglon
        self.lbl_auto.pack(fill="x", pady=(px(1), 0))
        self._poner_resumen()
        # volúmenes elegidos que ahora no aparecen
        self.ausentes = []
        try:
            self.ausentes = locales.avisos_ausentes(self.config)
        except Exception:
            pass
        if self.ausentes:
            fila = ttk.Frame(t)
            fila.pack(fill="x", pady=(px(6), 0))
            ttk.Button(fila, text="Buscar volúmenes…", style="Mini.TButton",
                       command=lambda: self.buscar_volumenes(self.ausentes[0][0])).pack(side="right", padx=(px(8), 0))
            lbl = tema.etiqueta_icono(fila, "\n  ".join(x for _, x in self.ausentes), "aviso", "aviso", "TLabel", 16,
                                      wraplength=px(640), justify="left")
            lbl._ancho_propio = lambda a: a - px(36 + 32 + 24 + 190)
            lbl.pack(side="left", fill="x", expand=True)
        # disco con letra que Windows no sabe leer (peligro de «Debe formatear»)
        try:
            sin = veracrypt.discos_sin_formato()
        except Exception:
            sin = []
        self.lbl_peligro = None
        if sin:
            self.lbl_peligro = ttk.Label(t, text=veracrypt.aviso_sin_formato(sin), style="Letrero.Mal.TLabel",
                                         wraplength=px(820), justify="left")
            self.lbl_peligro._ancho_propio = lambda a: a - px(36 + 32 + 30)
            self.lbl_peligro.pack(fill="x", pady=(px(6), 0))
        self._ajustar_textos()

    # ---------------- v2.8: los dos flujos de UN BOTÓN ----------------
    def _pintar_flujos(self):
        t = getattr(self, "tarjeta_flujos", None)
        if t is None:
            return
        px = tema.px
        for w in t.winfo_children():
            w.destroy()
        t.columnconfigure(0, weight=1, uniform="f")
        t.columnconfigure(1, weight=1, uniform="f")
        self.b_seguridad = tema.boton(t, "Copia de seguridad", "nube", "EnormeAcento.TButton", command=self.copia_seguridad)
        self.b_seguridad.grid(row=0, column=0, sticky="we", padx=(0, px(6)))
        self.b_pen = tema.boton(t, "Sincronizar pen", "sincronizar", "EnormeSuave.TButton", command=self.sincronizar_pen)
        self.b_pen.grid(row=0, column=1, sticky="we", padx=(px(6), 0))
        hay_pen = bool(locales.trabajo_pen(self.config))
        if not hay_pen:
            self.b_pen.state(["disabled"])
        hay_vc = bool(locales.volumen_papel(self.config, "origen"))
        mitad = lambda a: (a - px(36 + 32 + 12)) // 2 - px(8)
        for col, texto in ((0, "Monta lo cifrado, copia al TrueNAS o al disco de respaldo, comprueba y desmonta."
                            if hay_vc else "Copia al TrueNAS lo que elegiste, cifrado, y lo comprueba."),
                           (1, "Monta el PC y el pen, enseña qué va en cada sentido, sincroniza y desmonta."
                            if hay_pen else "Para usarlo, elige el pen en Ajustes › Volúmenes.")):
            lbl = ttk.Label(t, text=texto, style="Sub.TLabel", wraplength=px(400), justify="left")
            lbl._ancho_propio = mitad
            lbl.grid(row=1, column=col, sticky="nw", pady=(px(6), 0), padx=((0, px(6)) if col == 0 else (px(8), 0)))

    def buscar_volumenes(self, papel=None):
        """Abre «Buscar volúmenes VeraCrypt» para un papel (el que no aparece)."""
        import ventanas_locales
        self.ventana_elegir = ventanas_locales.ElegirVolumen(
            self, lambda d: ventanas_locales.guardar_volumen_elegido(self, d), papel=papel,
            vol=locales.volumen_papel(self.config, papel) if papel else None)
        return self.ventana_elegir

    def pedir_clave_veracrypt(self):
        """La pide UNA vez (para todos los volúmenes de este flujo). None = cancelado."""
        return tema.dialogo_clave(
            self.raiz, "Contraseña de VeraCrypt",
            "Es la de tus discos cifrados con VeraCrypt (la misma para todos los volúmenes). No es la del TrueNAS ni la "
            "de cifrado de las copias.\n\nSolo se usa ahora y se olvida al terminar. Para no tener que escribirla, "
            "guárdala en Ajustes › Contraseñas guardadas.", boton_ok="Montar", texto_campo="Contraseña de VeraCrypt:")

    def clave_para_montar(self, papeles):
        """v2.8: UNA sola contraseña de VeraCrypt: la guardada por Windows o, si hace falta montar algo, se
        pide UNA vez. Devuelve (seguir, clave). Si no hace falta montar nada: (True, None)."""
        c = self.clave_veracrypt()
        if c:
            return True, c
        faltan = [v for v in (locales.volumen_papel(self.config, p) for p in papeles) if v and not veracrypt.montado(v["letra"])]
        if not faltan:
            return True, None
        c = self.pedir_clave_veracrypt()
        if not c:
            return False, None
        return True, c

    def copia_seguridad(self, destino=None):
        """Botón «Copia de seguridad»: elegir TrueNAS o disco de respaldo y hacerla de punta a punta."""
        if destino is None:
            return self.elegir_destino()
        if self.trabajando or getattr(self, "ventana_previa_viva", False):
            self.avisar("Ocupado", "Ya hay algo en marcha. Espera a que acabe.", True)
            return None
        o = locales.volumen_papel(self.config, "origen")
        if destino == "disco":
            t = locales.trabajo_disco(self.config)
            if not t:
                self.avisar("Copia al disco de respaldo", "Primero elige en Ajustes › Volúmenes el ORIGEN de la copia y el "
                            "DISCO DE RESPALDO.", True)
                return None
            seguir, clave = self.clave_para_montar(["origen", "disco"])
            if not seguir:
                self.log("Copia al disco cancelada (sin contraseña de VeraCrypt).")
                return None
            import ventanas_locales
            self.ventana_previa = ventanas_locales.Previa(self, t, al_acabar=self.refrescar_discos, auto=True, clave=clave)
            return self.ventana_previa
        # TrueNAS
        if not o:
            self.ejecutar_todos()  # sin volumen de origen: lo de siempre (todos los trabajos activos)
            return None
        seguir, clave = self.clave_para_montar(["origen"])
        if not seguir:
            self.log("Copia al TrueNAS cancelada (sin contraseña de VeraCrypt).")
            return None
        self.en_hilo(self._copia_truenas, clave)
        return None

    def _copia_truenas(self, clave):
        """Monta el ORIGEN (siempre lo primero); si no se puede, NO copia nada. Copia sus trabajos al TrueNAS (cifrado
        por la app), comprueba y desmonta lo que montó (también si falla)."""
        o = locales.volumen_papel(self.config, "origen")
        if not self.cerrojo.coger():
            self.avisar("Ocupado", f"Hay otra copia en marcha: {self.cerrojo.motivo}. Si sabes que no es verdad, usa «Quitar bloqueo» (menú Detalles o el botón del pie).", True)
            return
        ses = locales.Sesion(self.config, {}, clave, self.log, self.montados)
        self.resultado_flujo = None
        try:
            self.raiz.after(0, lambda: self.estado.config(text=f"Montando {o['letra']}: («{o['nombre']}»)…"))
            frenos = []
            real = ses.resolver(f"vol:{o['nombre']}", True, "Copia de seguridad", "origen", frenos)
            if real is None or any(d for _, d in frenos):
                motivo = "; ".join(x for x, _ in frenos) or "no se pudo montar"
                self.resultado_flujo = {"ok": False, "motivo": motivo}
                self.log("COPIA DE SEGURIDAD NO HECHA: " + motivo)
                self.avisar("Copia de seguridad NO hecha", f"No se ha copiado NADA.\n\n{motivo}", True)
                return
            try:
                vacio = not any(True for _ in os.scandir(real))
            except OSError as e:
                vacio, real = True, f"{real} ({e})"
            if vacio:
                motivo = f"{o['letra']}: («{o['nombre']}») está VACÍO o no se puede leer: no se copia (sería un disco equivocado)."
                self.resultado_flujo = {"ok": False, "motivo": motivo}
                self.log("COPIA DE SEGURIDAD NO HECHA: " + motivo)
                self.avisar("Copia de seguridad NO hecha", f"No se ha copiado NADA.\n\n{motivo}", True)
                return
            trabajos = locales.trabajos_truenas(self.config)
            ok, fren, err = ejecutar_lista(
                self.motor, trabajos, False, self.log,
                al_empezar=lambda n: self.raiz.after(0, lambda: self.estado.config(text=f"Copiando al TrueNAS: {n}…")),
                montador=montador_volumenes(self.config, clave, self.log, self.montados), decidir=self.decidir_novedades)
            if ok == len(trabajos) and not fren and not err:
                est = self.estado_locales()
                est["truenas"] = datetime.datetime.now().isoformat(timespec="seconds")
                self.guardar_estado_locales(est)
                self.resultado_flujo = {"ok": True, "motivo": ""}
                self.avisar("Copia de seguridad", f"✓ Copia al TrueNAS hecha y comprobada ({ok} trabajo(s)). "
                            f"{o['letra']}: se desmonta si lo montó la app.")
            elif self.motor.cancelado and self.parado_por_ti:
                self.resultado_flujo = {"ok": False, "motivo": "parada por ti"}
                self.avisar("Copia parada", "La copia al TrueNAS quedó INCOMPLETA porque la has parado. Lo copiado "
                            "hasta ahí queda bien; lo demás se copiará la próxima vez.", True)
            else:
                motivo = "; ".join([f"{t['nombre']}: {e}" for t, e in fren + err]) or "cortada"
                self.resultado_flujo = {"ok": False, "motivo": motivo}
                self.avisar("Copia de seguridad con problemas", motivo, True)
        finally:
            for a in ses.cerrar():  # desmonta SIEMPRE lo que montó este flujo (sin forzar)
                self.log("AVISO: " + a)
                self.avisar("Desmontar", a, True)
            self.cerrojo.soltar()
            self.refrescar_discos()

    def sincronizar_pen(self):
        """Botón «Sincronizar pen»: monta origen y pen, vista previa de lo que va en cada sentido (confirmación expresa si
        algo va del pen al PC), sincroniza y desmonta."""
        t = locales.trabajo_pen(self.config)
        if not t:
            self.avisar("Sincronizar pen", "Primero elige en Ajustes › Volúmenes el ORIGEN de la copia y el PEN.", True)
            return None
        if self.trabajando:
            self.avisar("Ocupado", "Ya hay algo en marcha. Espera a que acabe.", True)
            return None
        seguir, clave = self.clave_para_montar(["origen", "pen"])
        if not seguir:
            self.log("Sincronizar pen cancelado (sin contraseña de VeraCrypt).")
            return None
        import ventanas_locales
        self.ventana_previa = ventanas_locales.Previa(self, t, al_acabar=self.refrescar_discos, clave=clave)
        return self.ventana_previa

    def elegir_destino(self):
        """Ventanita: ¿al TrueNAS o al disco de respaldo?"""
        px = tema.px
        v = tk.Toplevel(self.raiz)
        v.title("Copia de seguridad — ¿adónde?")
        tema.fondo_tk(v)
        tema.ajustar_ventana(v, 680, 340, 520, 300)
        if self.raiz.winfo_viewable():
            v.transient(self.raiz)
        pie = ttk.Frame(v, padding=(px(22), 0, px(22), px(16)))
        pie.pack(side="bottom", fill="x")
        ttk.Button(pie, text="Cancelar", command=v.destroy).pack(side="right")
        d = tema.Desplazable(v, padding=(px(22), px(18), px(22), px(8)))
        d.pack(fill="both", expand=True)
        caja = d.interior
        o = locales.volumen_papel(self.config, "origen")
        que = f"{o['letra']}: («{o['nombre']}»)" if o else "lo elegido para copiar"
        ttk.Label(caja, text=f"¿Adónde copio {que}?", style="Titulo.TLabel").pack(anchor="w")
        lin = dict((k, (x, tp)) for k, x, tp in locales.letreros_inicio(self.config, self.estado_locales(),
                                                                         self.motor.leer_estado() if self.motor else None))
        fila = ttk.Frame(caja)
        fila.pack(fill="x", pady=(px(14), 0))
        fila.columnconfigure(0, weight=1, uniform="d")
        fila.columnconfigure(1, weight=1, uniform="d")

        def ir(dest):
            v.destroy()
            self.copia_seguridad(dest)
        self.b_dest_truenas = tema.boton(fila, "Al TrueNAS", "servidor", "GrandeAcento.TButton", command=lambda: ir("truenas"))
        self.b_dest_truenas.grid(row=0, column=0, sticky="we", padx=(0, px(6)))
        self.b_dest_disco = tema.boton(fila, "Al disco de respaldo", "disco", "GrandeSuave.TButton", command=lambda: ir("disco"))
        self.b_dest_disco.grid(row=0, column=1, sticky="we", padx=(px(6), 0))
        if not locales.trabajo_disco(self.config):
            self.b_dest_disco.state(["disabled"])
        textos = []
        for col, k in ((0, "truenas"), (1, "disco")):
            if k in lin:
                lbl = ttk.Label(fila, text=lin[k][0], style="Sub.TLabel", wraplength=px(290), justify="left")
                lbl.grid(row=1, column=col, sticky="nw", pady=(px(6), 0), padx=((0, px(6)) if col == 0 else (px(8), 0)))
                textos.append(lbl)
        nota = ttk.Label(caja, text="La app monta lo cifrado (contraseña de VeraCrypt guardada o pedida UNA vez), copia, "
                         "comprueba y desmonta lo que montó. Si no puede montar el origen, no copia nada y te dice por qué."
                         if o else "Las copias salen del equipo ya cifradas y se comprueban al acabar.",
                         style="Sub.TLabel", wraplength=px(620), justify="left")
        nota.pack(anchor="w", pady=(px(14), 0))

        def al_ancho(a):
            nota.config(wraplength=max(px(200), a - px(50)))
            for lbl in textos:
                lbl.config(wraplength=max(px(140), (a - px(56)) // 2 - px(16)))
        d.al_cambiar_ancho = al_ancho
        self.ventana_destino = v
        return v

    def copias_locales(self):
        import ventanas_locales
        self.ventana_locales = ventanas_locales.CopiasLocales(self)
        return self.ventana_locales

    def tareas_programadas(self):
        import ventanas_tareas
        self.ventana_tareas = ventanas_tareas.Tareas(self)
        return self.ventana_tareas

    def copiar_disco_t(self):
        """v2.7: la copia al disco de copias SOLO cuando el usuario la pide (este botón)."""
        import ventanas_locales
        t = next((x for x in self.config.get("trabajos_locales", []) if x.get("disco_t")), None)
        if not t:
            return None
        self.ventana_previa = ventanas_locales.Previa(self, t, al_acabar=self.refrescar_discos)
        return self.ventana_previa

    def limpiar_todo(self):
        self.log("Cerrando con seguridad: corto copias y desmonto volúmenes…")
        try:  # v2.12: las unidades de Windows con copias descifradas
            import unidad
            unidad.desmontar_todo(self.log)
        except Exception:
            pass
        self.motor.cortar()
        self.desmontar_volumenes()
        self.motor.olvidar_clave()
        vc = getattr(self, "ventana_copias", None)
        if vc is not None:
            vc.olvidar()
        # Los archivos abiertos desde «Ver mis copias» están DESCIFRADOS: se quitan al cerrar.
        shutil.rmtree(os.path.join(boveda.carpeta_datos(), "abiertos"), ignore_errors=True)
        self.maestra = None
        self.datos_boveda = None
        self._clave_vc = None

    # ---------------- trabajos ----------------
    def _trabajos(self, nombres=None):
        return preparar_trabajos(self.config, nombres, self.log)

    def ejecutar_seleccionados(self):
        sel = list(self.tabla.selection())
        if not sel:
            messagebox.showinfo("Nada seleccionado", "Selecciona uno o varios de la lista.", parent=self.raiz)
            return
        self.en_hilo(self._ejecutar_lista, self._trabajos(sel), False)

    def ejecutar_todos(self):
        self.en_hilo(self._ejecutar_lista, self._trabajos(), False)

    def forzar(self):
        if not self.ultimo_frenado:
            messagebox.showinfo("Continuar copia detenida", "No hay ninguna copia detenida.", parent=self.raiz)
            return
        t, motivo = self.ultimo_frenado
        if messagebox.askyesno(
                "Continuar copia detenida",
                f"La copia «{t['nombre']}» se detuvo por seguridad:\n\n{motivo}\n\n"
                "Esto pasa cuando la copia iba a quitar del TrueNAS muchos archivos de golpe (por ejemplo, si el "
                "disco de origen no está bien conectado o se ha vaciado por error).\n\n"
                "Si has comprobado que el origen está bien y esos archivos se han borrado a propósito, puedes "
                "continuar. Lo que se quite seguirá guardado en las versiones anteriores del TrueNAS.\n\n¿Continuar?",
                parent=self.raiz):
            self.en_hilo(self._ejecutar_lista, [t], True)

    def decidir_novedades(self, t, novs):
        """v2.13: desde el hilo de la copia, ventana «Novedades en el NAS» (espera a que elijas)."""
        import ventanas_novedades
        self.raiz.after(0, lambda: self.estado.config(text=f"Novedades en el NAS en «{t['nombre']}»: elige qué hacer…"))
        r = ventanas_novedades.preguntar_desde_hilo(self.raiz, t["nombre"], novs)
        self.raiz.after(0, lambda: self.estado.config(text=f"Copiando: {t['nombre']}…"))
        return r

    def _ejecutar_lista(self, trabajos, forzar):
        if not self.cerrojo.coger():
            self.log(f"Ya hay una copia en marcha: {self.cerrojo.motivo}. Si no es real, pulsa «Quitar bloqueo».")
            return
        try:
            def frenada(t, motivo):
                self.ultimo_frenado = (t, motivo)
                sistema.aviso_windows("Copia detenida", f"{t['nombre']}: revisa y decide (Avanzado › Continuar copia detenida).")
            ok, fren, err = ejecutar_lista(
                self.motor, trabajos, forzar, self.log, al_frenar=frenada,
                al_empezar=lambda n: self.raiz.after(0, lambda: self.estado.config(text=f"Copiando: {n}…")),
                montador=montador_volumenes(self.config, self.clave_veracrypt(), self.log, self.montados),
                decidir=self.decidir_novedades)
            self.refrescar_discos()
            if self.motor.cancelado and self.parado_por_ti:
                self.log("Copia PARADA por ti: quedó incompleta (no es un error).")
                return
            for t, e in err:
                sistema.aviso_windows("Error en copia", f"{t['nombre']}: {e[:100]}")
        finally:
            self.cerrojo.soltar()

    TEXTO_PARAR = ("¿Seguro que quieres parar? La copia quedará incompleta.\n\n"
                   "Lo que ya se ha copiado queda bien guardado; lo que falta se copiará la próxima vez. Si la app montó "
                   "volúmenes VeraCrypt para esta copia, los desmonta al parar.")

    def parar(self, confirmar=True):
        """v2.10: «Parar copia» pide confirmación, corta rclone, deja constancia en el registro y los
        flujos desmontan (sin forzar) lo que montó la app (lo hacen sus «finally»)."""
        if not self.trabajando:
            return False
        if confirmar and not messagebox.askyesno("Parar copia", self.TEXTO_PARAR, icon="warning", default="no",
                                                 parent=self.raiz):
            return False
        self.parado_por_ti = True
        self.b_parar.state(["disabled"])
        self.estado.config(text="Parando… (y desmontando lo que montó la app)")
        self.motor.cortar()
        self.log(f"PARADA POR TI {datetime.datetime.now():%Y-%m-%d %H:%M:%S}: la copia queda INCOMPLETA; "
                 "se desmonta lo que montó la app.")
        return True

    # ---------------- restaurar ----------------
    def restaurar(self):
        trabajos = []
        for t in self.config.get("trabajos", []):
            if t.get("tipo") == "replica_cifrada":
                continue
            if t.get("tipo") == "pc_completo":
                trabajos.extend(motor.expandir_pc_completo(t))
            else:
                trabajos.append(t)
        import tareas
        trabajos.extend(tareas.restaurables(self.config))
        if not trabajos:
            return
        v = tk.Toplevel(self.raiz)
        v.title("Restaurar una copia")
        tema.fondo_tk(v)
        tema.ajustar_ventana(v, 620, 360, 480, 320)
        ttk.Label(v, text="¿De qué copia?").pack(anchor="w", padx=12, pady=(12, 0))
        var_t = tk.StringVar(value=trabajos[0]["nombre"])
        combo_t = ttk.Combobox(v, textvariable=var_t, values=[t["nombre"] for t in trabajos], state="readonly")
        combo_t.pack(fill="x", padx=12)
        ttk.Label(v, text="¿De qué día? (vacío = la copia más reciente)").pack(anchor="w", padx=12, pady=(10, 0))
        var_v = tk.StringVar(value="")
        combo_v = ttk.Combobox(v, textvariable=var_v, values=[""], state="readonly")
        combo_v.pack(fill="x", padx=12)
        ttk.Label(v, text="Solo una carpeta o archivo de dentro (opcional, p. ej. Documentos/factura.pdf):").pack(anchor="w", padx=12, pady=(10, 0))
        var_r = tk.StringVar()
        ttk.Entry(v, textvariable=var_r).pack(fill="x", padx=12)

        def elegido():
            return next(x for x in trabajos if x["nombre"] == var_t.get())

        def carpeta_elegida():
            t = elegido()
            return t.get("carpeta_centro", t["nombre"])

        def otra_copia(_evento=None):  # los días son de cada copia: no vale el elegido para otra
            var_v.set("")
            combo_v.config(values=[""])
            aviso.config(text="")

        combo_t.bind("<<ComboboxSelected>>", otra_copia)

        def cargar_versiones():
            nombre, carpeta, local = var_t.get(), carpeta_elegida(), elegido().get("carpeta_local")
            aviso.config(text="")

            def poner(vs):
                if not v.winfo_exists() or var_t.get() != nombre:
                    return
                combo_v.config(values=[""] + vs)
                if not vs:
                    avisar(f"«{nombre}» no tiene días anteriores guardados: deja el día vacío para la copia más reciente.")

            def avisar(texto):  # en la ventana: el registro de la app queda detrás
                self.log(texto)
                if v.winfo_exists() and var_t.get() == nombre:
                    aviso.config(text=texto)

            def h():
                try:
                    vs = (tareas.versiones_carpeta(local) if local
                          else self.motor.listar_versiones(carpeta, con_error=True))
                    self.raiz.after(0, lambda: poner(vs))
                except Exception as e:
                    texto = f"No pude listar versiones: {e}"
                    self.raiz.after(0, lambda: avisar(texto))
            threading.Thread(target=h, daemon=True).start()

        def hacer():
            destino = filedialog.askdirectory(parent=v, title="¿Dónde lo dejo? (no se pisa nada que ya exista)")
            if not destino:
                return
            carpeta, local = carpeta_elegida(), elegido().get("carpeta_local")
            version, dentro = var_v.get() or None, var_r.get()
            v.destroy()

            def copiar():
                hecho = (tareas.restaurar_carpeta(self.motor, local, destino, version, dentro) if local
                         else self.motor.restaurar(carpeta, destino, version, dentro))
                self.log("Restaurado en " + hecho)
            self.en_hilo(copiar)

        fila = ttk.Frame(v, padding=12)
        fila.pack(fill="x")
        ttk.Button(fila, text="Ver días disponibles", command=cargar_versiones).pack(side="left")
        ttk.Button(fila, text="Restaurar…", command=hacer).pack(side="right")
        aviso = ttk.Label(v, wraplength=590, justify="left")
        aviso.pack(anchor="w", padx=12)

    # ---------------- actualizar ----------------
    def actualizar_app(self):
        if self.trabajando:
            messagebox.showinfo("Actualizar", "Hay una copia en marcha. Actualiza cuando termine.", parent=self.raiz)
            return
        self.estado.config(text="Buscando actualizaciones…")

        def en_segundo_plano(funcion, despues):
            def tarea():
                try:
                    res, error = funcion(), None
                except Exception as e:
                    res, error = None, e
                self.raiz.after(0, lambda: despues(res, error))
            threading.Thread(target=tarea, daemon=True).start()

        def fallo(error):
            self.estado.config(text="Listo.")
            messagebox.showerror("Actualizar", f"No se ha podido actualizar:\n\n{error}", parent=self.raiz)

        def encontrada(nueva, error):
            if error:
                return fallo(error)
            self.estado.config(text="Listo.")
            if not nueva:
                messagebox.showinfo("Actualizar", f"Ya tienes la última versión ({VERSION}).", parent=self.raiz)
                return
            version, nombre, url, huella = nueva
            if not messagebox.askyesno("Actualizar", f"Hay una versión nueva: {version} (tienes la {VERSION}).\n\n"
                                       "Lo que elegiste y tus contraseñas no se tocan. ¿Descargarla?", parent=self.raiz):
                return
            carpeta = os.path.join(os.path.expanduser("~"), "Downloads")
            os.makedirs(carpeta, exist_ok=True)
            self.estado.config(text="Descargando la versión nueva…")
            en_segundo_plano(lambda: actualizar.descargar(url, huella, os.path.join(carpeta, nombre)), descargada)

        def descargada(ruta, error):
            if error:
                return fallo(error)
            self.estado.config(text="Listo.")
            if self.trabajando:
                messagebox.showinfo("Actualizar", f"Descargada en {ruta}. Instálala cuando termine la copia.",
                                    parent=self.raiz)
                return
            try:
                if INSTALADA:
                    os.startfile(ruta)
                    self.cerrar()
                else:
                    messagebox.showinfo("Actualizar", "Descargada en tu carpeta Descargas.\n\nCierra este programa, "
                                        "abre el ZIP y copia su contenido encima de esta carpeta:\n"
                                        f"{CARPETA_PROGRAMA}", parent=self.raiz)
                    os.startfile(os.path.dirname(ruta))
            except OSError as e:
                fallo(e)

        en_segundo_plano(lambda: actualizar.buscar(VERSION, INSTALADA), encontrada)

    # ---------------- cerrar ----------------
    def cerrar(self):
        if self.trabajando:
            if not messagebox.askyesno("Cerrar", "Hay una copia en marcha. ¿Seguro que quieres pararla y cerrar? La copia "
                                       "quedará incompleta.", icon="warning", default="no", parent=self.raiz):
                return
            self.parado_por_ti = True
            self.log(f"PARADA POR TI AL CERRAR {datetime.datetime.now():%Y-%m-%d %H:%M:%S}: la copia queda INCOMPLETA.")
        # v2.7: lo que montaste con «Solo montar» es tuyo: se pregunta (por defecto se queda montado)
        tuyos = [L for L, q in self.montados.items() if q == "usuario" and veracrypt.montado(L)]
        if tuyos and messagebox.askyesno("Cerrar", f"Tienes montado {', '.join(L + ':' for L in tuyos)} con «Solo montar».\n\n"
                                         "¿Desmontarlo ahora? (Si dices que no, sigue montado y lo desmontas tú con VeraCrypt.)",
                                         parent=self.raiz):
            pass
        else:
            for L in tuyos:
                self.montados.pop(L, None)
        self.limpiar_todo()
        self.cerrojo.soltar()
        self.raiz.destroy()

    # ---------------- v2.9: contraseñas guardadas (Ajustes) ----------------
    def cambiar_cifrado(self, nueva, recordar=True):
        """«Cambiar» la contraseña de cifrado en ESTE equipo. Las copias que ya haya en el TrueNAS NO cambian (se
        siguen abriendo con la anterior): si este equipo ya había copiado, desde ahora copia en una carpeta NUEVA al
        lado de la anterior, para no mezclar dos contraseñas en la misma carpeta. Devuelve un texto con lo hecho."""
        import llavero
        if not self.maestra or self.datos_boveda is None:
            raise RuntimeError("Programa bloqueado: vuelve a abrirlo.")
        if nueva == self.maestra:
            return "Es la misma contraseña: no se ha cambiado nada."
        problema = motor.problema_clave_cifrado(nueva)
        if problema:  # v2.10: solo ASCII
            raise ValueError(problema)
        clave_vc = None
        if llavero.hay_llave():
            try:
                clave_vc = self._clave_vc or llavero.leer(self.motor)
            except Exception:
                clave_vc = None
        est = self.motor.leer_estado() if self.motor else {}
        habia_copias = bool(est)
        hecho = []
        # 1) la bóveda pasa a abrirse con la nueva (usuario y contraseña del TrueNAS se conservan)
        boveda.guardar(nueva, self.datos_boveda)
        self.maestra = nueva
        try:
            if automatico.recordada() or recordar:
                automatico.recordar_maestra(nueva)
            if automatico.activa():
                automatico.guardar_maestra(nueva)
        except Exception as e:
            hecho.append(f"(no pude recordarla en este equipo: {e})")
        # 2) si ya había copias con la anterior: carpeta nueva al lado y estado a cero
        if habia_copias:
            hecho.append(carpeta_nueva_al_lado(self.config, self.motor.dir_estado))
            estl = self.estado_locales()
            estl.pop("truenas", None)
            self.guardar_estado_locales(estl)
        self.motor.olvidar_clave()
        self._crear_motor()
        # 3) la contraseña de VeraCrypt guardada iba cifrada dentro de la carpeta anterior: se vuelve a guardar
        if clave_vc:
            try:
                self.guardar_clave_vc(clave_vc)
            except Exception as e:
                hecho.append(f"La contraseña de VeraCrypt habrá que guardarla otra vez (no pude ahora: {e}).")
        self._poner_cabecera()
        self.refrescar_panel()
        self.refrescar_discos()
        self.log("Contraseña de cifrado cambiada en este equipo." + (" Carpeta nueva para las copias." if habia_copias else ""))
        return "Contraseña de cifrado cambiada. " + " ".join(hecho)

    def borrar_todas_las_claves(self):
        """«Borrar todas»: este equipo olvida la contraseña del TrueNAS, la de VeraCrypt, la de cifrado recordada y
        la copia automática. No borra nada del TrueNAS ni cambia la contraseña de cifrado de las copias."""
        hecho = []
        avisos = self.borrar_clave_vc()
        hecho.append("contraseña de VeraCrypt")
        try:
            if automatico.activa():
                automatico.olvidar_maestra()
                automatico.desprogramar()
                hecho.append("copia automática desactivada")
        except Exception as e:
            avisos.append(str(e))
        try:
            automatico.olvidar_recordada()
            hecho.append("contraseña de cifrado recordada")
        except Exception as e:
            avisos.append(str(e))
        self.datos_boveda = dict(self.datos_boveda or {})
        self.datos_boveda.pop("centro_smb", None)
        boveda.guardar(self.maestra, self.datos_boveda)
        hecho.append("contraseña del TrueNAS")
        self.motor.olvidar_clave()
        self._crear_motor()
        self.log("Contraseñas guardadas borradas de este equipo: " + ", ".join(hecho) + ".")
        return hecho, avisos


# ---------------- v2.3: progreso y aviso de copia atrasada ----------------
def tamano(b):
    b = float(b or 0)
    for u, f in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if b >= f:
            return (f"{b / f:.2f} {u}" if u == "GB" else f"{b / f:.1f} {u}" if u == "MB" else f"{b / f:.0f} {u}").replace(".", ",")
    return f"{int(b)} B"


def milesimas(p):
    if p.get("total_bytes"):
        return max(0, min(1000, int(p["bytes"] * 1000 / p["total_bytes"])))
    if p.get("total_archivos"):
        return max(0, min(1000, int(p["archivos"] * 1000 / p["total_archivos"])))
    return 0


def texto_progreso(p):
    partes = [f"{p['fase']}: {milesimas(p) / 10:.0f} %", f"{tamano(p['bytes'])} de {tamano(p['total_bytes'])}",
              f"{p['archivos']} de {p['total_archivos']} archivos"]
    if p.get("velocidad"):
        partes.append(tamano(p["velocidad"]) + "/s")
    eta = p.get("eta")
    if eta:
        eta = int(eta)
        partes.append("quedan " + (f"{eta} s" if eta < 60 else f"{eta // 60} min" if eta < 3600 else f"{eta // 3600} h {eta % 3600 // 60} min"))
    return " · ".join(partes)


def dias_aviso_config(config):
    """Plazo del aviso de copia atrasada (15 días por defecto; Ajustes)."""
    try:
        v = int(config.get("avisar_si_mas_de_dias", 15))
    except Exception:
        return 15
    # el 7 de las versiones anteriores era el valor de fábrica, no una elección: pasa a 15 (salvo que se elija en Ajustes)
    return 15 if v == 7 and not config.get("aviso_elegido") else v


def dias_sin_copia_completa(config, est):
    """Días desde la última pasada en la que TODOS los trabajos activos terminaron bien y verificados.
    None si no hay trabajos. Si nunca hubo copia completa, cuenta desde que se configuró la app."""
    nombres = []
    for t in config.get("trabajos", []):
        if not t.get("activo", True):
            continue
        if t.get("tipo") == "pc_completo":
            nombres += [x["nombre"] for x in motor.expandir_pc_completo(t)]
        else:
            nombres.append(t["nombre"])
    if not nombres:
        return None
    fechas = []
    for n in nombres:
        e = est.get(n) or {}
        if not (e.get("ok") and (e.get("verificado") or e.get("tipo") == "replica_cifrada") and e.get("fecha")):
            fechas = None
            break
        fechas.append(datetime.datetime.fromisoformat(e["fecha"]))
    if fechas:
        ref = min(fechas)  # la copia completa es tan vieja como su trabajo más antiguo
    else:
        ref = None
        try:
            ref = datetime.datetime.fromisoformat(config.get("configurado_en"))
        except Exception:
            pass
        if ref is None:
            ref = datetime.datetime.now()
            config["configurado_en"] = ref.isoformat(timespec="seconds")
            try:
                escribir_config(config)
            except Exception:
                pass
        # lo que sí se copió bien cuenta igual: la más antigua de las buenas, si es posterior
    return (datetime.datetime.now() - ref).days


def avisar_si_atrasada(config, est, registro=None):
    """Aviso de Windows si pasan N días sin copia completa y verificada (se repite cada día que se mire)."""
    d = dias_sin_copia_completa(config, est)
    plazo = dias_aviso_config(config)
    if d is not None and d >= plazo:
        sistema.aviso_windows("Copia atrasada", f"Hace {d} días que este equipo no tiene una copia completa y verificada. "
                              "Abre «Copias de seguridad» y pulsa «Copia de seguridad».")
        if registro:
            registro(f"AVISO: copia atrasada ({d} días sin copia completa; aviso a los {plazo}).")
        return True
    return False


def ejecutar_automatico(registro=None):
    """Copia diaria sin ventana (la lanza la tarea de Windows con --automatico). Devuelve código de salida."""
    config = cargar_config()
    estado_dir = config.get("carpeta_estado") or boveda.carpeta_datos()
    os.makedirs(estado_dir, exist_ok=True)

    def reg(linea):
        with open(os.path.join(estado_dir, "registro.txt"), "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [auto] {linea}\n")
        if registro:
            registro(linea)
    if not automatico.activa():
        reg("Copia automática no activada: nada que hacer.")
        return 2
    cerrojo = Cerrojo()
    if not cerrojo.coger("automática"):
        reg(f"Ya hay una copia en marcha ({cerrojo.motivo}): esta se salta.")
        return 3
    try:
        maestra = automatico.leer_maestra()
        datos = boveda.abrir(maestra)
        usuario = datos.get("centro_usuario") or (config.get("centro") or {}).get("usuario") or ""
        mot = motor.Motor(config, maestra, registro=reg, contrasena_centro=datos.get("centro_smb"), usuario_centro=usuario)
        clave_vc = None
        try:
            import llavero
            if llavero.hay_llave():        # v2.9: la contraseña de VeraCrypt está en el TrueNAS y la llave en este PC
                clave_vc = llavero.leer(mot)
            elif automatico.veracrypt_guardada():   # todavía como la dejaban la v2.7/v2.8 (se pasa al abrir la app)
                clave_vc = automatico.leer_veracrypt()
        except Exception as e:
            reg(f"No he podido leer la contraseña de VeraCrypt guardada ({e}). "
                "Lo cifrado que no esté montado se salta y se avisa.")
            clave_vc = None
        avisos_nov = []
        ok, fren, err = ejecutar_lista(mot, preparar_trabajos(config, None, reg), False, reg,
                                       montador=montador_volumenes(config, clave_vc, reg, {}, automatica=True),
                                       decidir=decidir_automatica(avisos_nov))
        if avisos_nov:
            n = sum(x for _, x in avisos_nov)
            reg(f"Novedades en el NAS sin traer: {n} (en {', '.join(x for x, _ in avisos_nov)}). Se quedan en el NAS.")
            sistema.aviso_windows("Novedades en el NAS",
                                  f"Hay {n} novedad(es) en el NAS hechas desde otro aparato. Abre «Copias de seguridad» "
                                  "y pulsa «Copia de seguridad» para traerlas al PC.")
        clave_vc = None
        mot.olvidar_clave()
        if fren:
            sistema.aviso_windows("Copia detenida", "Una copia se ha detenido por seguridad: abre «Copias de seguridad».")
        if err:
            sistema.aviso_windows("Error en la copia", f"{err[0][0]['nombre']}: {err[0][1][:100]}")
        reg(f"Fin: {ok} bien, {len(fren)} detenidas, {len(err)} con error.")
        try:
            avisar_si_atrasada(config, mot.leer_estado(), reg)
        except Exception:
            pass
        return 0 if not (fren or err) else 1
    except Exception as e:
        reg(f"ERROR: {e}")
        sistema.aviso_windows("Error en la copia", str(e)[:120])
        return 1
    finally:
        cerrojo.soltar()


def ejecutar_tarea_programada(nombre, registro=None, espera_max=6 * 3600, dormir=time.sleep):
    """v2.18: la lanza Windows con --tarea «nombre»: esa tarea y las que van después. Devuelve el código de salida."""
    import tareas
    config = cargar_config()
    estado_dir = config.get("carpeta_estado") or boveda.carpeta_datos()
    os.makedirs(estado_dir, exist_ok=True)

    def reg(linea):
        with open(os.path.join(estado_dir, "registro.txt"), "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [tarea] {linea}\n")
        if registro:
            registro(linea)
    todas = tareas.lista(config)
    t = tareas.buscar(todas, nombre)
    if not t or not t.get("activa", True):
        reg(f"La tarea «{nombre}» no existe o está desactivada: nada que hacer.")
        return 2
    cerrojo, esperado = Cerrojo(), 0
    while not cerrojo.coger("tarea " + nombre):
        if esperado >= espera_max:
            reg(f"«{nombre}» no se lanza: sigue otra copia en marcha ({cerrojo.motivo}).")
            sistema.aviso_windows("Tarea de copia sin hacer", f"«{nombre}»: había otra copia en marcha.")
            return 3
        dormir(60)
        esperado += 60
    try:
        maestra, datos, usuario = "sin-nas", {}, ""
        if tareas.usa_nas(todas, t["nombre"]):
            maestra = automatico.leer_recordada()
            if not maestra:
                raise RuntimeError("Falta la contraseña de cifrado guardada en este PC (edita la tarea y guárdala).")
            datos = boveda.abrir(maestra)
            usuario = datos.get("centro_usuario") or (config.get("centro") or {}).get("usuario") or ""
        mot = motor.Motor(config, maestra, registro=reg, contrasena_centro=datos.get("centro_smb"),
                          usuario_centro=usuario)
        res = tareas.ejecutar_cadena(mot, config, t["nombre"], reg,
                                     estado=os.path.join(estado_dir, "tareas_estado.json"))
        mot.olvidar_clave()
        for linea in tareas.resumen(res).splitlines():
            reg(linea)
        mal = [r["nombre"] for r in res if not r["ok"]]
        if mal:
            sistema.aviso_windows("Error en una tarea de copia", ", ".join(mal)[:120])
        return 1 if mal else 0
    except Exception as e:
        reg(f"ERROR en la tarea «{nombre}»: {e}")
        sistema.aviso_windows("Error en una tarea de copia", str(e)[:120])
        return 1
    finally:
        cerrojo.soltar()


def apuntar_tarea_a_esta(registro=None):
    """v2.14: si esta es la versión INSTALADA y la copia automática apunta a OTRO .exe (la portable de antes),
    se vuelve a programar igual (mismo periodo y hora) pero con este programa. La contraseña guardada para la
    automática no depende del .exe, así que sigue valiendo. Devuelve True si la cambió."""
    if not (INSTALADA and getattr(sys, "frozen", False)):
        return False
    prog = automatico.programa_de_la_tarea()
    if not prog or os.path.normcase(os.path.abspath(prog)) == os.path.normcase(os.path.abspath(sys.executable)):
        return False
    config = cargar_config()
    p = periodo.normalizar(periodo.de_config(config))
    automatico.programar(p["hora"], periodo=p)
    if registro:
        registro(f"Copia automática: ahora la hace la versión instalada ({sys.executable}); antes, {prog}.")
    return True


def main():
    if "--automatico" in sys.argv:
        sys.exit(ejecutar_automatico())
    if "--tarea" in sys.argv[:-1]:
        sys.exit(ejecutar_tarea_programada(sys.argv[sys.argv.index("--tarea") + 1]))
    try:  # v2.14
        apuntar_tarea_a_esta()
    except Exception:
        pass
    try:  # v2.2: letra nítida en pantallas con escala (125 %, 150 %…)
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:  # v2.9: que la barra de tareas use NUESTRO icono (y no agrupe la app con «Python»)
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CopiasDeSeguridad.E129")
    except Exception:
        pass
    raiz = tk.Tk()
    try:
        App(raiz)
        raiz.mainloop()
    except tk.TclError as e:
        # Normal si se cerró a medias (asistente o contraseña cancelados: la ventana ya no existe). Si la ventana
        # SIGUE existiendo es un error de verdad: v2.9, que se vea y quede apuntado en vez de no abrir sin decir nada.
        try:
            vivo = bool(raiz.winfo_exists())
        except Exception:
            vivo = False
        if vivo:
            import traceback
            detalle = traceback.format_exc()
            try:
                with open(os.path.join(boveda.carpeta_datos(), "error_arranque.txt"), "a", encoding="utf-8") as fh:
                    fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} v{VERSION}\n{detalle}\n")
            except Exception:
                pass
            try:
                messagebox.showerror("Copias de seguridad", "La aplicación ha tenido un error al abrir y no puede seguir.\n\n"
                                     f"{e}\n\nEl detalle queda en «error_arranque.txt», en la carpeta de datos de la app "
                                     "(%LOCALAPPDATA%\\CopiasSeguridad). Tus copias y tu configuración no se han tocado.")
            except Exception:
                pass
            sys.exit(1)


if __name__ == "__main__":
    main()
