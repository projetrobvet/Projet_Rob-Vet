from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QPushButton, QLabel, QListWidget,
    QProgressBar, QGroupBox, QFileDialog, QSpinBox,
)
from PySide6.QtCore import Signal


class ImportPanel(QWidget):
    dossier_choisi = Signal(str)    # transporte le chemin du dossier
    generation_demandee = Signal()

    def __init__(self):
        """Panneau d'import : dossier DICOM, paramètres, génération."""
        super().__init__()

        # 1. Création des widgets
        self.bouton_dossier = QPushButton("Choisir un dossier DICOM")
        self.label_dossier = QLabel("Aucun dossier sélectionné")
        self.liste_series = QListWidget()

        self.seuil_bas = QSpinBox()
        self.seuil_bas.setRange(-1000, 4000)
        self.seuil_bas.setValue(250)
        self.seuil_bas.setSuffix(" HU")

        self.seuil_haut = QSpinBox()
        self.seuil_haut.setRange(-1000, 10000)
        self.seuil_haut.setValue(3000)
        self.seuil_haut.setSuffix(" HU")

        self.z_debut = QSpinBox()
        self.z_fin = QSpinBox()
        self.z_debut.setRange(0, 0)
        self.z_fin.setRange(0, 0)

        self.barre = QProgressBar()
        self.barre.setValue(0)
        self.label_etat = QLabel("")
        self.bouton_generer = QPushButton("Générer le modèle 3D")
        self.bouton_generer.setEnabled(False)

        # 2. Groupe des paramètres
        groupe = QGroupBox("Paramètres de génération")
        formulaire = QFormLayout()
        formulaire.addRow("Seuil bas :", self.seuil_bas)
        formulaire.addRow("Seuil haut :", self.seuil_haut)
        formulaire.addRow("Première coupe :", self.z_debut)
        formulaire.addRow("Dernière coupe :", self.z_fin)
        groupe.setLayout(formulaire)

        # 3. Layout principal
        layout = QVBoxLayout()
        layout.addWidget(self.bouton_dossier)
        layout.addWidget(self.label_dossier)
        layout.addWidget(self.liste_series)
        layout.addWidget(groupe)
        layout.addWidget(self.barre)
        layout.addWidget(self.label_etat)
        layout.addWidget(self.bouton_generer)
        self.setLayout(layout)

        # 4. Connexions et réglages
        self.bouton_dossier.clicked.connect(self._choisir_dossier)
        self.bouton_generer.clicked.connect(self.generation_demandee.emit)
        self.bouton_dossier.setMinimumHeight(40)
        self.bouton_generer.setMinimumHeight(40)

    def _choisir_dossier(self):
        """Ouvre le sélecteur de dossier et émet dossier_choisi."""
        dossier = QFileDialog.getExistingDirectory(self, "Choisir un dossier DICOM")
        if dossier:
            self.label_dossier.setText(dossier)
            self.bouton_generer.setEnabled(True)
            self.dossier_choisi.emit(dossier)

    def afficher_series(self, noms):
        """Affiche la liste des séries DICOM."""
        self.liste_series.clear()
        self.liste_series.addItems(noms)

    def definir_nombre_coupes(self, n):
        """Règle les bornes des coupes selon la série. Par défaut : 200 premières coupes."""
        self.z_debut.setRange(0, n - 1)
        self.z_fin.setRange(1, n)
        self.z_debut.setValue(0)
        self.z_fin.setValue(min(n, 200))

    def parametres(self):
        """Renvoie les paramètres saisis, prêts pour la génération."""
        return {
            "seuil_bas": self.seuil_bas.value(),
            "seuil_haut": self.seuil_haut.value(),
            "z_debut": self.z_debut.value(),
            "z_fin": self.z_fin.value(),
        }

    def definir_progression(self, valeur, message=""):
        """Met à jour la barre et le texte d'état."""
        self.barre.setValue(valeur)
        self.label_etat.setText(message)

    def definir_en_cours(self, en_cours):
        """Bloque les boutons pendant une génération."""
        self.bouton_generer.setEnabled(not en_cours)
        self.bouton_dossier.setEnabled(not en_cours)