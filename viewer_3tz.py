# -*- coding: utf-8 -*-
"""
viewer_3tz.py
-------------
Viewer 3D intégré dans QGIS via CesiumJS.

Fonctionnement :
  1. L'utilisateur choisit son fichier .3tz (= zip de 3D Tiles)
  2. Le fichier est extrait dans un dossier temporaire
  3. Un serveur HTTP local (thread daemon) sert les tuiles
  4. QWebEngineView charge CesiumJS → affiche les tuiles 3D
  5. fly_to_lot(bbox, crs) transforme les coords et centre la caméra

Usage depuis FICHE_CADASTRALE.py :
    from viewer_3tz import get_or_create_dock, fly_to_lot
    dock = get_or_create_dock()
    fly_to_lot(lot_bbox, source_layer_crs)
"""

import os
import sys
import json
import zipfile
import tempfile
import shutil
import threading
import socket
import time
from functools import partial

from qgis.PyQt.QtCore import Qt, QUrl, QSettings, QTimer, pyqtSignal, QObject
from qgis.PyQt.QtWidgets import (
    QDockWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QFileDialog, QSizePolicy,
    QProgressBar, QFrame, QApplication
)
from qgis.PyQt.QtGui import QFont, QColor

from qgis.core import (
    QgsProject, QgsCoordinateTransform,
    QgsCoordinateReferenceSystem, QgsPointXY
)
from qgis.utils import iface

# ── WebEngine ─────────────────────────────────────────────────────────────────
try:
    from qgis.PyQt.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings
    _HAS_WEBENGINE = True
except ImportError:
    try:
        from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineSettings
        _HAS_WEBENGINE = True
    except ImportError:
        _HAS_WEBENGINE = False

# ── sip ───────────────────────────────────────────────────────────────────────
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
# Serveur HTTP local (thread daemon)
# =============================================================================

class _CORSHandler:
    """Mixin pour ajouter les headers CORS à SimpleHTTPRequestHandler."""

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass  # Silence les logs HTTP dans la console QGIS


def _make_handler_class(directory: str):
    """Crée un handler HTTP servant le dossier donné."""
    try:
        from http.server import SimpleHTTPRequestHandler

        class _Handler(_CORSHandler, SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=directory, **kwargs)

        return _Handler
    except TypeError:
        # Python < 3.7 : directory kwarg non disponible → os.chdir fallback
        from http.server import SimpleHTTPRequestHandler
        import os

        class _Handler(_CORSHandler, SimpleHTTPRequestHandler):
            def translate_path(self, path):
                # Force le répertoire racine
                import posixpath, urllib.parse
                path = path.split('?', 1)[0].split('#', 1)[0]
                path = posixpath.normpath(urllib.parse.unquote(path))
                words = path.split('/')
                words = filter(None, words)
                p = directory
                for word in words:
                    if os.path.dirname(word) or word in (os.curdir, os.pardir):
                        continue
                    p = os.path.join(p, word)
                return p

        return _Handler


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('localhost', 0))
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return s.getsockname()[1]


