from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QLabel, QListWidget, QProgressBar, QGroupBox, QFileDialog
from PySide6.QtCore import Signal

class ImportPanel(QWidget):
    dossier_choisi = Signal(str)    # transporte le chemin du dossier
    generation_demandee = Signal()

    def __init__(self):
        """Initialise le panneau d'importation 
        avec un bouton pour choisir un dossier DICOM
        et un bouton pour générer le modèle 3D.
        """
        super().__init__()

        # 1. Création des widgets
        self.bouton_dossier = QPushButton("Choisir un dossier DICOM")
        self.label_dossier = QLabel("Aucun dossier sélectionné")
        self.liste_series = QListWidget()
        self.barre = QProgressBar()
        self.barre.setValue(0)
        self.bouton_generer = QPushButton("Générer le modèle 3D")
        self.bouton_generer.setEnabled(False)

        # 2. Layout
        layout = QVBoxLayout()
        layout.addWidget(self.bouton_dossier)
        layout.addWidget(self.label_dossier)
        layout.addWidget(self.liste_series)
        layout.addWidget(self.barre)
        layout.addWidget(self.bouton_generer)
        self.setLayout(layout)

        # 3. Connexions et réglages
        self.bouton_dossier.clicked.connect(self._choisir_dossier)
        self.bouton_generer.clicked.connect(self.generation_demandee.emit)
        self.bouton_dossier.setMinimumHeight(40)
        self.bouton_generer.setMinimumHeight(40)

    def _choisir_dossier(self):
        """Ouvre une boîte de dialogue pour choisir 
        un dossier DICOM et émet le signal dossier_choisi
        avec le chemin du dossier sélectionné.
        """
        dossier = QFileDialog.getExistingDirectory(self, "Choisir un dossier DICOM")
        if dossier:
            self.label_dossier.setText(dossier)
            self.bouton_generer.setEnabled(True)
            self.dossier_choisi.emit(dossier)

    def afficher_series(self, noms):
        """Affiche la liste des séries DICOM dans 
        le QListWidget."""
        self.liste_series.clear()
        self.liste_series.addItems(noms)

    def definir_progression(self, valeur):
        """Met à jour la valeur de la barre de progression."""
        self.barre.setValue(valeur)

