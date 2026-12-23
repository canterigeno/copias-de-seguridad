"""
navegador.py — «Ver mis copias».

Navega por el TrueNAS con TU usuario. Las carpetas que se abren con la contraseña de cifrado (mismo esquema que el
móvil y el PC: rclone crypt con la sal fija) se enseñan DESCIFRADAS, con sus nombres reales. Así se ven TODAS las
copias del mismo esquema: las de este PC, las de otros PCs y las del móvil.
Desde aquí se puede abrir un archivo, guardarlo donde se quiera o restaurar una carpeta entera (siempre a una
carpeta NUEVA: nunca se pisa nada) con comprobación byte a byte.
Los contenedores VeraCrypt (E:, el pen) no se descifran aquí: se guardan y se abren con VeraCrypt.

Una «ruta» es (claro, raiz, dentro):
  claro  = camino en claro dentro del recurso hasta la carpeta actual (fuera de una copia)
  raiz   = camino (en claro) de la carpeta cifrada que se está viendo, o None si no estamos dentro de una copia
  dentro = camino descifrado dentro de esa copia
"""
import json
import os
import re
import subprocess

from motor import SAL_FIJA, ofuscar, ruta_rclone, _sin_ventana
import conexion

VERACRYPT = re.compile(r"(?i).*\.(hc|tc|vc)$|.*veracrypt.*")
MENSAJE_VERACRYPT = ("Es un contenedor VeraCrypt (un disco cifrado guardado entero como un archivo). No se descifra "
                     "aquí: guárdalo en el PC y ábrelo con VeraCrypt («Montar») con tu contraseña de VeraCrypt.")


def es_veracrypt(nombre):
    return bool(VERACRYPT.match(nombre or ""))


class Elemento:
    __slots__ = ("nombre", "dir", "tam", "fecha", "copia", "otra_clave")

    def __init__(self, nombre, dir, tam=0, fecha="", copia=False, otra_clave=False):
        self.nombre, self.dir, self.tam, self.fecha = nombre, dir, tam, fecha
        self.copia, self.otra_clave = copia, otra_clave

    def __repr__(self):
        return f"Elemento({self.nombre!r}, dir={self.dir}, copia={self.copia}, otra={self.otra_clave})"


def _parece_cifrado(nombre):
    # nombres de rclone crypt «standard»: base32 en minúsculas de 16·k bytes -> 26 caracteres o más [a-v0-9]
    return len(nombre) >= 26 and all(c in "abcdefghijklmnopqrstuv0123456789" for c in nombre)


