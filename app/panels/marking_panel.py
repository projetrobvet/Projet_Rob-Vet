from PySide6.QtWidgets import QWidget, QVBoxLayout, QFormLayout, QPushButton, QLabel, QDoubleSpinBox
from PySide6.QtCore import Signal


class MarkingPanel(QWidget):
    rayon_change = Signal(float)
    reinitialiser_demande = Signal()
    enregistrer_demande = Signal()
    charger_demande = Signal()

    def __init__(self):
        """Panneau des réglages du marquage : rayon, réinitialisation, aire, sauvegarde."""
        super().__init__()

        self.rayon = QDoubleSpinBox()
        self.rayon.setRange(0.5, 30.0)
        self.rayon.setSingleStep(0.5)
        self.rayon.setValue(3.0)
        self.rayon.setSuffix(" mm")
        self.bouton_reset = QPushButton("Réinitialiser la zone")
        self.bouton_enregistrer = QPushButton("Enregistrer la zone...")
        self.bouton_charger = QPushButton("Charger une zone...")
        self.label_aire = QLabel("Aire marquée : 0.0 mm²")

        self.bouton_reset.setProperty("secondaire", True)
        self.bouton_charger.setProperty("secondaire", True)
        for b in (self.bouton_reset, self.bouton_enregistrer, self.bouton_charger):
            b.setMinimumHeight(40)

        formulaire = QFormLayout()
        formulaire.addRow("Rayon du pinceau :", self.rayon)

        layout = QVBoxLayout()
        layout.addLayout(formulaire)
        layout.addWidget(self.bouton_reset)
        layout.addWidget(self.label_aire)
        layout.addWidget(self.bouton_enregistrer)
        layout.addWidget(self.bouton_charger)
        layout.addStretch()
        self.setLayout(layout)

        self.rayon.valueChanged.connect(self.rayon_change.emit)
        self.bouton_reset.clicked.connect(self.reinitialiser_demande.emit)
        self.bouton_enregistrer.clicked.connect(self.enregistrer_demande.emit)
        self.bouton_charger.clicked.connect(self.charger_demande.emit)

        self.setEnabled(False)   # actif seulement quand un modèle est chargé

    def preparer(self):
        """Appelé quand un nouveau modèle est chargé."""
        self.setEnabled(True)
        self.afficher_aire(0.0)

    def afficher_aire(self, aire):
        self.label_aire.setText(f"Aire marquée : {aire:.1f} mm²")