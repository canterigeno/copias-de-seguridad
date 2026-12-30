"""
motor.py — El «motor» de las copias: todo lo que habla con rclone.

Idea general (diseño, 2026-11-30):
  * El TrueNAS es el CENTRO. Allí todo se guarda CIFRADO archivo a archivo
    (rclone «crypt»: contenido y nombres cifrados; clave sacada de la
    contraseña maestra con scrypt).
  * Cada trabajo es de uno de estos dos tipos:
      - "sincronizar": aparato <-> TrueNAS en los dos sentidos (rclone bisync).
        Para el pen y E:\\cifrar, y cualquier carpeta que quieras igual en todos lados.
      - "copia": solo aparato -> TrueNAS (rclone sync). Para «PC completo sin
        morralla» y cosas que no deben volver al PC.
  * Nada se pierde: lo que se cambia o se borra en el TrueNAS se mueve a
    _versiones/AAAA-MM-DD_HHMMSS/<trabajo>/ (y lo que se pisa en el aparato,
    a <carpeta>/.versiones_copias/...).
  * Frenos: si el origen no existe o está vacío, no se hace nada; si una
    pasada va a borrar más de un % (por defecto 10 %), se para y pregunta.

Nunca se escribe la contraseña en disco: se pasa a rclone por variables de
entorno solo del proceso hijo.
"""
import datetime
import hashlib
import re
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

# Sal fija para el cifrado de rclone (password2). Así, con SOLO la contraseña
# maestra se puede abrir el TrueNAS desde cualquier aparato (también el móvil).
# No es secreta: lo secreto es la contraseña.
SAL_FIJA = "copias-rafael-e129-v2"

NOMBRE_VERSIONES = "_versiones"
CARPETA_VERSIONES_LOCAL = ".versiones_copias"

EXCLUSIONES_BASICAS = [
    # Temporales y basura de Windows
    "Thumbs.db", "desktop.ini", "~$*", "*.tmp", "*.temp",
    "*.crdownload", "*.part", "*.partial", "*.!ut",
    "/$RECYCLE.BIN/**", "/System Volume Information/**",
    "/pagefile.sys", "/hiberfil.sys", "/swapfile.sys", "/DumpStack.log*",
    "Temp/**", "tmp/**", "Cache/**", "cache/**", "Caches/**",
    "Code Cache/**", "GPUCache/**", "ShaderCache/**",
    "" + CARPETA_VERSIONES_LOCAL + "/**",
    # v2.9: la llave con la que este PC abre la contraseña de VeraCrypt guardada en el TrueNAS NUNCA se copia
    # (ni al TrueNAS ni a su réplica: así nadie tiene las dos mitades). Ver llavero.py.
    "llave_veracrypt.bin", "llave_veracrypt.bin.tmp",
]

# Lo que NUNCA se copia en el modo «PC completo sin morralla»
EXCLUSIONES_PC_COMPLETO = [
    "/Windows/**", "/Program Files/**", "/Program Files (x86)/**", "/ProgramData/**",
    "/PerfLogs/**", "/Recovery/**", "/$WinREAgent/**", "/MSOCache/**",
    "AppData/Local/Temp/**", "AppData/Local/Microsoft/**",
    "AppData/Local/Packages/**", "AppData/Local/CrashDumps/**",
    "AppData/Local/Programs/**", "AppData/LocalLow/**",
    "AppData/Local/Google/Chrome/User Data/*/Service Worker/**",
    "NTUSER.DAT*", "ntuser.dat*", "UsrClass.dat*",
]

# Cosas grandes que se pueden volver a descargar (opcionales)
EXCLUSIONES_GRANDES_OPCIONALES = [
    ".ollama/**", "node_modules/**", ".venv/**", "venv/**",
    "*.vhdx", "*.vmdk", "*.vdi", "SteamLibrary/**", "steamapps/**",
]


class FrenoActivado(Exception):
    """La pasada se ha parado por seguridad y necesita que el usuario decida."""


def ruta_rclone():
    """Busca rclone.exe junto al programa, luego en el PATH."""
    base = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False) else __file__))
    for c in (os.path.join(base, "rclone.exe"), os.path.join(base, "..", "rclone.exe"),
              os.path.join(base, "rclone"), shutil.which("rclone") or ""):
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    raise FileNotFoundError("No encuentro rclone.exe. Ponlo junto al programa (lo baja construir_exe.bat).")


def problema_clave_cifrado(clave):
    """v2.10: la contraseña de CIFRADO solo puede llevar caracteres ASCII
    imprimibles (letras inglesas, números, espacio y signos corrientes). Con ñ, tildes, €… el PC (cp1252) y el móvil
    (UTF-8) sacarían claves distintas. Devuelve el texto del problema o None si vale. Solo se usa al CREAR o CAMBIAR la
    contraseña; al abrir no se comprueba (quien ya la tenga así sigue entrando)."""
    malos = sorted({ch for ch in clave if not (32 <= ord(ch) <= 126)})
    if not malos:
        return None
    vistos = " ".join("«" + (ch if ch.isprintable() and not ch.isspace() else f"U+{ord(ch):04X}") + "»" for ch in malos[:8])
    return ("La contraseña de cifrado no puede llevar ñ, tildes, diéresis ni otros signos que no estén en un teclado "
            "inglés (€, ¿, ¡, º…): el PC y el móvil los guardan distinto y luego no se abrirían las copias del otro. "
            "Usa letras sin tilde (a–z, A–Z), números, espacios y signos como . , - _ ! ? @ # $ % & * ( ) + = / : ;\n\n"
            "Quita: " + vistos)


