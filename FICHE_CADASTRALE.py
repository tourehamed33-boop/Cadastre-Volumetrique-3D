# -*- coding: utf-8 -*-
"""
FICHE_CADASTRALE.py
-------------------
Plugin QGIS de fiche cadastrale.
La logique 3D est entièrement déléguée à fiche_3d.py.
"""

import math
import sys
import os

from qgis.PyQt.QtCore import Qt, QByteArray
from qgis.PyQt.QtWidgets import (
    QAction, QDialog, QVBoxLayout, QTabWidget, QWidget,
    QFormLayout, QLabel, QTableWidget, QTableWidgetItem,
    QMessageBox, QPushButton, QHBoxLayout
)
from qgis.PyQt.QtSvg import QSvgWidget

from qgis.core import (
    QgsGeometry, QgsPointXY, QgsFeatureRequest, QgsWkbTypes,
    QgsMapLayerType
)
from qgis.gui import QgsMapTool
from qgis.utils import iface

# ── Import du module 3D (même dossier) ───────────────────────────────────────
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from .fiche_3d import(
        open_or_focus_3d_canvas,   # ✅ ouvre/focus + retourne canvas (attente courte)
        poke_canvas,               # ✅ évite le double-clic humain
        apply_camera_on_lot,
        MODULE_3D_AVAILABLE,
    )
    _3D_LOADED = True
except Exception:
    _3D_LOADED = False
    MODULE_3D_AVAILABLE = False

# ── sip pour tester la durée de vie des objets Qt ────────────────────────────
try:
    from qgis.PyQt import sip as _sip
except Exception:
    try:
        import sip as _sip
    except Exception:
        _sip = None


def _is_deleted(obj) -> bool:
    if _sip is None or obj is None:
        return False
    try:
        return _sip.isdeleted(obj)
    except Exception:
        return False


# =============================================================================
# Utilitaires topo
# =============================================================================

def _dist(p1: QgsPointXY, p2: QgsPointXY) -> float:
    return math.hypot(p2.x() - p1.x(), p2.y() - p1.y())


def _angle_internal_grads(p_prev: QgsPointXY, p: QgsPointXY, p_next: QgsPointXY) -> float:
    v1x, v1y = p_prev.x() - p.x(), p_prev.y() - p.y()
    v2x, v2y = p_next.x() - p.x(), p_next.y() - p.y()
    n1, n2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
    if n1 == 0 or n2 == 0:
        return 0.0
    dot = v1x * v2x + v1y * v2y
    cosang = max(-1.0, min(1.0, dot / (n1 * n2)))
    return math.acos(cosang) * (200.0 / math.pi)


def _polygon_exterior_points(geom: QgsGeometry):
    if geom is None or geom.isEmpty():
        return []
    wkb = geom.wkbType()
    if QgsWkbTypes.geometryType(wkb) != QgsWkbTypes.PolygonGeometry:
        return []
    if QgsWkbTypes.isMultiType(wkb) or geom.isMultipart():
        mp = geom.asMultiPolygon()
        if not mp or not mp[0] or not mp[0][0]:
            return []
        ring = mp[0][0]
    else:
        p = geom.asPolygon()
        if not p or not p[0]:
            return []
        ring = p[0]
    pts = [QgsPointXY(pt) for pt in ring]
    if len(pts) >= 2 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def _side_name(i: int, n: int) -> str:
    a = i + 1
    b = (i + 2) if i < n - 1 else 1
    return f"B{a}-B{b}"


# =============================================================================
# SVG topo
# =============================================================================

