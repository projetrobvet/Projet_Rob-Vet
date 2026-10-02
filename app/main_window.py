from PySide6.QtWidgets import QMainWindow, QLabel, QDockWidget
from PySide6.QtCore import Qt

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Assistant chirurgical")
        self.resize(1400, 850)
        self._creer_menu()
        self._creer_zone_centrale()
        self._creer_docks()
        self._creer_barre_etat()


    def _creer_menu(self):
        """Crée la barre de menu de l'application avec les
        menus "Fichier", "Affichage", "Paramètres" et "Aide".
        """
        menu_bar = self.menuBar()
        fichier = menu_bar.addMenu("&Fichier")
        afficher = menu_bar.addMenu("&Affichage")
        parametres = menu_bar.addMenu("&Paramètres")
        aide = menu_bar.addMenu("&Aide")
        fichier_action = fichier.addAction("Importer un dossier DICOM")
        quitter = fichier.addAction("Quitter")
        quitter.triggered.connect(self.close)

    def _creer_zone_centrale(self):
        """Crée la zone centrale de l'application avec
        un QLabel affichant """
        self.vue3d = QLabel("Vue 3D")
        self.vue3d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.vue3d.setStyleSheet("background-color: #2b2b2b; color; white;")
        self.setCentralWidget(self.vue3d)

    def _creer_docks(self):
        """Crée les docks de l'application avec
        un QLabel affichant un texte temporaire.
        """
        self.docks_outils = QDockWidget("Outils", self)
        self.docks_outils.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.docks_outils)

        self.docks_securite = QDockWidget("Sécurité", self)
        self.docks_securite.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.docks_securite)

        self.docks_journal = QDockWidget("Journal", self)
        self.docks_journal.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.docks_journal)

        self.menuBar().actions()[1].menu().addAction(self.docks_outils.toggleViewAction())
        self.menuBar().actions()[1].menu().addAction(self.docks_securite.toggleViewAction())
        self.menuBar().actions()[1].menu().addAction(self.docks_journal.toggleViewAction())

    def _creer_barre_etat(self):
        """Crée la barre d'état de l'application."""
        self.statusBar().showMessage("Prêt")
    

