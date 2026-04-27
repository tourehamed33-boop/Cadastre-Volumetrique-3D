# -*- coding: utf-8 -*-
"""
iscadastre_hook_bus.py (VERSION STABLE)
"""

from qgis.utils import iface

def ensure_bus():
    mw = iface.mainWindow()
    ctrl = getattr(mw, "_fiche_controller", None)
    if ctrl is None:
        raise RuntimeError("FICHE_CADASTRALE.py non chargé.")

    # déjà installé ?
    if getattr(ctrl, "_isc_bus_installed", False):
        return ctrl

    ctrl._isc_open_single_base = ctrl.open_single
    ctrl._isc_hooks = []

    def dispatcher_open_single(feat, layer):

        # appel normal
        ctrl._isc_open_single_base(feat, layer)

        dialog = getattr(ctrl, "dialog", None)
        if dialog is None:
            return

        flds = layer.fields()
        attrs = feat.attributes()
        attr_map = {flds[i].name(): attrs[i] for i in range(len(flds))}

        # exécution des hooks
        for hook in ctrl._isc_hooks:
            try:
                hook(feat, layer, dialog, attr_map)
            except Exception as e:
                iface.messageBar().pushWarning(
                    "IS-CADASTRE Hook",
                    f"Hook error: {e}"
                )

    ctrl.open_single = dispatcher_open_single
    ctrl._isc_bus_installed = True
    return ctrl


def register_hook(name, func):
    ctrl = ensure_bus()

    # empêche doublons
    for existing in ctrl._isc_hooks:
        if existing.__name__ == func.__name__:
            return

    ctrl._isc_hooks.append(func)