class TileServer:
    """
    Serveur HTTP local qui sert le contenu extrait d'un fichier 3TZ.
    Tourne dans un thread daemon (s'arrête automatiquement à la fin du process).
    """

    def __init__(self):
        self._server = None
        self._thread = None
        self._port = None
        self._root_dir = None
        self._temp_dir = None

    @property
    def port(self) -> int:
        return self._port

    @property
    def running(self) -> bool:
        return self._server is not None

    def extract_and_start(self, path_3tz: str, progress_cb=None) -> bool:
        """
        Extrait le fichier 3TZ vers un dossier temporaire et démarre le serveur.
        progress_cb(pct: int, msg: str) → appelé pendant l'extraction.
        Retourne True si succès.
        """
        self.stop()

        # ── Extraction ──────────────────────────────────────────────────────
        tmp = tempfile.mkdtemp(prefix="qgis_3tz_")
        self._temp_dir = tmp

        try:
            with zipfile.ZipFile(path_3tz, 'r') as zf:
                members = zf.namelist()
                total = len(members)
                for i, member in enumerate(members):
                    zf.extract(member, tmp)
                    if progress_cb and i % max(1, total // 20) == 0:
                        pct = int((i + 1) / total * 100)
                        progress_cb(pct, f"Extraction {pct}%…")
        except Exception as e:
            shutil.rmtree(tmp, ignore_errors=True)
            self._temp_dir = None
            return False

        # ── Cherche tileset.json ─────────────────────────────────────────────
        root_dir = self._find_tileset_root(tmp)
        if root_dir is None:
            shutil.rmtree(tmp, ignore_errors=True)
            self._temp_dir = None
            return False

        self._root_dir = root_dir

        # ── Démarre le serveur ───────────────────────────────────────────────
        port = _find_free_port()
        handler = _make_handler_class(root_dir)

        from http.server import HTTPServer
        server = HTTPServer(('localhost', port), handler)
        server.daemon_threads = True

        self._server = server
        self._port = port

        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        self._thread = t

        if progress_cb:
            progress_cb(100, "Serveur démarré ✅")
        return True

    def stop(self):
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
            self._server = None
            self._port = None
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None
            self._root_dir = None

    def _find_tileset_root(self, base_dir: str):
        """Trouve le dossier contenant tileset.json (racine des 3D Tiles)."""
        # Cherche à la racine
        if os.path.exists(os.path.join(base_dir, 'tileset.json')):
            return base_dir
        # Cherche en profondeur (max 4 niveaux)
        for root, dirs, files in os.walk(base_dir):
            if 'tileset.json' in files:
                return root
        return None


# =============================================================================
# HTML CesiumJS embarqué
# =============================================================================

def _build_cesium_html(tileset_url: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <title>Viewer 3TZ</title>
  <script src="https://cesium.com/downloads/cesiumjs/releases/1.114/Build/Cesium/Cesium.js"></script>
  <link href="https://cesium.com/downloads/cesiumjs/releases/1.114/Build/Cesium/Widgets/widgets.css" rel="stylesheet">
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{ width: 100%; height: 100%; background: #0a0a1a; overflow: hidden; }}
    #cesiumContainer {{ width: 100%; height: 100%; }}
    #overlay {{
      position: absolute; top: 10px; left: 50%; transform: translateX(-50%);
      background: rgba(10,20,40,0.82); color: #e0f0ff; padding: 7px 18px;
      border-radius: 20px; font-family: Segoe UI, sans-serif; font-size: 13px;
      border: 1px solid rgba(100,200,255,0.3); pointer-events: none;
      backdrop-filter: blur(4px); display: none;
    }}
    #statusBar {{
      position: absolute; bottom: 8px; left: 50%; transform: translateX(-50%);
      background: rgba(10,20,40,0.75); color: #94c8f0; padding: 4px 14px;
      border-radius: 12px; font-family: Segoe UI, sans-serif; font-size: 11px;
      border: 1px solid rgba(100,200,255,0.2); pointer-events: none;
    }}
  </style>
</head>
<body>
  <div id="cesiumContainer"></div>
  <div id="overlay" id="overlay">📍 Centrage sur le lot…</div>
  <div id="statusBar">🌐 Viewer 3TZ — données locales</div>

  <script>
    // Désactive les ressources Ion (on charge tout localement)
    Cesium.Ion.defaultAccessToken = undefined;

    const viewer = new Cesium.Viewer('cesiumContainer', {{
      imageryProvider: new Cesium.SingleTileImageryProvider({{
        url: 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAC0lEQVQI12NgAAIABQAABjE+ibYAAAAASUVORK5CYII='
      }}),
      baseLayerPicker    : false,
      geocoder           : false,
      homeButton         : true,
      sceneModePicker    : false,
      navigationHelpButton: true,
      animation          : false,
      timeline           : false,
      fullscreenButton   : false,
      infoBox            : false,
      selectionIndicator : false,
      requestRenderMode  : false,
    }});

    // Fond de ciel sobre
    viewer.scene.backgroundColor = Cesium.Color.fromCssColorString('#0a0e1a');
    viewer.scene.skyBox.show = true;
    viewer.scene.skyAtmosphere.show = true;

    let _tileset = null;
    let _tilesetLoaded = false;

    // ── Chargement du tileset ────────────────────────────────────────────────
    async function loadTileset(url) {{
      try {{
        if (_tileset) {{
          viewer.scene.primitives.remove(_tileset);
          _tileset = null;
        }}
        _tilesetLoaded = false;
        document.getElementById('statusBar').textContent = '⏳ Chargement du tileset…';

        const ts = await Cesium.Cesium3DTileset.fromUrl(url, {{
          maximumScreenSpaceError: 4,
          skipLevelOfDetail: true,
          preferLeaves: true,
        }});

        _tileset = viewer.scene.primitives.add(ts);
        _tilesetLoaded = true;

        document.getElementById('statusBar').textContent =
          '✅ 3TZ chargé — ' + new URL(url).host;

        // Zoom initial sur le modèle complet
        await viewer.zoomTo(_tileset);
        return true;
      }} catch(e) {{
        document.getElementById('statusBar').textContent = '❌ Erreur : ' + e.message;
        console.error('loadTileset error:', e);
        return false;
      }}
    }}

    // ── Fly-to depuis Python ─────────────────────────────────────────────────
    function flyToLot(lon, lat, altMeters) {{
      const overlay = document.getElementById('overlay');
      overlay.style.display = 'block';
      overlay.textContent = '📍 Centrage sur le lot…';

      viewer.camera.flyTo({{
        destination: Cesium.Cartesian3.fromDegrees(lon, lat, altMeters),
        orientation: {{
          heading : Cesium.Math.toRadians(0.0),
          pitch   : Cesium.Math.toRadians(-50.0),
          roll    : 0.0
        }},
        duration: 1.8,
        complete: function() {{
          overlay.style.display = 'none';
          document.getElementById('statusBar').textContent =
            '📍 Lot centré — lon ' + lon.toFixed(5) + '° lat ' + lat.toFixed(5) + '°';
        }}
      }});
    }}

    // ── Démarrage automatique ────────────────────────────────────────────────
    loadTileset('{tileset_url}');
  </script>
