# -*- coding: utf-8 -*-
"""
fiche_3d.py
-----------
Logique 3D autonome pour la Fiche Cadastrale (QGIS 3.44+).

But :
- Ouvrir / focus une vue 3D existante via le menu (comme un humain)
- Détecter le canvas 3D de façon fiable (diff avant/après + scan widgets)
- "Poke" (focus + clic interne) pour éviter le double-clic utilisateur
- Centrer la caméra sur l'emprise (bbox) du lot
"""

import math
import time

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QVector3D
from qgis.PyQt.QtWidgets import QApplication, QDockWidget
from qgis.PyQt.QtTest import QTest

from qgis.utils import iface

# ── Module 3D ────────────────────────────────────────────────────────────────
try:
    from qgis._3d import Qgs3DMapCanvas
    MODULE_3D_AVAILABLE = True
except Exception:
    Qgs3DMapCanvas = None
    MODULE_3D_AVAILABLE = False

# ── sip ─────────────────────────────────────────────────────────────────────
try:
    from qgis.PyQt import sip as _sip
except Exception:
    try:
        import sip as _sip
    except Exception:
        _sip = None

_MENU_EXCLUDE = ("nouvelle", "new", "gérer", "manage", "globe", "cartographique")


# =============================================================================
# Helpers bas niveau
# =============================================================================

def _is_deleted(obj) -> bool:
    if _sip is None or obj is None:
        return False
    try:
        return _sip.isdeleted(obj)
    except Exception:
        return False


def _safe_class_name(w) -> str:
    try:
        return w.metaObject().className()
    except Exception:
        return ""


def _cast_canvas(widget):
    """Retourne un objet canvas 3D si possible (cast sip + duck-typing)."""
    if widget is None or _is_deleted(widget):
        return None

    # Cast direct si type dispo
    if Qgs3DMapCanvas is not None and _sip is not None:
        try:
            c = _sip.cast(widget, Qgs3DMapCanvas)
            if c and not _is_deleted(c):
                return c
        except Exception:
            pass

    # Duck-typing (au cas où la classe change / wrapper)
    try:
        if hasattr(widget, "cameraController") and callable(widget.cameraController):
            return widget
    except Exception:
        pass

    return None


def _window_title_of(widget) -> str:
    """Titre fenêtre/dock le plus fiable possible."""
    if widget is None or _is_deleted(widget):
        return ""
    try:
        w = widget.window()
        if w and not _is_deleted(w):
            return (w.windowTitle() or "")
    except Exception:
        pass
    # fallback : parents
    try:
        p = widget.parent()
        while p is not None and not _is_deleted(p):
            if hasattr(p, "windowTitle"):
                t = p.windowTitle() or ""
                if t:
                    return t
            p = p.parent() if hasattr(p, "parent") else None
    except Exception:
        pass
    return ""


def _is_visible(widget) -> bool:
    if widget is None or _is_deleted(widget):
        return False
    try:
        win = widget.window()
        if win and not _is_deleted(win):
            return win.isVisible()
    except Exception:
        pass
    try:
        return widget.isVisible()
    except Exception:
        return False


def _collect_all_canvases() -> list:
    """Collecte robuste : children mainWindow + allWidgets + docks."""
    found = []
    seen = set()

    def _add(c):
        if c is None or _is_deleted(c):
            return
        oid = id(c)
        if oid not in seen:
            seen.add(oid)
            found.append(c)

    # 1) children direct si Qgs3DMapCanvas connu
    if Qgs3DMapCanvas is not None:
        try:
            mw = iface.mainWindow()
            for c in mw.findChildren(Qgs3DMapCanvas):
                _add(c)
        except Exception:
            pass

    # 2) scan global widgets (nom de classe contient Qgs3DMapCanvas)
    try:
        for w in QApplication.allWidgets():
            if w is None or _is_deleted(w):
                continue
            cname = _safe_class_name(w)
            if "Qgs3DMapCanvas" in cname:
                c = _cast_canvas(w)
                if c:
                    _add(c)
    except Exception:
        pass

    # 3) docks : chercher dedans
    try:
        mw = iface.mainWindow()
        for dock in mw.findChildren(QDockWidget):
            if dock is None or _is_deleted(dock):
                continue
            w = dock.widget()
            c = _cast_canvas(w)
            if c:
                _add(c)
            # enfants
            try:
                for child in w.findChildren(Qgs3DMapCanvas):
                    _add(child)
            except Exception:
                pass
    except Exception:
        pass

    return found


# =============================================================================
# Menu : Vue > Vue 3D > ...
# =============================================================================

