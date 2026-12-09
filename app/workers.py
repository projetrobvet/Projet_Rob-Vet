from PySide6.QtCore import QThread, Signal

from app.modules.pipeline import generer_modele

from app.modules.scan_robot import scanner
from app.modules.localisation import localiser, approcher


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

class _ThreadRobot(QThread):
    """Base des tâches robot : progression, résultat, erreur, arrêt demandé."""
    progression = Signal(int, str)
    termine = Signal(object)
    erreur = Signal(str)

    def __init__(self, **parametres):
        super().__init__()
        self.parametres = parametres
        self._arret = False

    def arreter(self):
        self._arret = True

    def travail(self):
        raise NotImplementedError

    def run(self):
        try:
            self.termine.emit(self.travail())
        except Exception as e:
            self.erreur.emit(str(e))


class ScanRobotThread(_ThreadRobot):
    def travail(self):
        scanner(**self.parametres, progression=self.progression.emit,
                doit_arreter=lambda: self._arret)
        return self.parametres["dossier_sortie"]


class LocalisationThread(_ThreadRobot):
    def travail(self):
        return localiser(**self.parametres, progression=self.progression.emit)


class ApprocheThread(_ThreadRobot):
    def travail(self):
        return approcher(**self.parametres, doit_arreter=lambda: self._arret)