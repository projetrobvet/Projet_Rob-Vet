from PySide6.QtCore import QThread, Signal

from app.modules.pipeline import generer_modele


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