class Navegador:
    def __init__(self, direcciones, usuario, contrasena_centro, maestra, rclone=None, espera=4.0):
        self.rclone = rclone or ruta_rclone()
        self.direcciones = [conexion.limpiar_direccion(d) for d in direcciones if conexion.limpiar_direccion(d)]
        self.usuario = (usuario or "").strip()
        self._pass = ofuscar(self.rclone, contrasena_centro) if contrasena_centro else ""
        self._maestra = ofuscar(self.rclone, maestra)
        self._sal = ofuscar(self.rclone, SAL_FIJA)
        self.espera = espera
        self.host = None
        self.proceso = None
        self.cache_tipo = {}

    # ---------------- bajo nivel ----------------
    def _entorno(self, recurso, raiz):
        env = dict(os.environ)
        env.update({
            "RCLONE_CONFIG": "NUL" if os.name == "nt" else os.devnull,
            "RCLONE_CONFIG_NAS_TYPE": "smb", "RCLONE_CONFIG_NAS_HOST": self.host or "",
            "RCLONE_CONFIG_NAS_USER": self.usuario, "RCLONE_CONFIG_NAS_PASS": self._pass,
            "RCLONE_CONFIG_COPIA_TYPE": "crypt",
            "RCLONE_CONFIG_COPIA_REMOTE": f"nas:{recurso}" + (f"/{raiz}" if raiz else ""),
            "RCLONE_CONFIG_COPIA_PASSWORD": self._maestra, "RCLONE_CONFIG_COPIA_PASSWORD2": self._sal,
            "RCLONE_CONFIG_COPIA_FILENAME_ENCRYPTION": "standard", "RCLONE_CONFIG_COPIA_DIRECTORY_NAME_ENCRYPTION": "true",
        })
        return env

    def _rc(self, recurso, raiz, *args, tiempo=None):
        if self._maestra is None:
            raise RuntimeError("Programa bloqueado: vuelve a abrirlo con la contraseña.")
        self.proceso = subprocess.Popen([self.rclone, *args, "--contimeout", "10s", "--timeout", "60s"],
                                        env=self._entorno(recurso, raiz), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, encoding="utf-8", errors="replace", creationflags=_sin_ventana())
        try:
            out, err = self.proceso.communicate(timeout=tiempo)
        except subprocess.TimeoutExpired:
            self.proceso.kill()
            out, err = self.proceso.communicate()
            return 124, out or "", "tiempo agotado"
        codigo = self.proceso.returncode
        self.proceso = None
        return codigo, out or "", err or ""

    def parar(self):
        p = self.proceso
        if p and p.poll() is None:
            p.kill()

    def olvidar(self):
        self._pass = self._maestra = self._sal = None

    @staticmethod
    def _remoto(recurso, claro, raiz, dentro):
        if raiz is None:
            return f"nas:{recurso}" + (f"/{claro}" if claro else "")
        return "copia:" + (dentro or "")

    # ---------------- conectar ----------------
    def conectar(self):
        vivas = [d for d in self.direcciones if conexion.responde(d, 445, self.espera)]
        if not vivas:
            raise conexion.ErrorConexion("No llego al TrueNAS (" + ", ".join(self.direcciones) +
                                         "). ¿Estás en casa o con la VPN?")
        self.host = vivas[0]
        return self.host

    def recursos(self, reservados=()):
        """Recursos que ve el usuario. Los reservados salen, pero no se abren."""
        if not self.host:
            self.conectar()
        codigo, out, err = self._rc("", None, "lsjson", "nas:", "--dirs-only", tiempo=60)
        if codigo != 0:
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(err))
        res = []
        for x in sorted(json.loads(out or "[]"), key=lambda x: x["Name"].lower()):
            n = x["Name"]
            if n.endswith("$"):
                continue
            if n.lower() in [r.lower() for r in reservados]:
                res.append((n, False))
                continue
            c, _o, _e = self._rc(n, None, "lsf", f"nas:{n}", "--max-depth", "1", "--dirs-only", tiempo=30)
            if c == 0:
                res.append((n, True))
        return res

    # ---------------- listar ----------------
    def listar(self, recurso, claro="", raiz=None, dentro=""):
        """Lista una carpeta. Fuera de una copia marca qué subcarpetas son copias que se abren con esta contraseña."""
        if not self.host:
            self.conectar()
        codigo, out, err = self._rc(recurso, raiz, "lsjson", self._remoto(recurso, claro, raiz, dentro),
                                    "--max-depth", "1", "--no-mimetype", tiempo=120)
        if codigo != 0:
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(err))
        res = []
        for x in json.loads(out[out.find("["):] if "[" in out else "[]"):
            if raiz is not None and not dentro and x["Name"] in ("_catalogo", "_llavero"):
                continue  # v2.4: el catálogo es interno (se ve con «Buscar y últimos»); v2.9: el llavero también
            e = Elemento(x["Name"], bool(x.get("IsDir")), max(0, int(x.get("Size") or 0)),
                         (x.get("ModTime") or "")[:16].replace("T", " "))
            if raiz is None and e.dir:
                tipo = self.tipo_copia(recurso, (claro + "/" if claro else "") + e.nombre)
                e.copia, e.otra_clave = tipo == 1, tipo == 2
            res.append(e)
        res.sort(key=lambda e: (not e.dir, e.nombre.lower()))
        return res

    def tipo_copia(self, recurso, camino):
        """0 = carpeta normal; 1 = copia que se abre con esta contraseña; 2 = cifrada con OTRA contraseña."""
        clave = (recurso, camino)
        if clave in self.cache_tipo:
            return self.cache_tipo[clave]
        c1, crudo, _e = self._rc(recurso, None, "lsf", f"nas:{recurso}/{camino}", "--max-depth", "1", tiempo=60)
        nombres = [l.strip().rstrip("/") for l in crudo.splitlines() if l.strip()]
        tipo = 0
        if c1 == 0 and nombres:
            c2, claro, _e = self._rc(recurso, camino, "lsf", "copia:", "--max-depth", "1", tiempo=60)
            if c2 == 0 and any(l.strip() for l in claro.splitlines()):
                tipo = 1
            elif all(_parece_cifrado(n) for n in nombres):
                tipo = 2
        self.cache_tipo[clave] = tipo
        return tipo

    # ---------------- v2.4: catálogo común ----------------
    def lectores(self, recurso, cache_base, profundidad=2, base=""):
        """Busca en el recurso, desde la carpeta «base» (en claro) y hasta «profundidad» niveles, las copias que se
        abren con esta contraseña y tienen catálogo; devuelve un catalogo.Lector por aparato, ya actualizado (solo
        baja lo nuevo a «cache_base»)."""
        import catalogo
        if not self.host:
            self.conectar()
        res, pendientes = [], [(base.strip("/"), 0)]
        while pendientes:
            claro, nivel = pendientes.pop(0)
            for e in self.listar(recurso, claro):
                if not e.dir:
                    continue
                camino = (claro + "/" if claro else "") + e.nombre
                if e.copia:
                    cache = os.path.join(cache_base, re.sub(r"[^\w.-]+", "_", f"{recurso}_{camino}"))
                    lec = catalogo.Lector(lambda args, c=camino: self._rc(recurso, c, *args, tiempo=900),
                                          "copia:", cache, camino)
                    try:
                        lec.actualizar()
                    except Exception:
                        continue
                    if lec.trabajos:
                        lec.nombre = (lec.aparato or {}).get("nombre") or camino
                        lec.camino = camino
                        res.append(lec)
                elif not e.otra_clave and nivel + 1 < profundidad:
                    pendientes.append((camino, nivel + 1))
        return res

    # ---------------- v2.6: «Borrar de la copia» ----------------
    def partir_trabajo(self, recurso, raiz, ruta):
        """«ruta» (dentro de la copia) → (carpeta del trabajo, resto). El trabajo se saca del catálogo (puede tener
        «/», p. ej. «PC completo/C»); si no hay catálogo, la primera carpeta."""
        import catalogo
        ruta = ruta.strip("/")
        c, out, _e = self._rc(recurso, raiz, "lsf", "-R", "--files-only", "copia:" + catalogo.CARPETA, tiempo=300)
        trabajos = set()
        for l in (out.splitlines() if c == 0 else []):
            m = catalogo.RE_FICHERO.match(l.strip())
            if m and m.group(1):
                trabajos.add(m.group(1).strip("/"))
        if any(t == ruta or t.startswith(ruta + "/") for t in trabajos):
            raise ValueError(f"«{ruta}» es una copia entera (un trabajo): no se borra desde aquí.")
        validos = [t for t in trabajos if ruta.startswith(t + "/")]
        t = max(validos, key=len) if validos else ruta.split("/", 1)[0]
        return t, ruta[len(t):].strip("/")

    @staticmethod
    def _escapar(s):
        return "".join("\\" + ch if ch in "*?[]{}\\" else ch for ch in s)

    def contar_borrar(self, recurso, raiz, ruta, es_dir):
        """Qué se borraría: {"trabajo", "resto", "actual": n archivos en la copia actual, "versiones": n archivos en
        _versiones, "sellos": [pasadas de _versiones que lo tienen]}."""
        if not self.host:
            self.conectar()
        trabajo, resto = self.partir_trabajo(recurso, raiz, ruta)
        if not resto or trabajo.startswith("_"):
            raise ValueError("Solo se puede borrar un archivo o una carpeta de DENTRO de una copia "
                             "(no una copia entera ni las carpetas internas _versiones/_catalogo).")
        patron = "/" + self._escapar(resto) + ("/**" if es_dir else "")
        c1, out1, e1 = self._rc(recurso, raiz, "lsf", "-R", "--files-only", "copia:" + trabajo,
                                "--include", patron, tiempo=900)
        if c1 not in (0, 3):
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(e1))
        actual = [l for l in out1.splitlines() if l.strip()]
        patron_v = "/*/" + self._escapar(trabajo) + patron
        c2, out2, e2 = self._rc(recurso, raiz, "lsf", "-R", "--files-only", "copia:_versiones",
                                "--include", patron_v, tiempo=1800)
        if c2 not in (0, 3):
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(e2))
        vers = [l for l in out2.splitlines() if l.strip()]
        sellos = sorted({l.split("/", 1)[0] for l in vers})
        return {"trabajo": trabajo, "resto": resto, "dir": bool(es_dir), "actual": len(actual),
                "versiones": len(vers), "sellos": sellos}

    def borrar_de_copia(self, recurso, raiz, plan, avance=lambda t: None):
        """Borra lo contado en «plan» (contar_borrar) de la copia actual y de TODAS las _versiones, lo apunta en el
        catálogo (eliminado_<sello>.jsonl.gz, tipo «manual») y comprueba que ya no queda nada."""
        import catalogo
        if not self.host:
            self.conectar()
        t, resto, es_dir = plan["trabajo"], plan["resto"], plan["dir"]
        orden = "purge" if es_dir else "deletefile"
        destinos = [f"copia:{t}/{resto}"] + [f"copia:_versiones/{s}/{t}/{resto}" for s in plan["sellos"]]
        for i, d in enumerate(destinos, 1):
            avance(f"Borrando {i} de {len(destinos)}…")
            c, _o, err = self._rc(recurso, raiz, orden, d, tiempo=1800)
            if c != 0 and "not found" not in err.lower() and "doesn't exist" not in err.lower():
                raise conexion.ErrorConexion("No se pudo borrar: " + (err.strip().splitlines() or ["?"])[-1][:200])
        def subir(p, r):
            c, _o, err = self._rc(recurso, raiz, "copyto", p, r, tiempo=300)
            if c != 0:
                raise conexion.ErrorConexion("Borrado hecho, pero no pude apuntarlo en el catálogo: " +
                                             (err.strip().splitlines() or ["?"])[-1][:200])
        catalogo.escribir_eliminado(subir, "copia:" + catalogo.CARPETA,
                                    [{"tipo": "manual", "trabajo": t, "r": resto, "dir": bool(es_dir)}])
        avance("Comprobando que ya no queda nada…")
        quedan = self.contar_borrar(recurso, raiz, f"{t}/{resto}", es_dir)
        if quedan["actual"] or quedan["versiones"]:
            raise conexion.ErrorConexion(f"Quedan {quedan['actual']} archivo(s) en la copia y {quedan['versiones']} en "
                                         "versiones antiguas: vuelve a intentarlo.")
        return plan

    # ---------------- bajar ----------------
    def bajar_archivo(self, recurso, claro, raiz, dentro, tam, destino):
        """Baja un archivo (descifrado si está dentro de una copia) a la ruta local «destino»."""
        if not self.host:
            self.conectar()
        if os.path.exists(destino):
            raise FileExistsError(f"Ya existe «{destino}»: no se pisa. Elige otro nombre.")
        os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
        codigo, _o, err = self._rc(recurso, raiz, "copyto", self._remoto(recurso, claro, raiz, dentro), destino)
        if codigo != 0:
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(err))
        if not os.path.isfile(destino) or (tam is not None and os.path.getsize(destino) != tam):
            raise conexion.ErrorConexion(f"El archivo bajado no tiene el tamaño esperado "
                                         f"({os.path.getsize(destino) if os.path.isfile(destino) else 0} de {tam} bytes).")
        return destino

    def bajar_lista(self, recurso, raiz, ubic, destino, avance=lambda t: None):
        """v2.5 BARRA DE TIEMPO: restaura a la carpeta NUEVA «destino» los archivos de «ubic» {ruta: {donde, t}} tal
        como estaban en una fecha (cada uno de la copia actual o de su _versiones/<v>/), con su ruta original, y lo
        comprueba byte a byte. Agrupa por origen para lanzar un rclone por grupo, no uno por archivo."""
        if not self.host:
            self.conectar()
        if os.path.exists(destino) and os.listdir(destino):
            raise FileExistsError(f"«{destino}» ya existe y no está vacía: no se pisa.")
        os.makedirs(destino, exist_ok=True)
        grupos = {}
        for r, x in ubic.items():
            base = x["donde"][: len(x["donde"]) - len(r)].rstrip("/")   # «<trabajo>» o «_versiones/<v>/<trabajo>»
            grupos.setdefault(base, []).append(r)
        import tempfile
        hechos = 0
        for i, (base, rutas) in enumerate(sorted(grupos.items()), 1):
            avance(f"Bajando grupo {i} de {len(grupos)} ({len(rutas)} archivo(s))…")
            with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as fh:
                fh.write("\n".join(rutas) + "\n")
                lista = fh.name
            try:
                origen = "copia:" + base
                codigo, _o, err = self._rc(recurso, raiz, "copy", origen, destino, "--files-from-raw", lista, "--no-traverse")
                if codigo != 0:
                    raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(err))
                codigo, _o, err = self._rc(recurso, raiz, "check", origen, destino, "--one-way", "--download",
                                           "--files-from-raw", lista)
                if codigo != 0:
                    raise conexion.ErrorConexion("La comprobación falló: " + (err.strip().splitlines() or ["?"])[-1][:200])
            finally:
                try:
                    os.remove(lista)
                except OSError:
                    pass
            hechos += len(rutas)
        faltan = [r for r in ubic if not os.path.isfile(os.path.join(destino, *r.split("/")))]
        if faltan:
            raise conexion.ErrorConexion(f"Faltan {len(faltan)} archivo(s) tras restaurar, p. ej. «{faltan[0]}».")
        return destino, hechos

    def bajar_carpeta(self, recurso, claro, raiz, dentro, destino, avance=lambda t: None):
        """Restaura una carpeta entera a una carpeta NUEVA (nunca pisa) y la comprueba byte a byte."""
        if not self.host:
            self.conectar()
        if os.path.exists(destino) and os.listdir(destino):
            raise FileExistsError(f"«{destino}» ya existe y no está vacía: no se pisa.")
        os.makedirs(destino, exist_ok=True)
        r = self._remoto(recurso, claro, raiz, dentro)
        avance("Bajando…")
        codigo, _o, err = self._rc(recurso, raiz, "copy", r, destino)
        if codigo != 0:
            raise conexion.ErrorConexion(conexion.ConexionTrueNAS._explicar(err))
        avance("Comprobando lo bajado…")
        codigo, _o, err = self._rc(recurso, raiz, "check", r, destino, "--one-way", "--download")
        if codigo != 0:
            raise conexion.ErrorConexion("La comprobación falló: " + (err.strip().splitlines() or ["?"])[-1][:200])
        return destino