def ofuscar(rclone, texto):
    """rclone pide las claves «ofuscadas» (no es cifrado, solo su formato)."""
    r = subprocess.run([rclone, "obscure", "-"], input=texto, capture_output=True, text=True,
                       creationflags=_sin_ventana())
    if r.returncode != 0:
        raise RuntimeError("rclone obscure falló: " + r.stderr.strip())
    return r.stdout.strip()


def _sin_ventana():
    return 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


def partir_ruta_smb(ruta):
    """'\\\\192.168.1.50\\copias\\prueba' -> ('192.168.1.50', 'copias/prueba')."""
    partes = [p for p in ruta.replace("/", "\\").split("\\") if p]
    if len(partes) < 2:
        raise ValueError(f"Ruta de red no válida: {ruta}")
    return partes[0], "/".join(partes[1:])


def _responde_puerto(host, puerto=445, espera=4.0):
    import socket
    try:
        with socket.create_connection((host, puerto), timeout=espera):
            return True
    except OSError:
        return False


def elegir_ruta_centro(rutas, espera=4.0, con_usuario=False):
    """Prueba las rutas del TrueNAS por orden (casa, luego VPN) y devuelve la primera que responde.
    Con usuario propio de SMB (v2.0.1) Windows no ve la carpeta sin credenciales: se mira el puerto 445."""
    for ruta in rutas:
        if con_usuario:
            if _responde_puerto(partir_ruta_smb(ruta)[0], 445, espera):
                return ruta
            continue
        ok = []
        t = threading.Thread(target=lambda r=ruta: ok.append(os.path.isdir(r)), daemon=True)
        t.start()
        t.join(espera)
        if ok and ok[0]:
            return ruta
    return None


