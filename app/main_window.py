from PySide6.QtWidgets import QMainWindow

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Assisatant chirurgical")
        self.resize(1400, 850)

        self._creer_menu()

    def _creer_menu(self):
        menu_bar = self.menuBar()
        fichier = menu_bar.addMenu("&Fichier")
        afficher = menu_bar.addMenu("&Affichage")
        parametres = menu_bar.addMenu("&Paramètres")
        aide = menu_bar.addMenu("&Aide")
        fichier_action = fichier.addAction("Importer un dossier DICOM")
        quitter = fichier.addAction("Quitter")
        quitter.triggered.connect(self.close)