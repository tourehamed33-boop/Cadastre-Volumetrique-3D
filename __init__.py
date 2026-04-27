def classFactory(iface):
    from .plugin import IsCadastre
    return IsCadastre(iface)