class Motor:
    """Un motor por sesión del programa. Guarda la contraseña SOLO en memoria."""

    def __init__(self, config, contrasena_maestra, registro=print, contrasena_centro=None, usuario_centro=None):
        self.config = config
        self.registro = registro
        self.rclone = ruta_rclone()
        self.progreso = None  # v2.3: función que recibe el progreso (barra de la ventana)
        self._clave_ofuscada = ofuscar(self.rclone, contrasena_maestra)
        self._sal_ofuscada = ofuscar(self.rclone, SAL_FIJA)
        # v2.0.1: usuario propio de SMB en el TrueNAS. Su contraseña vive en la bóveda (cifrada con
        # la maestra) y aquí solo en memoria, ofuscada para rclone.
        # v2.1: el USUARIO también viene de la bóveda (lo pide el asistente); config.json ya no lo fija.
        self.usuario_centro = usuario_centro or (config.get("centro") or {}).get("usuario") or ""
        self._pass_centro = ofuscar(self.rclone, contrasena_centro) if contrasena_centro else None
        if self.usuario_centro and not self._pass_centro:
            registro("AVISO: el TrueNAS tiene usuario pero no hay contraseña guardada (botón «Clave del TrueNAS…»).")
        self.ruta_centro = None
        self.crudo = None            # el TrueNAS «en crudo» (lo cifrado tal cual): ruta local o nas:recurso/carpeta
        self.proceso = None          # proceso rclone en marcha (para poder cortarlo)
        self.cancelado = False
        self.min_archivos_freno = int(config.get("freno_minimo_archivos", 20))
        if config.get("carpeta_estado"):
            dir_estado = config["carpeta_estado"]
        else:
            import boveda
            dir_estado = boveda.carpeta_datos()
        os.makedirs(dir_estado, exist_ok=True)
        self.dir_estado = dir_estado
        self.fichero_estado = os.path.join(dir_estado, "estado.json")

    # ---------------- conexión con el TrueNAS ----------------
    def destino_elegido(self):
        """v2.1: (recurso, carpeta) que eligió el usuario en el asistente, o (None, None) si es config antigua."""
        c = self.config.get("centro") or {}
        if c.get("recurso"):
            return c["recurso"].strip("/\\"), (c.get("carpeta") or "").strip("/\\").replace("\\", "/")
        return None, None

    def conectar(self):
        recurso, carpeta = self.destino_elegido()
        reservados = [r.lower() for r in self.config.get("recursos_reservados", [])]
        if recurso is not None:
            # v2.1: dirección (casa/VPN) + recurso + carpeta elegidos con el explorador
            if recurso.lower() in reservados:
                raise FrenoActivado(f"El recurso «{recurso}» está reservado (no es para esta app). "
                                    "Elige otro destino con «Cambiar destino…».")
            if not self.usuario_centro:
                raise ConnectionError("Falta el usuario del TrueNAS (asistente «Cambiar destino…»).")
            dirs = (self.config.get("centro") or {}).get("direcciones") or []
            vivas = [d for d in dirs if _responde_puerto(d, 445, 4.0)]
            if not vivas:
                raise ConnectionError("No llego al TrueNAS por ninguna dirección: " + " | ".join(dirs))
            self._host_centro = vivas[0]
            self.ruta_centro = f"\\\\{vivas[0]}\\{recurso}" + (f"\\{carpeta}".replace("/", "\\") if carpeta else "")
            self.crudo = f"nas:{recurso}" + (f"/{carpeta}" if carpeta else "")
            self.registro(f"TrueNAS: usando {self.ruta_centro} (usuario {self.usuario_centro})")
            self._rclone(["mkdir", self.crudo, "-q"])
            return self.ruta_centro
        rutas = self.config["centro"]["rutas"]
        for r in rutas:
            partes = [p for p in r.replace("/", "\\").split("\\") if p]
            if len(partes) > 1 and partes[1].lower() in reservados:
                raise FrenoActivado(f"La ruta {r} está en un recurso reservado: cambia el destino.")
        self.ruta_centro = elegir_ruta_centro(rutas, con_usuario=bool(self.usuario_centro))
        if not self.ruta_centro:
            raise ConnectionError("No llego al TrueNAS por ninguna ruta: " + " | ".join(rutas))
        if self.usuario_centro:
            host, camino = partir_ruta_smb(self.ruta_centro)
            self._host_centro = host
            self.crudo = "nas:" + camino
        else:
            self.crudo = self.ruta_centro
        self.registro(f"TrueNAS: usando {self.ruta_centro}" +
                      (f" (usuario {self.usuario_centro})" if self.usuario_centro else ""))
        if self.usuario_centro:
            # Comprobar usuario y contraseña ya (y crear la carpeta del centro si no existe)
            self._rclone(["mkdir", self.crudo, "-q"])
        return self.ruta_centro

    def _entorno(self):
        env = dict(os.environ)
        if self.usuario_centro:
            env.update({
                "RCLONE_CONFIG_NAS_TYPE": "smb",
                "RCLONE_CONFIG_NAS_HOST": self._host_centro,
                "RCLONE_CONFIG_NAS_USER": self.usuario_centro,
                "RCLONE_CONFIG_NAS_PASS": self._pass_centro or "",
            })
        env.update({
            "RCLONE_CONFIG": os.devnull if os.name != "nt" else "NUL",
            "RCLONE_CONFIG_CENTRO_TYPE": "crypt",
            "RCLONE_CONFIG_CENTRO_REMOTE": self.crudo,
            "RCLONE_CONFIG_CENTRO_PASSWORD": self._clave_ofuscada,
            "RCLONE_CONFIG_CENTRO_PASSWORD2": self._sal_ofuscada,
            "RCLONE_CONFIG_CENTRO_FILENAME_ENCRYPTION": "standard",
            "RCLONE_CONFIG_CENTRO_DIRECTORY_NAME_ENCRYPTION": "true",
        })
        if self.crudo is None:   # v2.18: tareas solo entre carpetas, sin conectar con el NAS
            env = {k: v for k, v in env.items() if not k.startswith("RCLONE_CONFIG_CENTRO")}
        return env

    def olvidar_clave(self):
        """Al cerrar: borrar de memoria lo que se pueda (Python no garantiza el borrado total)."""
        self._clave_ofuscada = None
        self._sal_ofuscada = None
        self._pass_centro = None

    # ---------------- ejecutar rclone ----------------
    @staticmethod
    def leer_progreso(fase, linea):
        """v2.3: línea JSON de rclone con "stats" → dict de progreso (None si no lo es)."""
        if not linea.startswith("{") or '"stats"' not in linea:
            return None
        try:
            s = json.loads(linea)["stats"]
        except Exception:
            return None
        verif = fase.startswith("Verific")
        return {"fase": fase, "bytes": s.get("bytes", 0), "total_bytes": s.get("totalBytes", 0),
                "archivos": s.get("checks" if verif else "transfers", 0),
                "total_archivos": s.get("totalChecks" if verif else "totalTransfers", 0),
                "velocidad": s.get("speed", 0) or 0, "eta": s.get("eta")}

    MAX_LINEAS_REGISTRO = 5000   # v2.16: de ahí en adelante no se apunta archivo por archivo (sí avisos y errores)

    def _rclone(self, args, permitir_codigos=(0,), fase=None, callado=False):
        if self._clave_ofuscada is None:
            raise RuntimeError("Programa bloqueado: vuelve a abrirlo con la contraseña.")
        orden = [self.rclone] + args
        if fase:  # v2.3: rclone habla en JSON y da estadísticas cada segundo (barra de progreso real)
            orden += ["--use-json-log", "--stats", "1s", "--stats-log-level", "NOTICE"]
        self.registro("rclone " + " ".join(a if "CENTRO" not in a else a for a in args))
        self.proceso = subprocess.Popen(orden, env=self._entorno(), stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                        errors="replace", creationflags=_sin_ventana())
        salida, n_info = [], 0
        for linea in self.proceso.stdout:
            linea = linea.rstrip()
            if fase and linea.startswith("{"):
                pr = self.leer_progreso(fase, linea)
                if pr is not None:
                    if self.progreso:
                        try:
                            self.progreso(pr)
                        except Exception:
                            pass
                    continue
                try:
                    j = json.loads(linea)
                    linea = f"{j.get('level', '').upper()}: {j.get('msg', '').strip()}" + (
                        f" ({j['object']})" if j.get("object") and j["object"] not in j.get("msg", "") else "")
                except Exception:
                    pass
            if fase and linea.startswith("INFO:"):
                n_info += 1
                if n_info > self.MAX_LINEAS_REGISTRO:
                    if n_info == self.MAX_LINEAS_REGISTRO + 1:
                        self.registro("  (muchos archivos: sigo sin apuntarlos uno a uno)")
                    continue
            salida.append(linea)
            if linea and not (callado and ("NOTICE" in linea or "INFO" in linea)):
                self.registro("  " + linea)
        codigo = self.proceso.wait()
        self.proceso = None
        if self.cancelado:
            raise RuntimeError("Cancelado.")
        if codigo not in permitir_codigos:
            raise RuntimeError(f"rclone terminó con código {codigo}")
        return codigo, "\n".join(salida)

    def rclone_simple(self, args):
        """v2.4: rclone sin volcar la salida al registro (listas grandes del catálogo). Devuelve (código, salida, error)."""
        if self._clave_ofuscada is None:
            raise RuntimeError("Programa bloqueado: vuelve a abrirlo con la contraseña.")
        self.proceso = subprocess.Popen([self.rclone] + args, env=self._entorno(), stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                        creationflags=_sin_ventana())
        out, err = self.proceso.communicate()
        codigo = self.proceso.returncode
        self.proceso = None
        if self.cancelado:
            raise RuntimeError("Cancelado.")
        return codigo, out or "", err or ""

    def cortar(self):
        """Corta lo que esté haciendo rclone (apagado, botón Parar, VPN caída)."""
        self.cancelado = True
        p = self.proceso
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(15)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass

    # ---------------- comprobaciones de seguridad ----------------
    @staticmethod
    def origen_valido(ruta):
        if not os.path.isdir(ruta):
            return False, f"El origen {ruta} no existe o no está montado."
        try:
            with os.scandir(ruta) as it:
                hay = any(e.name != CARPETA_VERSIONES_LOCAL for e in it)
        except OSError as e:
            return False, f"No puedo leer {ruta}: {e}"
        if not hay:
            return False, f"El origen {ruta} está VACÍO: no se toca nada (freno de seguridad)."
        return True, ""

    def _filtros(self, trabajo):
        reglas = list(EXCLUSIONES_BASICAS)
        if trabajo.get("modo_pc_completo"):
            reglas += EXCLUSIONES_PC_COMPLETO
        if trabajo.get("excluir_grandes"):
            reglas += EXCLUSIONES_GRANDES_OPCIONALES
        reglas += trabajo.get("exclusiones_extra", [])
        f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
        for r in reglas:
            f.write("- " + r + "\n")
        f.close()
        return f.name

    def _limite_velocidad(self, trabajo):
        pct = self.config.get("no_saturar_porcentaje")
        if not (self.config.get("no_saturar") and pct):
            return []
        mbps = self.medir_velocidad()
        if not mbps:
            return []
        limite = max(0.5, mbps * pct / 100.0)
        self.registro(f"No saturar: medido {mbps:.1f} MB/s -> límite {limite:.1f} MB/s ({pct} %)")
        return ["--bwlimit", f"{limite:.1f}M"]

    def medir_velocidad(self, megas=8):
        """Sube un archivo de prueba al TrueNAS y mide MB/s. Lo borra después."""
        try:
            d = tempfile.mkdtemp()
            p = os.path.join(d, "prueba_velocidad.bin")
            with open(p, "wb") as fh:
                fh.write(os.urandom(megas * 1024 * 1024))
            t0 = time.time()
            self._rclone(["copyto", p, "centro:_prueba_velocidad.bin", "-q"])
            seg = max(0.05, time.time() - t0)
            self._rclone(["deletefile", "centro:_prueba_velocidad.bin", "-q"], permitir_codigos=(0, 3, 4))
            shutil.rmtree(d, ignore_errors=True)
            return megas / seg
        except Exception as e:
            self.registro(f"No pude medir la velocidad: {e}")
            return None

    # ---------------- trabajos ----------------
    def ejecutar(self, trabajo, forzar_borrados=False):
        """Lanza un trabajo. Devuelve un resumen (dict). Lanza FrenoActivado si hay que preguntar."""
        self.cancelado = False
        if not self.ruta_centro:
            self.conectar()
        origen = trabajo.get("origen", "")
        if trabajo.get("tipo") != "replica_cifrada":
            ok, motivo = self.origen_valido(origen)
            if not ok:
                raise FrenoActivado(motivo)
        nombre = trabajo["nombre"]
        destino = f"centro:{trabajo.get('carpeta_centro', nombre)}"
        sello = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        version_centro = f"centro:{NOMBRE_VERSIONES}/{sello}/{trabajo.get('carpeta_centro', nombre)}"
        filtros = self._filtros(trabajo)
        largos = []
        if trabajo.get("tipo") != "replica_cifrada":
            largos = self._nombres_largos(origen, filtros)
        limite = self._limite_velocidad(trabajo)
        max_borrar = int(trabajo.get("max_borrar_porcentaje", self.config.get("max_borrar_porcentaje", 10)))
        comunes = ["--color", "NEVER", "--filter-from", filtros,
                   "-v", "--retries", "3", "--low-level-retries", "10"] + limite
        paralelo = int(self.config.get("transferencias", 0) or 0)
        if paralelo:  # v2.16: carpetas con muchísimos archivos pequeños (sin elegir nada, lo de siempre: 4)
            comunes += ["--transfers", str(min(paralelo, 32)), "--checkers", str(min(max(paralelo, 8), 32))]
        t0 = time.time()
        escritor = None
        try:
            if trabajo.get("tipo") == "replica_cifrada":
                return self._replica(trabajo, comunes, max_borrar, forzar_borrados, t0)
            if self.config.get("catalogo", True):
                # v2.4: lista del origen ANTES de copiar (mismos filtros); se sube al terminar y verificar
                import catalogo
                try:
                    escritor = catalogo.Escritor(self, trabajo, origen, filtros, sello)
                    self.registro(f"Catálogo: {escritor.antes()} archivos en el origen.")
                except Exception as e:
                    self.registro(f"AVISO: catálogo sin hacer en esta pasada ({e}); la copia sigue.")
                    escritor = None
            if trabajo.get("tipo", "copia") == "sincronizar":
                resumen = self._bisync(trabajo, origen, destino, version_centro, sello, comunes,
                                       max_borrar, forzar_borrados)
            else:
                resumen = self._copia(origen, destino, version_centro, comunes, max_borrar, forzar_borrados)
            nuevos = resumen.pop("_nuevos", None)
            if trabajo.get("verificar", True):
                previo = (self.leer_estado().get(nombre) or {}).get("verificacion_completa")
                if nuevos is not None and not self._toca_verificar_todo(previo):
                    self.registro(f"Verificando lo que ha cambiado: {len(nuevos)} archivo(s) (la copia entera, cada "
                                  f"{self.config['verificar_todo_cada_dias']} días; última: {previo[:10]})…")
                    if nuevos:
                        self._verificar(origen, destino, filtros, solo=nuevos)
                    resumen["verificacion_completa"] = previo
                else:
                    self.registro("Verificando (compara el contenido real con lo guardado cifrado)…")
                    self._verificar(origen, destino, filtros)
                    resumen["verificacion_completa"] = datetime.datetime.now().isoformat(timespec="seconds")
                resumen["verificado"] = True
            if largos:
                resumen["nombres_largos"] = self._guardar_largos(largos, trabajo.get("carpeta_centro", nombre), sello)
            if escritor and resumen.get("verificado"):
                try:
                    resumen["catalogo"] = list(escritor.despues())
                except Exception as e:
                    if self.cancelado:
                        raise
                    self.registro(f"AVISO: la copia está bien, pero el catálogo no se pudo subir ({e}).")
        finally:
            try:
                os.unlink(filtros)
            except OSError:
                pass
        resumen.update({"trabajo": nombre, "fecha": datetime.datetime.now().isoformat(timespec="seconds"),
                        "segundos": round(time.time() - t0), "ruta_centro": self.ruta_centro, "ok": True})
        self.guardar_estado(nombre, resumen)
        return resumen

    # ---------------- nombres demasiado largos para el TrueNAS ----------------
    # v2.0.2: el recurso «copias» admite como mucho 214 bytes por nombre (medido el 2026-12-01) y el nombre
    # cifrado ocupa ~1,6 veces el original (base32): los originales de más de 127 bytes NO caben y rclone
    # fallaba el trabajo entero. Ahora se excluyen de la copia normal, se avisa y se guardan dentro de un ZIP
    # (cifrado igual que todo) en centro:_nombres_largos/<carpeta>/<fecha>.zip. Restaurar: abrir ese ZIP.
    _ANCHO = str.maketrans({"：": ":", "？": "?", "＊": "*", "＜": "<", "＞": ">",
                            "｜": "|", "＂": '"'})

    def _bytes_cifrado(self, nombre):
        n = len(nombre.encode("utf-8"))
        return -(-((n // 16 + 1) * 16) * 8 // 5)

    def _nombres_largos(self, origen, filtros):
        limite = int(self.config.get("limite_nombre_centro", 214))
        esc = lambda s: "".join("\\" + c if c in "*?[]{}\\" else c for c in s)
        base = ("\\\\?\\" + os.path.abspath(origen)) if os.name == "nt" and not origen.startswith("\\\\") else origen
        lineas, archivos = [], []
        for raiz, dirs, fs in os.walk(base):
            rel = os.path.relpath(raiz, base).replace("\\", "/")
            rel = "" if rel == "." else rel + "/"
            for d in list(dirs):
                if self._bytes_cifrado(d) > limite:
                    dirs.remove(d)
                    lineas.append("- /" + esc((rel + d).translate(self._ANCHO)) + "/**")
                    for r2, _x, f2 in os.walk(os.path.join(raiz, d)):
                        archivos += [(os.path.join(r2, f), os.path.relpath(os.path.join(r2, f), base).replace("\\", "/"))
                                     for f in f2]
            for f in fs:
                if self._bytes_cifrado(f) > limite:
                    lineas.append("- /" + esc((rel + f).translate(self._ANCHO)))
                    archivos.append((os.path.join(raiz, f), rel + f))
        if lineas:
            # las exclusiones van DELANTE de las demás reglas
            previo = open(filtros, encoding="utf-8").read()
            with open(filtros, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lineas) + "\n" + previo)
            self.registro(f"AVISO: {len(archivos)} archivos tienen un nombre demasiado largo para el TrueNAS cifrado: "
                          "van dentro de un ZIP en _nombres_largos (ver informe).")
        return archivos

    def _fichero_largos(self):
        return os.path.join(os.path.dirname(self.fichero_estado), "nombres_largos.json")

    def _leer_largos(self):
        try:
            with open(self._fichero_largos(), encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    @staticmethod
    def huella_largos(lineas):
        return hashlib.sha256("\n".join(sorted(lineas)).encode("utf-8", "surrogatepass")).hexdigest()

    def largos_sin_cambios(self, carpeta, huella):
        """v2.18.2: True si el último ZIP de esta carpeta llevaba exactamente lo mismo y sigue en el NAS."""
        previo = self._leer_largos().get(carpeta) or {}
        if huella == "incompleto" or previo.get("huella") != huella or not previo.get("zip"):
            return False
        _, salida = self._rclone(["lsf", f"centro:_nombres_largos/{carpeta}/{previo['zip']}", "-q"],
                                 permitir_codigos=(0, 3), callado=True)
        return previo["zip"] in salida

    def _guardar_largos(self, archivos, carpeta, sello, huella=None):
        import zipfile
        if huella is None:
            huella = self.huella_largos([f"{rel}\t{os.path.getsize(p)}\t{os.stat(p).st_mtime_ns}" for p, rel in archivos])
        if self.largos_sin_cambios(carpeta, huella):
            self.registro(f"Nombres largos sin cambios ({len(archivos)} archivos): vale el ZIP que ya está en el NAS.")
            return len(archivos)
        d = tempfile.mkdtemp()
        z = os.path.join(d, f"{sello}.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p, rel in archivos:
                zf.write(p, rel)
        self._rclone(["copyto", z, f"centro:_nombres_largos/{carpeta}/{sello}.zip", "-q"])
        self._verificar_un(z, f"centro:_nombres_largos/{carpeta}/{sello}.zip")
        shutil.rmtree(d, ignore_errors=True)
        est = self._leer_largos()
        est[carpeta] = {"huella": huella, "zip": f"{sello}.zip"}
        tmp = self._fichero_largos() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(est, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self._fichero_largos())
        return len(archivos)

    def _verificar_un(self, local, remoto):
        d = tempfile.mkdtemp()
        try:
            self._rclone(["copyto", remoto, os.path.join(d, "v.zip"), "-q"])
            h = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
            if h(local) != h(os.path.join(d, "v.zip")):
                raise RuntimeError("El ZIP de nombres largos no coincide al releerlo del TrueNAS.")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def _toca_verificar_todo(self, ultima):
        """v2.16: ¿hay que volver a comprobar la copia ENTERA? Sí siempre, salvo que en Ajustes se haya elegido
        «solo lo nuevo» y la última comprobación entera tenga menos de esos días."""
        dias = int(self.config.get("verificar_todo_cada_dias", 0) or 0)
        if not dias or not ultima:
            return True
        try:
            return datetime.datetime.now() - datetime.datetime.fromisoformat(ultima) >= datetime.timedelta(days=dias)
        except ValueError:
            return True

    def _verificar(self, origen, destino, filtros, solo=None):
        """v2.0.2: con usuario SMB (backend «smb» de rclone) el TrueNAS no da hashes y «cryptcheck» falla
        («does not support any hashes»). En ese caso se usa «check --download»: baja cada archivo, lo
        descifra en memoria y lo compara byte a byte con el original (más lento, igual de fiable).
        Con ruta UNC normal (backend local) sigue usándose cryptcheck."""
        reglas, lista = ["--filter-from", filtros], None
        if solo is not None:   # v2.16: solo estos archivos
            f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8", newline="\n")
            f.write("\n".join(solo) + "\n")
            f.close()
            lista = f.name
            reglas = ["--files-from-raw", lista]
        try:
            if self.usuario_centro:
                self.registro("  (centro SMB sin hashes: verificación descargando y comparando byte a byte)")
                self._rclone(["check", origen, destino, "--one-way", "--download"] + reglas, fase="Verificando")
            else:
                self._rclone(["cryptcheck", origen, destino, "--one-way"] + reglas, fase="Verificando")
        finally:
            if lista:
                try:
                    os.unlink(lista)
                except OSError:
                    pass

    def _contar_borrados(self, args_prueba):
        """Hace un ensayo (--dry-run) y cuenta cuántos archivos se borrarían."""
        _, salida = self._rclone(args_prueba + ["--dry-run", "-v"], permitir_codigos=(0, 1, 7), callado=True)
        borrados = sum(1 for l in salida.splitlines() if "Skipped delete" in l or "Skipped move" in l
                       or "would delete" in l.lower())
        return borrados

    def _total_destino(self, destino):
        try:
            _, salida = self._rclone(["size", destino, "--json", "-q"], permitir_codigos=(0, 3))
            return json.loads(salida.strip().splitlines()[-1]).get("count", 0)
        except Exception:
            return 0

    def _copia(self, origen, destino, version_centro, comunes, max_borrar, forzar):
        args = ["sync", origen, destino, "--backup-dir", version_centro] + comunes
        if not forzar:
            total = self._total_destino(destino)
            borrados = self._contar_borrados(args)
            if total and borrados > self.min_archivos_freno and borrados * 100 / total > max_borrar:
                raise FrenoActivado(f"Esta copia movería a versiones {borrados} de {total} archivos "
                                    f"(> {max_borrar} %). Revisa el origen; si es correcto, pulsa «Forzar».")
        nuevos = None
        if int(self.config.get("verificar_todo_cada_dias", 0) or 0):
            f = tempfile.NamedTemporaryFile(suffix=".txt", delete=False)
            f.close()
            try:
                self._rclone(args + ["--combined", f.name], fase="Copiando")
                # «+» no estaba en el TrueNAS, «*» era distinto
                nuevos = [l[2:] for l in open(f.name, encoding="utf-8").read().split("\n") if l[:2] in ("+ ", "* ")]
            finally:
                try:
                    os.unlink(f.name)
                except OSError:
                    pass
        else:
            self._rclone(args, fase="Copiando")
        return {"tipo": "copia", "_nuevos": nuevos}

    def _bisync(self, trabajo, origen, destino, version_centro, sello, comunes, max_borrar, forzar):
        dir_bisync = os.path.join(self.dir_estado, "bisync")
        os.makedirs(dir_bisync, exist_ok=True)
        args = ["bisync", origen, destino,
                # Versiones solo en el TrueNAS: lo que se borra o se pisa en cualquier aparato ya pasó
                # antes por el centro, y allí se guarda con fecha (--backup-dir2).
                "--backup-dir2", version_centro,
                "--conflict-resolve", "none", "--conflict-loser", "num",
                "--resilient", "--recover", "--max-delete", str(max_borrar),
                "--workdir", dir_bisync, "--create-empty-src-dirs"] + comunes
        if forzar:
            args.append("--force")
        self._rclone(["mkdir", destino, "-q"])  # la primera vez la carpeta del centro no existe
        codigo, salida = self._rclone(args, permitir_codigos=(0, 1, 2, 7))
        if codigo != 0:
            low = salida.lower()
            if "too many deletes" in low:
                m = re.search(r"(\d+) of (\d+)", salida)
                n, total = (int(m.group(1)), int(m.group(2))) if m else (None, None)
                if n is not None and n <= self.min_archivos_freno:
                    self.registro(f"Borra {n} de {total}: pocos archivos, sigue sin preguntar.")
                    self._rclone(args + ["--force"])
                    return {"tipo": "sincronizar"}
                raise FrenoActivado(f"La sincronización iba a borrar {n} de {total} archivos "
                                    f"(> {max_borrar} %): parada. Si es correcto, pulsa «Forzar».")
            if "--resync" in low or "cannot find prior" in low or "must run --resync" in low:
                self.registro("Primera vez (o estado perdido): sincronización inicial que JUNTA los dos lados, sin borrar nada.")
                self._rclone(args + ["--resync", "--resync-mode", "newer"])
            else:
                raise RuntimeError(f"bisync terminó con código {codigo}")
        return {"tipo": "sincronizar"}

    def _replica(self, trabajo, comunes, max_borrar, forzar, t0):
        """Disco externo: copia EXACTA de lo cifrado del TrueNAS (incluidas las versiones).
        En el disco todo queda cifrado igual que en el NAS; se abre con la misma contraseña maestra."""
        destino = trabajo["destino"]
        if not os.path.isdir(os.path.dirname(destino.rstrip("\\/")) or destino):
            raise FrenoActivado(f"El disco de destino {destino} no está conectado.")
        os.makedirs(destino, exist_ok=True)
        args = ["sync", self.crudo, destino, "--color", "NEVER", "-v", "--stats", "30s",
                "--stats-one-line", "--retries", "3"]
        if not forzar:
            if self.usuario_centro:
                _, lista = self._rclone(["lsf", self.crudo, "-q"], permitir_codigos=(0, 3))
                ok = bool(lista.strip())
            else:
                ok, _ = self.origen_valido(self.crudo)
            if not ok:
                raise FrenoActivado("El TrueNAS sale vacío: no se replica nada (freno de seguridad).")
            total = len([1 for _r, _d, fs in os.walk(destino) for _f in fs])
            borrados = self._contar_borrados(args)
            if total and borrados > self.min_archivos_freno and borrados * 100 / total > max_borrar:
                raise FrenoActivado(f"La réplica borraría {borrados} de {total} archivos del disco. "
                                    "Si es correcto, pulsa «Forzar».")
        self._rclone(args)
        resumen = {"tipo": "replica_cifrada", "trabajo": trabajo["nombre"], "ok": True,
                   "fecha": datetime.datetime.now().isoformat(timespec="seconds"),
                   "segundos": round(time.time() - t0), "ruta_centro": self.ruta_centro}
        self.guardar_estado(trabajo["nombre"], resumen)
        return resumen

    # ---------------- restaurar ----------------
    def listar_versiones(self, carpeta_centro, con_error=False):
        """Devuelve las fechas de _versiones que contienen esa carpeta (más reciente primero).
        Con carpeta vacía devuelve todas. Con con_error=True un fallo de rclone no se confunde con «no hay días»."""
        if not self.ruta_centro:
            self.conectar()
        carpeta = carpeta_centro.strip("/\\").replace("\\", "/")
        args = ["lsf", f"centro:{NOMBRE_VERSIONES}", "--dirs-only", "-q"]
        if carpeta:  # cada línea es «fecha/carpeta/...»: hay que bajar hasta la carpeta de esa copia
            args += ["-R", "--max-depth", str(carpeta.count("/") + 2)]
        try:
            _, salida = self._rclone(args, permitir_codigos=(0, 3))
        except RuntimeError:
            if con_error:
                raise
            return []
        rutas = [l.strip("/") for l in salida.splitlines() if l.strip()]
        if carpeta:
            rutas = [r.split("/", 1)[0] for r in rutas
                     if r.partition("/")[2].casefold() == carpeta.casefold()]
        return sorted(set(rutas), reverse=True)

    def restaurar(self, carpeta_centro, destino_local, version=None, ruta_dentro=""):
        """Copia del TrueNAS a una carpeta local (nunca pisa: si existe, rclone no borra nada)."""
        if not self.ruta_centro:
            self.conectar()
        origen = f"centro:{carpeta_centro}" if not version else f"centro:{NOMBRE_VERSIONES}/{version}/{carpeta_centro}"
        if ruta_dentro:
            origen += "/" + ruta_dentro.strip("/\\").replace("\\", "/")
        os.makedirs(destino_local, exist_ok=True)
        self._rclone(["copy", origen, destino_local, "--ignore-existing", "-v"], fase="Restaurando")
        return destino_local

    # ---------------- limpieza de versiones viejas ----------------
    def limpiar_versiones(self, dias):
        """Borra en el TrueNAS las versiones de más de N días."""
        if not self.ruta_centro:
            self.conectar()
        limite = datetime.datetime.now() - datetime.timedelta(days=int(dias))
        borradas = []
        for f in self.listar_versiones(""):
            try:
                fecha = datetime.datetime.strptime(f, "%Y-%m-%d_%H%M%S")
            except ValueError:
                continue
            if fecha < limite:
                self._rclone(["purge", f"centro:{NOMBRE_VERSIONES}/{f}", "-q"])
                borradas.append(f)
        return borradas

    def caducar_versiones(self, anios):
        """v2.6: SOLO si el usuario eligió un plazo (1/2/5 años) en Ajustes. Borra las
        _versiones/<sello> de más de N años y lo apunta en el catálogo como «caducado» (la barra de tiempo ya no las
        ofrece). Por defecto (0) se guardan PARA SIEMPRE y esto no hace nada."""
        anios = int(anios or 0)
        if anios not in (1, 2, 5):
            return []
        borradas = self.limpiar_versiones(int(anios * 365.25))
        if borradas and self.config.get("catalogo", True):
            import catalogo
            catalogo.escribir_eliminado(lambda p, r: self._rclone(["copyto", p, r, "-q"]), f"centro:{catalogo.CARPETA}",
                                        [{"tipo": "caducado", "v": v} for v in borradas])
        return borradas

    def escalonar_versiones(self, ahora=None):
        """v2.16: deja TODAS las versiones del último mes, una al mes hasta los 6 meses y una cada 6 meses para
        siempre (ver escalones.py). Una versión que se quita no se borra sin más: lo que solo estaba en ella pasa a la
        anterior que se queda, para que las fechas que se conservan se puedan recuperar ENTERAS."""
        import escalones
        ahora = ahora or datetime.datetime.now()
        plan = escalones.plan(self.listar_versiones(""), ahora)
        if plan and self.config.get("catalogo", True):
            # primero se apunta y luego se mueve: si se corta a medias, la siguiente pasada termina el trabajo.
            # «caducado» es para las apps que no conocen «fusionado» (móvil hasta la 1.3.5): no ofrecen esas fechas.
            import catalogo
            catalogo.escribir_eliminado(lambda p, r: self._rclone(["copyto", p, r, "-q"]), f"centro:{catalogo.CARPETA}",
                                        [x for v, a in plan for x in ({"tipo": "caducado", "v": v},
                                                                      {"tipo": "fusionado", "v": v, "a": a})])
        for v, a in plan:
            if self.cancelado:
                break
            de, para = f"centro:{NOMBRE_VERSIONES}/{v}", f"centro:{NOMBRE_VERSIONES}/{a}"
            self._rclone(["move", de, para, "--ignore-existing", "-q"])
            self._rclone(["purge", de, "-q"], permitir_codigos=(0, 3))
        zips = 0
        _, salida = self._rclone(["lsf", "-R", "--files-only", "centro:_nombres_largos", "-q"], permitir_codigos=(0, 3))
        for ruta in escalones.zips_que_sobran([l.strip() for l in salida.splitlines() if l.strip()], ahora):
            if self.cancelado:
                break
            self._rclone(["deletefile", f"centro:_nombres_largos/{ruta}", "-q"])
            zips += 1
        return [v for v, _a in plan], zips

    # ---------------- estado / panel ----------------
    def leer_estado(self):
        try:
            with open(self.fichero_estado, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def guardar_estado(self, nombre, resumen):
        est = self.leer_estado()
        vieja = (est.get(nombre) or {}).get("verificacion_completa")
        if vieja and not resumen.get("verificacion_completa"):
            resumen = dict(resumen, verificacion_completa=vieja)   # v2.16: una pasada fallida no pierde la fecha
        est[nombre] = resumen
        tmp = self.fichero_estado + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(est, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.fichero_estado)


def expandir_pc_completo(trabajo):
    """«PC completo sin morralla»: un subtrabajo por raíz (tu carpeta de usuario + cada disco fijo
    que no sea el del sistema). Siempre en modo «copia» (solo hacia el TrueNAS)."""
    raices = []
    perfil = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    raices.append(("usuario", perfil))
    if os.name == "nt":
        import ctypes
        sistema = os.environ.get("SystemDrive", "C:").upper()
        mascara = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mascara & (1 << i):
                letra = chr(65 + i) + ":"
                if letra.upper() == sistema:
                    continue
                if ctypes.windll.kernel32.GetDriveTypeW(letra + "\\") == 3:  # DRIVE_FIXED
                    # v2.7: los volúmenes VeraCrypt montados (E:, S:, L:…) NO entran en «PC completo»: tienen su
                    # propio trabajo (si no, se copiarían dos veces, o se copiaría el disco de copias)
                    try:
                        import veracrypt
                        if veracrypt.es_veracrypt(letra):
                            continue
                    except Exception:
                        pass
                    raices.append(("disco_" + letra[0], letra + "\\"))
    for extra in trabajo.get("excluir_raices", []):
        raices = [r for r in raices if r[1].rstrip("\\").upper() != extra.rstrip("\\").upper()]
    base = trabajo.get("carpeta_centro", "PC_completo")
    sub = []
    for nombre, ruta in raices:
        t = dict(trabajo)
        t.update({"nombre": f"{trabajo['nombre']} · {nombre}", "origen": ruta, "tipo": "copia",
                  "carpeta_centro": f"{base}/{nombre}", "modo_pc_completo": True})
        sub.append(t)
    return sub


def lista_programas_instalados(destino_carpeta):
    """Guarda la lista de programas instalados (winget export) dentro del origen, para que viaje con la copia."""
    if os.name != "nt":
        return None
    os.makedirs(destino_carpeta, exist_ok=True)
    f = os.path.join(destino_carpeta, "programas_instalados_winget.json")
    try:
        subprocess.run(["winget", "export", "-o", f, "--accept-source-agreements"],
                       capture_output=True, timeout=300, creationflags=_sin_ventana())
        return f if os.path.isfile(f) else None
    except Exception:
        return None