</body>
</html>"""


# =============================================================================
# Dock Widget principal
# =============================================================================

class Viewer3TZDock(QDockWidget):
    """
    Dock QGIS intégrant un viewer 3D CesiumJS pour fichiers .3tz.
    """

    SETTINGS_KEY_PATH = "viewer_3tz/last_path"

    def __init__(self, parent=None):
        super().__init__("🌐 Viewer 3TZ — Vue 3D intégrée", parent)
        self.setObjectName("Viewer3TZDock")
        self.setAllowedAreas(
            Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea |
            Qt.TopDockWidgetArea | Qt.BottomDockWidgetArea
        )
        self.setMinimumSize(600, 420)

        self._server = TileServer()
        self._current_3tz = None

        self._build_ui()
        self._try_restore_last_path()

    # ── Construction UI ───────────────────────────────────────────────────────

    def _build_ui(self):
        container = QWidget()
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(0)

        # Toolbar
        toolbar = QWidget()
        toolbar.setStyleSheet(
            "background: #0f172a; border-bottom: 1px solid #1e3a5f;"
        )
        toolbar.setFixedHeight(44)
        hbox = QHBoxLayout(toolbar)
        hbox.setContentsMargins(8, 4, 8, 4)
        hbox.setSpacing(6)

        self.btn_choose = QPushButton("📂 Choisir fichier 3TZ")
        self.btn_choose.setStyleSheet(self._btn_style("#1e3a5f", "#3b82f6"))
        self.btn_choose.clicked.connect(self._on_choose_file)
        hbox.addWidget(self.btn_choose)

        self.btn_reload = QPushButton("🔄")
        self.btn_reload.setFixedWidth(36)
        self.btn_reload.setToolTip("Recharger le fichier courant")
        self.btn_reload.setStyleSheet(self._btn_style("#1e3a5f", "#0ea5e9"))
        self.btn_reload.clicked.connect(self._on_reload)
        self.btn_reload.setEnabled(False)
        hbox.addWidget(self.btn_reload)

        self.lbl_file = QLabel("Aucun fichier 3TZ chargé")
        self.lbl_file.setStyleSheet("color: #64748b; font-size: 12px; padding: 0 4px;")
        self.lbl_file.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        hbox.addWidget(self.lbl_file)

        vbox.addWidget(toolbar)

        # Barre de progression (cachée par défaut)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet(
            "QProgressBar { background: #0f172a; border: none; }"
            "QProgressBar::chunk { background: #3b82f6; }"
        )
        self.progress.hide()
        vbox.addWidget(self.progress)

        # Status bar
        self.lbl_status = QLabel("💡 Choisissez un fichier .3tz pour démarrer")
        self.lbl_status.setStyleSheet(
            "background: #0f172a; color: #64748b; font-size: 11px;"
            "padding: 3px 10px; border-bottom: 1px solid #1e3a5f;"
        )
        vbox.addWidget(self.lbl_status)

        # WebEngine ou fallback
        if _HAS_WEBENGINE:
            self.web = QWebEngineView()
            self.web.settings().setAttribute(
                QWebEngineSettings.LocalContentCanAccessRemoteUrls, True
            )
            self.web.settings().setAttribute(
                QWebEngineSettings.JavascriptEnabled, True
            )
            self.web.setStyleSheet("background:#0a0e1a;")
            vbox.addWidget(self.web)
        else:
            lbl = QLabel(
                "⚠️  QWebEngineView non disponible dans cette installation QGIS.\n\n"
                "Installez PyQtWebEngine :\n"
                "  pip install PyQtWebEngine\n"
                "ou utilisez une version de QGIS incluant Qt WebEngine."
            )
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet("color:#f97316; font-size:13px; background:#0a0e1a; padding:20px;")
            vbox.addWidget(lbl)
            self.web = None

        self.setWidget(container)

    @staticmethod
    def _btn_style(bg, hover):
        return (
            f"QPushButton {{ background:{bg}; color:#e2e8f0; border:1px solid #1e3a5f;"
            f" border-radius:6px; padding:4px 10px; font-size:12px; }}"
            f"QPushButton:hover {{ background:{hover}; color:#fff; }}"
            f"QPushButton:disabled {{ color:#475569; background:#0f172a; }}"
        )

    # ── Persistance chemin ────────────────────────────────────────────────────

    def _try_restore_last_path(self):
        s = QSettings()
        last = s.value(self.SETTINGS_KEY_PATH, "")
        if last and os.path.isfile(last):
            self._load_3tz(last)

    def _save_path(self, path: str):
        QSettings().setValue(self.SETTINGS_KEY_PATH, path)

    # ── Actions boutons ───────────────────────────────────────────────────────

    def _on_choose_file(self):
        s = QSettings()
        last_dir = os.path.dirname(s.value(self.SETTINGS_KEY_PATH, "") or "")
        path, _ = QFileDialog.getOpenFileName(
            self, "Sélectionner le fichier 3TZ", last_dir,
            "Fichiers 3D Tiles (*.3tz *.zip);;Tous les fichiers (*)"
        )
        if path:
            self._load_3tz(path)

    def _on_reload(self):
        if self._current_3tz:
            self._load_3tz(self._current_3tz)

    # ── Chargement 3TZ ───────────────────────────────────────────────────────

    def _load_3tz(self, path: str):
        if not os.path.isfile(path):
            self._set_status(f"❌ Fichier introuvable : {path}", error=True)
            return

        self._current_3tz = path
        fname = os.path.basename(path)
        self.lbl_file.setText(fname)
        self.lbl_file.setStyleSheet("color:#94a3b8; font-size:12px; padding:0 4px;")
        self.btn_reload.setEnabled(True)
        self.btn_choose.setEnabled(False)
        self.btn_reload.setEnabled(False)

        self._set_status(f"⏳ Extraction de {fname}…")
        self.progress.show()
        self.progress.setValue(0)

        QApplication.processEvents()

        # Extraction + démarrage serveur
        def _progress(pct, msg):
            self.progress.setValue(pct)
            self._set_status(msg)
            QApplication.processEvents()

        ok = self._server.extract_and_start(path, progress_cb=_progress)

        self.progress.hide()
        self.btn_choose.setEnabled(True)
        self.btn_reload.setEnabled(True)

        if not ok:
            self._set_status("❌ Échec de l'extraction. Vérifiez que le fichier est un zip 3D Tiles valide.", error=True)
            return

        self._save_path(path)
        self._set_status(f"✅ {fname} chargé — serveur sur le port {self._server.port}")

        # Charge la page CesiumJS
        if self.web is not None:
            tileset_url = f"http://localhost:{self._server.port}/tileset.json"
            html = _build_cesium_html(tileset_url)
            self.web.setHtml(html, QUrl(f"http://localhost:{self._server.port}/"))

    # ── API publique : centrer sur un lot ────────────────────────────────────

    def fly_to_lot(self, bbox, source_crs=None, altitude_m: float = None):
        """
        Centre le viewer CesiumJS sur l'emprise du lot.

        bbox       : QgsRectangle (bbox du lot dans le CRS de la couche)
        source_crs : QgsCoordinateReferenceSystem de la couche source
        altitude_m : altitude caméra en mètres (auto si None)
        """
        if self.web is None:
            return

        # ── Transformation vers WGS84 ─────────────────────────────────────
        center = bbox.center()
        lon, lat = center.x(), center.y()

        if source_crs is not None:
            try:
                wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
                if source_crs.authid() != "EPSG:4326":
                    xform = QgsCoordinateTransform(
                        source_crs, wgs84, QgsProject.instance()
                    )
                    pt = xform.transform(QgsPointXY(center.x(), center.y()))
                    lon, lat = pt.x(), pt.y()

                    # Taille du lot en mètres (approximative via coins transformés)
                    try:
                        pts = [
                            xform.transform(QgsPointXY(bbox.xMinimum(), bbox.yMinimum())),
                            xform.transform(QgsPointXY(bbox.xMaximum(), bbox.yMaximum())),
                        ]
                        import math
                        # Conversion deg → mètres approximative (1° ≈ 111km)
                        dx = abs(pts[1].x() - pts[0].x()) * 111320 * abs(math.cos(math.radians(lat)))
                        dy = abs(pts[1].y() - pts[0].y()) * 110540
                        diag_m = math.hypot(dx, dy)
                    except Exception:
                        diag_m = 200.0
                else:
                    # Déjà en WGS84
                    import math
                    dx = abs(bbox.width())  * 111320 * abs(math.cos(math.radians(lat)))
                    dy = abs(bbox.height()) * 110540
                    diag_m = math.hypot(dx, dy)
            except Exception:
                diag_m = 200.0
        else:
            import math
            diag_m = math.hypot(abs(bbox.width()), abs(bbox.height())) or 200.0

        # ── Altitude caméra ──────────────────────────────────────────────
        if altitude_m is None:
            altitude_m = max(diag_m * 3.0, 150.0)

        # ── Appel JavaScript ─────────────────────────────────────────────
        js = f"flyToLot({lon:.8f}, {lat:.8f}, {altitude_m:.1f});"
        self.web.page().runJavaScript(js)

        # S'assurer que le dock est visible
        self.show()
        self.raise_()

    # ── Status helper ─────────────────────────────────────────────────────────

    def _set_status(self, msg: str, error: bool = False):
        color = "#f97316" if error else "#64748b"
        self.lbl_status.setStyleSheet(
            f"background:#0f172a; color:{color}; font-size:11px;"
            "padding:3px 10px; border-bottom:1px solid #1e3a5f;"
        )
        self.lbl_status.setText(msg)

    # ── Nettoyage ─────────────────────────────────────────────────────────────

    def closeEvent(self, event):
        # On cache plutôt que de fermer (pour garder le serveur actif)
        event.ignore()
        self.hide()


# =============================================================================
# Singleton + API publique
# =============================================================================

_dock_instance = None


def get_or_create_dock() -> "Viewer3TZDock":
    """
    Retourne le dock singleton (crée et ajoute à QGIS si nécessaire).
    Sûr à appeler plusieurs fois.
    """
    global _dock_instance

    mw = iface.mainWindow()

    # Vérifier si l'instance existante est encore valide
    if _dock_instance is not None and not _is_deleted(_dock_instance):
        return _dock_instance

    if not _HAS_WEBENGINE:
        from qgis.PyQt.QtWidgets import QMessageBox
        QMessageBox.warning(
            mw, "Viewer 3TZ",
            "QWebEngineView n'est pas disponible dans cette installation QGIS.\n\n"
            "Le viewer 3TZ intégré ne peut pas démarrer.\n"
            "Essayez avec une version de QGIS qui inclut Qt WebEngine."
        )
        return None

    dock = Viewer3TZDock(mw)
    mw.addDockWidget(Qt.BottomDockWidgetArea, dock)
    _dock_instance = dock
    return dock


def fly_to_lot(bbox, source_crs=None, altitude_m: float = None):
    """
    Raccourci : ouvre le dock et centre sur le lot.
    Appel depuis FICHE_CADASTRALE.py.
    """
    dock = get_or_create_dock()
    if dock is None:
        return
    dock.show()
    dock.raise_()

    if not dock._server.running:
        # Serveur pas encore démarré : juste afficher, l'utilisateur doit choisir un fichier
        return

    dock.fly_to_lot(bbox, source_crs=source_crs, altitude_m=altitude_m)