def _get_3d_views_from_menu() -> list:
    """Retourne [{title, action}] pour les vues 3D existantes dans le menu."""
    result = []
    try:
        mw = iface.mainWindow()
        menubar = mw.menuBar()

        vue_menu = None
        for act in menubar.actions():
            txt = (act.text() or "").lower().replace("&", "").strip()
            if txt in ("vue", "view"):
                vue_menu = act.menu()
                break
        if vue_menu is None:
            return result

        submenu_3d = None
        for act in vue_menu.actions():
            txt = (act.text() or "").lower()
            if "3d" in txt:
                submenu_3d = act.menu()
                break
        if submenu_3d is None:
            return result

        for act in submenu_3d.actions():
            if act.isSeparator():
                continue
            t = (act.text() or "").strip()
            if not t:
                continue
            low = t.lower()
            if any(k in low for k in _MENU_EXCLUDE):
                continue
            result.append({"title": t, "action": act})
    except Exception:
        pass

    return result


def _trigger_menu_view(prefer_title: str) -> bool:
    """Déclenche l'action menu correspondant à la vue 3D (ex: Carte 3D 1)."""
    title_low = (prefer_title or "").lower().strip()
    if not title_low:
        return False

    views = _get_3d_views_from_menu()

    # exact d'abord
    for it in views:
        if it["title"].lower().strip() == title_low:
            try:
                it["action"].trigger()
                return True
            except Exception:
                return False

    # partiel ensuite
    for it in views:
        if title_low in it["title"].lower():
            try:
                it["action"].trigger()
                return True
            except Exception:
                return False

    return False


# =============================================================================
# API publique
# =============================================================================

def get_existing_canvas(prefer_title: str = "Carte 3D 1"):
    """
    Retourne un canvas existant si déjà ouvert.
    Priorité :
    1) visible + titre match
    2) visible
    3) premier trouvé
    """
    canvases = _collect_all_canvases()
    if not canvases:
        return None

    prefer_low = (prefer_title or "").lower().strip()

    if prefer_low:
        for c in canvases:
            if not _is_visible(c):
                continue
            if prefer_low in _window_title_of(c).lower():
                return c

    for c in canvases:
        if _is_visible(c):
            return c

    return canvases[0]


def poke_canvas(canvas) -> bool:
    """
    Force l'activation (focus + mini clic interne) pour éviter le double-clic humain.
    """
    if canvas is None or _is_deleted(canvas):
        return False
    try:
        w = canvas.window()
        if w and not _is_deleted(w):
            w.show()
            w.raise_()
            w.activateWindow()
        canvas.setFocus(Qt.OtherFocusReason)

        # petit clic au centre du widget
        try:
            QTest.qWait(30)
            cx = max(5, canvas.width() // 2)
            cy = max(5, canvas.height() // 2)
            QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, pos=canvas.rect().center())
        except Exception:
            # si mouseClick échoue, on a quand même focus/raise
            pass
        return True
    except Exception:
        return False


def open_or_focus_3d_canvas(prefer_title: str = "Carte 3D 1", timeout_ms: int = 2500):
    """
    1) Si déjà ouvert => return canvas
    2) Sinon : déclenche menu Vue > Vue 3D > prefer_title
       Puis attend rapidement (<= timeout_ms) en traitant les events,
       et récupère le nouveau canvas via comparaison avant/après.
    Retour : canvas ou None
    """
    if not MODULE_3D_AVAILABLE:
        return None

    # Déjà ouvert ?
    c0 = get_existing_canvas(prefer_title)
    if c0 is not None:
        return c0

    before = _collect_all_canvases()
    before_ids = {id(c) for c in before}

    _trigger_menu_view(prefer_title)

    # Attente courte : QGIS crée la fenêtre 3D asynchrone
    start = time.monotonic()
    step = 35  # ms (rapide, sans être lourd)

    while (time.monotonic() - start) * 1000.0 < float(timeout_ms):
        QApplication.processEvents()
        QTest.qWait(step)

        after = _collect_all_canvases()
        # nouveau canvas ?
        new = [c for c in after if id(c) not in before_ids]
        if new:
            # choisir celui qui correspond le mieux au titre
            prefer_low = (prefer_title or "").lower().strip()
            if prefer_low:
                for c in new:
                    if prefer_low in _window_title_of(c).lower():
                        return c
            return new[0]

        # parfois QGIS réutilise une instance => prendre visible match titre
        c = get_existing_canvas(prefer_title)
        if c is not None and _is_visible(c):
            return c

    return None


def apply_camera_on_lot(canvas, bbox, pitch_deg: float = 50.0, yaw_deg: float = 30.0) -> bool:
    """Centre la caméra 3D sur le bbox du lot."""
    if canvas is None or _is_deleted(canvas):
        return False
    try:
        center = bbox.center()
        diag = math.hypot(bbox.width(), bbox.height())
        dist = max(diag * 3.5, 120.0)
        look_z = max(diag * 0.05, 3.0)

        canvas.cameraController().setLookingAtPoint(
            QVector3D(center.x(), center.y(), look_z),
            dist, yaw_deg, pitch_deg
        )

        # remettre au premier plan
        try:
            w = canvas.window()
            if w and not _is_deleted(w):
                w.raise_()
                w.activateWindow()
        except Exception:
            pass

        return True
    except Exception:
        return False