def build_topo_svg(points, lengths, angles_grads, width=760, height=420, pad=30) -> str:
    if not points:
        return "<svg xmlns='http://www.w3.org/2000/svg' width='400' height='200'></svg>"

    xs = [p.x() for p in points]
    ys = [p.y() for p in points]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    spanx = max(1e-9, maxx - minx)
    spany = max(1e-9, maxy - miny)
    s = min((width - 2 * pad) / spanx, (height - 2 * pad) / spany)

    def tx(p): return pad + (p.x() - minx) * s
    def ty(p): return height - (pad + (p.y() - miny) * s)

    poly = " ".join(f"{tx(p):.2f},{ty(p):.2f}" for p in points)
    svg = []
    svg.append(f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}'>")
    svg.append("<rect x='0' y='0' width='100%' height='100%' fill='#ffffff'/>")
    svg.append(f"<polygon points='{poly}' fill='none' stroke='#0b3b60' stroke-width='2'/>")

    n = len(points)
    for i in range(n):
        p = points[i]
        x, y = tx(p), ty(p)
        ang = angles_grads[i] if i < len(angles_grads) else 0.0
        svg.append(f"<circle cx='{x:.2f}' cy='{y:.2f}' r='4' fill='#0b3b60'/>")
        svg.append(
            f"<text x='{x+6:.2f}' y='{y+14:.2f}' font-size='12' "
            f"font-family='Segoe UI,Arial' fill='#0b3b60' font-weight='700'>B{i+1}</text>")
        svg.append(
            f"<text x='{x+8:.2f}' y='{y-10:.2f}' font-size='12' "
            f"font-family='Segoe UI,Arial' fill='#111827'>{ang:.1f}g</text>")

    for i in range(n):
        p1, p2 = points[i], points[(i + 1) % n]
        mx, my = (tx(p1) + tx(p2)) / 2.0, (ty(p1) + ty(p2)) / 2.0
        L = lengths[i] if i < len(lengths) else 0.0
        svg.append(
            f"<rect x='{mx-34:.2f}' y='{my-14:.2f}' width='68' height='20' "
            f"rx='6' ry='6' fill='#eef2ff' stroke='#c7d2fe'/>")
        svg.append(
            f"<text x='{mx:.2f}' y='{my:.2f}' dominant-baseline='middle' "
            f"text-anchor='middle' font-size='12' font-family='Segoe UI,Arial' "
            f"fill='#111827'>{L:.3f}</text>")

    svg.append("</svg>")
    return "".join(svg)


# =============================================================================
# Dialogue
# =============================================================================

class FicheDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("FICHE CADASTRALE")
        self.setMinimumSize(1100, 620)

        self._lot_bbox = None
        self._lot_geom = None
        self._source_layer = None

        self._build_ui()

    def _build_ui(self):
        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.North)
        self.tabs.addTab(self._build_tab_identity(), "IDENTITÉ CADASTRALE")
        self.tabs.addTab(self._build_tab_tech(), "DONNÉES TECHNIQUES")
        self.tabs.addTab(self._build_tab_fiscal(), "INFORMATIONS FISCALES")
        QVBoxLayout(self).addWidget(self.tabs)

    def _build_tab_identity(self) -> QWidget:
        tab = QWidget()
        form = QFormLayout(tab)
        self.lbl_section = QLabel("-")
        self.lbl_lot = QLabel("-")
        self.lbl_ilot = QLabel("-")
        self.lbl_parcelle = QLabel("-")
        self.lbl_superficie = QLabel("-")
        for lbl in (self.lbl_section, self.lbl_lot, self.lbl_ilot, self.lbl_parcelle):
            self._style_label(lbl)
        self._style_label(self.lbl_superficie, highlight=True)
        form.addRow("Section", self.lbl_section)
        form.addRow("Lot", self.lbl_lot)
        form.addRow("Îlot", self.lbl_ilot)
        form.addRow("Parcelle", self.lbl_parcelle)
        form.addRow("Superficie (m²)", self.lbl_superficie)
        return tab

    def _build_tab_tech(self) -> QWidget:
        tab = QWidget()
        vbox = QVBoxLayout(tab)

        self.lbl_resume = QLabel("")
        self.lbl_resume.setStyleSheet("color:#111827; font-size:13px;")
        vbox.addWidget(self.lbl_resume)

        self.tech_tabs = QTabWidget()
        self.tech_tabs.setTabPosition(QTabWidget.North)
        self.tech_tabs.addTab(self._build_subtab_topo(), "Extrait topo")
        self.tech_tabs.addTab(self._build_subtab_3d(), "Visualiser la 3D")
        vbox.addWidget(self.tech_tabs)
        return tab

    def _build_subtab_topo(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        self.svg = QSvgWidget()
        self.svg.setMinimumHeight(360)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Côté", "Distance", "Angle (g)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        vbox.addWidget(self.svg)
        vbox.addWidget(self.table)
        return w

    def _build_subtab_3d(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)

        info = QLabel(
            "1 clic : ouverture de la vue 3D + centrage automatique sur l’emprise du lot.\n"
            "Le plugin agit comme un humain : Vue > Vue 3D > Carte 3D 1."
        )
        info.setStyleSheet("color:#374151; font-size:13px;")
        vbox.addWidget(info)

        row = QHBoxLayout()
        self.btn_open_3d = QPushButton("🧊 Ouvrir la vue 3D sur le lot")
        self.btn_open_3d.clicked.connect(self._on_open_3d)
        if not _3D_LOADED:
            self.btn_open_3d.setEnabled(False)
            self.btn_open_3d.setToolTip("fiche_3d.py introuvable dans le même dossier.")
        row.addWidget(self.btn_open_3d)
        row.addStretch(1)
        vbox.addLayout(row)

        self.lbl_3d_hint = QLabel("" if _3D_LOADED else "⚠️ fiche_3d.py non chargé – 3D indisponible.")
        self.lbl_3d_hint.setStyleSheet("color:#6b7280; font-size:12px;")
        self.lbl_3d_hint.setWordWrap(True)
        vbox.addWidget(self.lbl_3d_hint)
        vbox.addStretch(1)
        return w

    def _build_tab_fiscal(self) -> QWidget:
        tab = QWidget()
        vbox = QVBoxLayout(tab)
        vbox.addWidget(QLabel("INFORMATIONS FISCALES"))
        vbox.addStretch(1)
        return tab

    def _style_label(self, lab: QLabel, highlight=False):
        if highlight:
            lab.setStyleSheet(
                "padding:8px 10px; border:1px solid #a7f3d0; border-radius:10px;"
                " background:#d1fae5; font-weight:900; color:#065f46;"
            )
        else:
            lab.setStyleSheet(
                "padding:6px 10px; border:1px solid #e5e7eb; border-radius:8px;"
                " background:#ffffff; font-weight:600; color:#0f172a;"
            )

    def set_identity(self, attrs: dict):
        self.lbl_section.setText(str(attrs.get("Section", "")))
        self.lbl_lot.setText(str(attrs.get("Numero_Lot", "")))
        self.lbl_ilot.setText(str(attrs.get("Numero_Ilo", "")))
        self.lbl_parcelle.setText(str(attrs.get("Parcelles", "")))
        sup = attrs.get("Superficie", "")
        try:
            sup = f"{float(sup):,.0f}".replace(",", " ")
        except Exception:
            sup = str(sup)
        self.lbl_superficie.setText(sup)

    def set_tech(self, points, lengths, angles_grads, lot_bbox=None, lot_geom=None, source_layer=None):
        perimetre = sum(lengths) if lengths else 0.0
        self.lbl_resume.setText(f"Nb côtés : {len(points)}    Périmètre : {perimetre:.3f} m")

        self.svg.load(QByteArray(build_topo_svg(points, lengths, angles_grads).encode("utf-8")))

        self.table.setRowCount(0)
        n = len(points)
        for i in range(n):
            self.table.insertRow(i)
            self.table.setItem(i, 0, QTableWidgetItem(_side_name(i, n)))
            self.table.setItem(i, 1, QTableWidgetItem(f"{lengths[i]:.3f}"))
            self.table.setItem(i, 2, QTableWidgetItem(f"{angles_grads[i]:.1f}"))

        self._lot_bbox = lot_bbox
        self._lot_geom = lot_geom
        self._source_layer = source_layer

    def _deselect_lot(self):
        try:
            if self._source_layer and not _is_deleted(self._source_layer):
                self._source_layer.removeSelection()
        except Exception:
            pass

    # ✅ 1 clic : ouvre + poke + centre
    def _on_open_3d(self):
        if not _3D_LOADED:
            QMessageBox.warning(self, "Vue 3D", f"fiche_3d.py introuvable.\nPlacez-le dans : {_HERE}")
            return
        if not MODULE_3D_AVAILABLE:
            QMessageBox.warning(self, "Vue 3D", "Module QGIS 3D indisponible.")
            return
        if self._lot_bbox is None:
            QMessageBox.information(self, "Vue 3D", "Emprise du lot invalide.")
            return

        prefer = "Carte 3D 1"

        self.btn_open_3d.setEnabled(False)
        self.lbl_3d_hint.setText("🧊 Ouverture de la vue 3D…")

        canvas = open_or_focus_3d_canvas(prefer_title=prefer, timeout_ms=2500)

        if canvas is None:
            self.btn_open_3d.setEnabled(True)
            self.lbl_3d_hint.setText("⚠️ Canvas 3D non détecté.")
            QMessageBox.information(
                self, "Vue 3D",
                "La commande a été envoyée, mais QGIS n'a pas encore exposé le canvas 3D.\n\n"
                "➡️ Si ton 3TZ est très lourd, attends 2–5 secondes puis reclique.\n"
                "➡️ Sinon, vérifie que 'Carte 3D 1' existe dans : Vue > Vue 3D."
            )
            return

        # poke = évite le double clic utilisateur
        poke_canvas(canvas)

        ok = apply_camera_on_lot(canvas, self._lot_bbox)
        self._deselect_lot()

        self.btn_open_3d.setEnabled(True)
        self.lbl_3d_hint.setText(
            "✅ Vue 3D ouverte + centrée sur l’emprise du lot." if ok
            else "⚠️ Vue ouverte mais centrage impossible."
        )


# =============================================================================
# Outil de clic sur polygone
# =============================================================================

class FicheTool(QgsMapTool):
    def __init__(self, canvas, controller, tol_px=6):
        super().__init__(canvas)
        self.canvas = canvas
        self.controller = controller
        self.tol_px = tol_px
        self.setCursor(Qt.CrossCursor)

    def _active_polygon_layer(self):
        layer = iface.activeLayer()
        if not layer:
            return None
        if layer.type() != QgsMapLayerType.VectorLayer:
            return None
        if QgsWkbTypes.geometryType(layer.wkbType()) != QgsWkbTypes.PolygonGeometry:
            return None
        return layer

    def canvasReleaseEvent(self, e):
        layer = self._active_polygon_layer()
        if not layer:
            QMessageBox.warning(None, "Fiche cadastrale", "Sélectionne une couche POLYGONE active.")
            return

        pt_map = self.toMapCoordinates(e.pos())
        pt_geom = QgsGeometry.fromPointXY(QgsPointXY(pt_map))
        tol_map = self.canvas.mapUnitsPerPixel() * self.tol_px
        rect = pt_geom.buffer(tol_map, 8).boundingBox()

        candidates = []
        for f in layer.getFeatures(QgsFeatureRequest().setFilterRect(rect)):
            g = f.geometry()
            if g and not g.isEmpty():
                if g.contains(pt_geom) or g.intersects(pt_geom):
                    candidates.append(f)

        if not candidates:
            return

        best = sorted(candidates, key=lambda f: f.geometry().area() if f.geometry() else 1e30)[0]
        try:
            layer.removeSelection()
            layer.select(best.id())
        except Exception:
            pass

        self.controller.open_single(best, layer)


# =============================================================================
# Contrôleur
# =============================================================================

class FicheController:
    def __init__(self):
        self.canvas = iface.mapCanvas()
        self.prev_tool = None
        self.dialog = None
        self.tool = FicheTool(self.canvas, controller=self, tol_px=6)

        self.tb = iface.addToolBar("FICHE CADASTRALE")
        self.tb.setObjectName("FICHE_CADASTRE_TOOLBAR")
        self.action = QAction("📄 Fiche cadastrale", iface.mainWindow())
        self.action.setCheckable(True)
        self.action.toggled.connect(self.toggle)
        self.tb.addAction(self.action)

    def toggle(self, checked):
        if checked:
            self.prev_tool = self.canvas.mapTool()
            self.canvas.setMapTool(self.tool)
            iface.messageBar().pushMessage("Fiche cadastrale", "Cliquez dans un lot.", level=0, duration=4)
        else:
            if self.prev_tool:
                self.canvas.setMapTool(self.prev_tool)
            self._close_dialog()

    def _close_dialog(self):
        if self.dialog is not None:
            try:
                if not _is_deleted(self.dialog):
                    self.dialog.close()
            except Exception:
                pass
            self.dialog = None

    def open_single(self, feat, layer):
        self._close_dialog()
        self.dialog = FicheDialog(iface.mainWindow())

        attrs = feat.attributes()
        flds = layer.fields()
        attr_map = {flds[i].name(): attrs[i] for i in range(len(flds))}

        ilot_val = (attr_map.get("Numero_Ilo", "")
                    or attr_map.get("Numero_Ilot", "")
                    or attr_map.get("numero_ilot", "")
                    or attr_map.get("NUMERO_ILOT", ""))

        self.dialog.set_identity({
            "Section": attr_map.get("Section", ""),
            "Numero_Ilo": ilot_val,
            "Numero_Lot": attr_map.get("Numero_Lot", ""),
            "Parcelles": attr_map.get("Parcelles", ""),
            "Superficie": attr_map.get("Superficie", 0),
        })

        geom = feat.geometry()
        pts = _polygon_exterior_points(geom)

        if len(pts) >= 3:
            n = len(pts)
            lengths = [_dist(pts[i], pts[(i + 1) % n]) for i in range(n)]
            angles = [_angle_internal_grads(pts[(i - 1) % n], pts[i], pts[(i + 1) % n]) for i in range(n)]
            self.dialog.set_tech(pts, lengths, angles,
                                 lot_bbox=geom.boundingBox(),
                                 lot_geom=geom,
                                 source_layer=layer)
        else:
            self.dialog.set_tech([], [], [], source_layer=layer)

        self.dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()


# =============================================================================
# Bootstrap
# =============================================================================

_mw = iface.mainWindow()
if hasattr(_mw, "_fiche_controller") and _mw._fiche_controller:
    iface.messageBar().pushMessage("Fiche cadastrale", "Déjà chargé.", level=0, duration=2)
else:
    _mw._fiche_controller = FicheController()
    iface.messageBar().pushMessage("Fiche cadastrale", "Bouton ajouté.", level=0, duration=3)