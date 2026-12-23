"""
sistema.py — Cosas de Windows:
  * Encontrar un disco por su NOMBRE (etiqueta) aunque cambie de letra.
  * Frenar el apagado / cierre de sesión mientras haya algo montado o copiando,
    desmontar todo y entonces dejar apagar.
  * Avisos de Windows (notificación).
"""
import ctypes
import os
import subprocess

ES_WINDOWS = os.name == "nt"


# ---------------- discos por nombre ----------------
def letra_por_etiqueta(etiqueta):
    """Devuelve 'S:' para el disco cuya etiqueta es 'etiqueta' (sin distinguir mayúsculas)."""
    if not ES_WINDOWS:
        return None
    k32 = ctypes.windll.kernel32
    mascara = k32.GetLogicalDrives()
    for i in range(26):
        if not mascara & (1 << i):
            continue
        raiz = chr(65 + i) + ":\\"
        nombre = ctypes.create_unicode_buffer(261)
        if k32.GetVolumeInformationW(raiz, nombre, 261, None, None, None, None, 0):
            if nombre.value.strip().lower() == etiqueta.strip().lower():
                return raiz[:2]
    return None


def resolver_ruta(ruta):
    """'@ETIQUETA\\carpeta' -> 'S:\\carpeta'. Las rutas normales se devuelven igual."""
    if ruta and ruta.startswith("@"):
        etiqueta, _, resto = ruta[1:].partition("\\")
        letra = letra_por_etiqueta(etiqueta)
        if not letra:
            return None
        return letra + "\\" + resto
    return ruta


# ---------------- frenar el apagado ----------------
WM_QUERYENDSESSION = 0x0011
ENDSESSION_LOGOFF = 0x80000000
GWLP_WNDPROC = -4


class GuardiaApagado:
    """Engancha la ventana principal: si Windows quiere apagar o cerrar sesión y hay algo
    montado o copiando, lo para, llama a 'limpiar()' (corta rclone y desmonta VeraCrypt) y
    después vuelve a pedir el apagado (o el cierre de sesión)."""

    def __init__(self, raiz_tk, hay_algo_abierto, limpiar, registro=print):
        self.ok = False
        if not ES_WINDOWS:
            return
        self.raiz, self.hay_algo_abierto, self.limpiar, self.registro = raiz_tk, hay_algo_abierto, limpiar, registro
        from ctypes import wintypes as w
        self.u32 = ctypes.windll.user32
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.u32.CallWindowProcW.argtypes = [ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u32.CallWindowProcW.restype = LRESULT
        self.u32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_void_p]
        self.u32.SetWindowLongPtrW.restype = ctypes.c_void_p
        self.u32.ShutdownBlockReasonCreate.argtypes = [w.HWND, w.LPCWSTR]
        self.u32.ShutdownBlockReasonDestroy.argtypes = [w.HWND]
        raiz_tk.update_idletasks()
        self.hwnd = self.u32.GetParent(raiz_tk.winfo_id()) or raiz_tk.winfo_id()
        self._proc = self.WNDPROC(self._ventana)
        self._viejo = self.u32.SetWindowLongPtrW(self.hwnd, GWLP_WNDPROC, ctypes.cast(self._proc, ctypes.c_void_p))
        # Que Windows nos avise de los primeros
        ctypes.windll.kernel32.SetProcessShutdownParameters(0x4FF, 0)
        self.apagando = False
        self.ok = True

    def _ventana(self, hwnd, msg, wparam, lparam):
        if msg == WM_QUERYENDSESSION and not self.apagando and self.hay_algo_abierto():
            self.apagando = True
            self.u32.ShutdownBlockReasonCreate(hwnd, "Copias: desmontando volúmenes cifrados antes de apagar…")
            es_cierre_sesion = bool(lparam & ENDSESSION_LOGOFF)
            self.raiz.after(10, lambda: self._limpiar_y_seguir(es_cierre_sesion))
            return 0  # «todavía no»
        return self.u32.CallWindowProcW(self._viejo, hwnd, msg, wparam, lparam)

    def _limpiar_y_seguir(self, es_cierre_sesion):
        try:
            self.limpiar()
        finally:
            self.u32.ShutdownBlockReasonDestroy(self.hwnd)
            # Windows no dice si era «apagar» o «reiniciar»: se vuelve a pedir APAGAR.
            orden = ["shutdown", "/l"] if es_cierre_sesion else ["shutdown", "/s", "/t", "0"]
            subprocess.Popen(orden, creationflags=0x08000000)


# ---------------- avisos ----------------
def aviso_windows(titulo, texto):
    """Notificación de Windows 10/11 (sin programas extra)."""
    if not ES_WINDOWS:
        print(f"[AVISO] {titulo}: {texto}")
        return
    t = titulo.replace("'", "’")
    x = texto.replace("'", "’")
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
          "$x=[Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          f"$t=$x.GetElementsByTagName('text');$t.Item(0).AppendChild($x.CreateTextNode('{t}'))>$null;"
          f"$t.Item(1).AppendChild($x.CreateTextNode('{x}'))>$null;"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Copias de seguridad').Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                     creationflags=0x08000000)
