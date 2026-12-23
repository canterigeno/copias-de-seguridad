"""construir.py — Construye el ZIP portable y el instalador de «Copias de seguridad» (solo Windows).

Antes: pip install -r copias/requirements.txt pyinstaller, instalar Inno Setup 6 y dejar en copias/ «rclone.exe»
(https://rclone.org) y «winfsp-2.1.25156.msi» (https://winfsp.dev).
uso:  python construir.py [--perfil mi_config.json]
      --perfil mete una configuración de partida propia (para uso privado: NO publicar lo que salga).
"""
import os
import re
import shutil
import subprocess
import sys
import zipfile

V = os.path.dirname(os.path.abspath(__file__))
COD = os.path.join(V, "copias")
SALIDA = os.path.join(V, "salida")
TRABAJO = os.path.join(V, "build")
perfil = sys.argv[sys.argv.index("--perfil") + 1] if "--perfil" in sys.argv else None
version = re.search(r'^VERSION = "([^"]+)"', open(os.path.join(COD, "app.py"), encoding="utf-8").read(), re.M).group(1)
for f in ("rclone.exe", "winfsp-2.1.25156.msi"):
    if not os.path.isfile(os.path.join(COD, f)):
        sys.exit("Falta copias/" + f)
os.makedirs(TRABAJO, exist_ok=True)
os.makedirs(SALIDA, exist_ok=True)
v4 = tuple(([int(x) for x in version.split(".")] + [0] * 4)[:4])
textos = {"CompanyName": "Copias de seguridad", "FileDescription": "Copias de seguridad cifradas (TrueNAS, discos y pen)",
          "FileVersion": version, "InternalName": "Copias de seguridad", "OriginalFilename": "Copias de seguridad.exe",
          "ProductName": "Copias de seguridad", "ProductVersion": version}
info = os.path.join(TRABAJO, "version_info.txt")
with open(info, "w", encoding="utf-8") as fh:
    fh.write(f"VSVersionInfo(ffi=FixedFileInfo(filevers={v4}, prodvers={v4}, mask=0x3f, flags=0x0, OS=0x40004, "
             "fileType=0x1, subtype=0x0, date=(0, 0)), kids=[StringFileInfo([StringTable('0C0A04B0', ["
             + ", ".join(f"StringStruct({k!r}, {t!r})" for k, t in textos.items())
             + "])]), VarFileInfo([VarStruct('Translation', [0x0C0A, 1200])])])\n")
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--noupx",
                "--name", "Copias de seguridad", "--icon", os.path.join(COD, "copias.ico"), "--version-file", info,
                "--distpath", os.path.join(TRABAJO, "dist"), "--workpath", os.path.join(TRABAJO, "work"),
                "--specpath", TRABAJO, os.path.join(COD, "app.py")], cwd=COD, check=True)
dist = os.path.join(TRABAJO, "paquete")
if os.path.isdir(dist):
    shutil.rmtree(dist)
shutil.copytree(os.path.join(TRABAJO, "dist", "Copias de seguridad"), dist)
for f in ("rclone.exe", "winfsp-2.1.25156.msi"):
    shutil.copy2(os.path.join(COD, f), dist)
shutil.copy2(perfil or os.path.join(COD, "config_ejemplo.json"),
             os.path.join(dist, "config_inicial.json" if perfil else "config_ejemplo.json"))
shutil.copy2(os.path.join(V, "LICENCIAS.txt"), dist)
portable = os.path.join(SALIDA, f"Copias-de-seguridad-{version}-portable.zip")
with zipfile.ZipFile(portable, "w", zipfile.ZIP_DEFLATED) as z:
    for raiz, _d, archivos in os.walk(dist):
        for f in archivos:
            p = os.path.join(raiz, f)
            z.write(p, os.path.join("Copias de seguridad", os.path.relpath(p, dist)))
with open(os.path.join(V, "build", "instalada.txt"), "w", encoding="utf-8") as fh:
    fh.write("Versión instalada: la configuración está en %LOCALAPPDATA%, no aquí.\n")
shutil.copy2(os.path.join(V, "build", "instalada.txt"), os.path.join(V, "instalada.txt"))
iscc = next((c for c in (os.path.join(os.environ.get(v, ""), *sub, "ISCC.exe") for v, sub in (
    ("ProgramFiles(x86)", ("Inno Setup 6",)), ("ProgramFiles", ("Inno Setup 6",)),
    ("LOCALAPPDATA", ("Programs", "Inno Setup 6")))) if os.path.isfile(c)), None)
if not iscc:
    sys.exit("Falta Inno Setup 6: solo se ha hecho el portable.")
nombre = f"Instalar-Copias-de-seguridad-{version}"
subprocess.run([iscc, "/Q", f"/DDIST={dist}", f"/DSALIDA={nombre}", f"/DAPPVER={version}",
                os.path.join(V, "instalador.iss")], cwd=V, check=True)
os.remove(os.path.join(V, "instalada.txt"))
print("HECHO", portable, os.path.join(SALIDA, nombre + ".exe"), sep="\n")
