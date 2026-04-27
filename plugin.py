# -*- coding: utf-8 -*-

import importlib
import traceback

from qgis.PyQt.QtWidgets import QAction, QMessageBox
from qgis.PyQt.QtCore import QTimer
from qgis.utils import iface
from qgis.core import QgsProject


class IsCadastre:

    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.modules_loaded = False

        self.fiscal_tools_manager = None
        self.fiscal_dashboard_manager = None

        self._project_hook_connected = False
        self._startup_check_done = False
        self._startup_retry_count = 0
        self._max_startup_retries = 6

    def initGui(self):
        self.action = QAction("IS-CADASTRE", self.iface.mainWindow())
        self.action.triggered.connect(self.load_modules)

        self.iface.addPluginToMenu("IS-CADASTRE", self.action)
        self.iface.addToolBarIcon(self.action)

        if not self._project_hook_connected:
            try:
                QgsProject.instance().readProject.connect(self.on_project_loaded)
                self._project_hook_connected = True
            except Exception:
                pass

        self.load_modules()

    def unload(self):
        if self._project_hook_connected:
            try:
                QgsProject.instance().readProject.disconnect(self.on_project_loaded)
            except Exception:
                pass
            self._project_hook_connected = False

        ctrl = getattr(self.iface.mainWindow(), "_fiche_controller", None)
        tb = ctrl.tb if (ctrl and hasattr(ctrl, "tb") and ctrl.tb) else None

        if self.fiscal_dashboard_manager:
            try:
                self.fiscal_dashboard_manager.unload_toolbar(tb)
            except Exception:
                pass
            self.fiscal_dashboard_manager = None

        if self.fiscal_tools_manager:
            try:
                self.fiscal_tools_manager.unload_toolbar()
            except Exception:
                pass
            self.fiscal_tools_manager = None

        if self.action:
            try:
                self.iface.removePluginMenu("IS-CADASTRE", self.action)
            except Exception:
                pass
            try:
                self.iface.removeToolBarIcon(self.action)
            except Exception:
                pass
            self.action = None

        self.modules_loaded = False

    def _missing_layers(self):
        proj = QgsProject.instance()

        # Ajuste ici seulement si tes vrais noms changent
        needed = ["INF", "hauteur_batiment", "Limite_section"]
        missing = [name for name in needed if not proj.mapLayersByName(name)]
        return missing

    def _run_preprocessing_if_possible(self, show_warning=False):
        missing = self._missing_layers()

        if missing:
            if show_warning:
                self.iface.messageBar().pushWarning(
                    "IS-CADASTRE",
                    "Prétraitements ignorés : couches manquantes -> " + ", ".join(missing)
                )
            return False

        try:
            from . import MISE_A_JOURS_CHAMP_SECTION
            importlib.reload(MISE_A_JOURS_CHAMP_SECTION)

            from . import TABLE_ATTRIBUTAIRE
            importlib.reload(TABLE_ATTRIBUTAIRE)

            self.iface.messageBar().pushSuccess(
                "IS-CADASTRE",
                "Prétraitements exécutés : Section + Table attributaire."
            )
            return True

        except Exception as e:
            traceback.print_exc()
            if show_warning:
                self.iface.messageBar().pushCritical(
                    "IS-CADASTRE",
                    f"Erreur prétraitements : {e}"
                )
            return False

    def _startup_preprocessing_try(self):
        if self._startup_check_done:
            return

        ok = self._run_preprocessing_if_possible(show_warning=False)
        if ok:
            self._startup_check_done = True
            return

        self._startup_retry_count += 1
        if self._startup_retry_count < self._max_startup_retries:
            QTimer.singleShot(1500, self._startup_preprocessing_try)
        else:
            self._startup_check_done = True

    def on_project_loaded(self):
        self._startup_check_done = False
        self._startup_retry_count = 0
        QTimer.singleShot(2000, self._startup_preprocessing_try)

    def load_modules(self):
        if self.modules_loaded:
            self.iface.messageBar().pushInfo("IS-CADASTRE", "Déjà chargé.")
            return

        try:
            # 1) Interface principale
            from . import FICHE_CADASTRALE
            importlib.reload(FICHE_CADASTRALE)

            # 2) Bus et connecteurs
            from . import iscadastre_hook_bus
            importlib.reload(iscadastre_hook_bus)

            from . import bati_connector
            importlib.reload(bati_connector)

            from . import gis_statistiques_section_connector
            importlib.reload(gis_statistiques_section_connector)

            # 3) Outils fiscaux
            from . import fiscal_tools
            importlib.reload(fiscal_tools)

            if not self.fiscal_tools_manager:
                self.fiscal_tools_manager = fiscal_tools.FiscalToolsManager(self.iface)

            # 4) Dashboard fiscal
            from . import fiscal_dashboard
            importlib.reload(fiscal_dashboard)

            if not self.fiscal_dashboard_manager:
                self.fiscal_dashboard_manager = fiscal_dashboard.FiscalDashboardManager(
                    self.iface,
                    self.fiscal_tools_manager
                )

            # 5) Réutilise la vraie barre d’outils créée par FICHE_CADASTRALE
            ctrl = getattr(self.iface.mainWindow(), "_fiche_controller", None)
            if ctrl and hasattr(ctrl, "tb") and ctrl.tb:
                self.fiscal_tools_manager.init_toolbar(ctrl.tb)
                self.fiscal_dashboard_manager.init_toolbar(ctrl.tb)

            self.modules_loaded = True
            self.iface.messageBar().pushSuccess(
                "IS-CADASTRE",
                "Plugin chargé avec succès."
            )

            self._startup_check_done = False
            self._startup_retry_count = 0
            QTimer.singleShot(2000, self._startup_preprocessing_try)

        except Exception as e:
            traceback.print_exc()
            QMessageBox.critical(
                self.iface.mainWindow(),
                "IS-CADASTRE",
                f"Erreur au chargement du plugin :\n{e}"
            )