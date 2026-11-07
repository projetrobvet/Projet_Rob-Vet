from PySide6.QtCore import QThread, Signal

from app.modules.pipeline import generer_modele
from app.modules.icp import maillage_open3d, simuler_et_recaler


class GenerationThread(QThread):
    """Exécute generer_modele hors du thread de l'interface."""
    progression = Signal(int, str)
    termine = Signal(str)   # chemin du fichier créé
    erreur = Signal(str)

    def __init__(self, **parametres):
        super().__init__()
        self.parametres = parametres

    def run(self):
        try:
            chemin = generer_modele(
                **self.parametres, progression=self.progression.emit
            )
            self.termine.emit(chemin)
        except Exception as e:
            self.erreur.emit(str(e))


class SimulationThread(QThread):
    """Simule la caméra et calcule le recalage ICP hors du thread Qt."""
    progression = Signal(int, str)
    termine = Signal(object)
    erreur = Signal(str)

    def __init__(self, points, triangles, config, roi=None):
        super().__init__()
        self.points = points
        self.triangles = triangles
        self.config = config
        self.roi = roi

    def run(self):
        try:
            mesh = maillage_open3d(self.points, self.triangles)
            result = simuler_et_recaler(
                mesh, self.config, roi=self.roi, progression=self.progression.emit
            )
            self.termine.emit(result)
        except Exception as error:
            self.erreur.emit(str(error))