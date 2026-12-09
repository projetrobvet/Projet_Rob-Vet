from PySide6.QtWidgets import (QWidget, QVBoxLayout, QFormLayout, QPushButton, QLabel,
                               QLineEdit, QDoubleSpinBox, QSpinBox, QProgressBar, QFileDialog)
from PySide6.QtCore import Signal


class RobotPanel(QWidget):
    scan_demande = Signal(dict)
    localisation_demandee = Signal(dict)
    approche_demandee = Signal(dict)
    arret_demande = Signal()

    def __init__(self):
        """Panneau « Localisation robot » : scan UR5 + L515, ICP, approche de la zone."""
        super().__init__()
        self.dossier_scan = None
        self._en_cours = False
        self._localisation_ok = False

        self.ip = QLineEdit("192.168.1.100")
        self.rayon = QDoubleSpinBox()
        self.rayon.setRange(25, 60)
        self.rayon.setValue(30)
        self.rayon.setSuffix(" cm")
        self.angle = QDoubleSpinBox()
        self.angle.setRange(5, 30)
        self.angle.setValue(15)
        self.angle.setSuffix(" °")
        self.pas = QSpinBox()
        self.pas.setRange(4, 12)
        self.pas.setValue(8)
        self.voxel = QDoubleSpinBox()
        self.voxel.setRange(1, 5)
        self.voxel.setValue(2)
        self.voxel.setSuffix(" mm")
        self.distance = QDoubleSpinBox()
        self.distance.setRange(3, 40)
        self.distance.setValue(10)
        self.distance.setSuffix(" cm")

        self.bouton_scan = QPushButton("1. Scanner (UR5 + L515)")
        self.bouton_dossier = QPushButton("Choisir un scan existant...")
        self.bouton_dossier.setProperty("secondaire", True)
        self.bouton_loc = QPushButton("2. Localiser la vertèbre (ICP)")
        self.bouton_approche = QPushButton("3. Approcher la zone")
        self.bouton_arret = QPushButton("ARRÊT")
        self.bouton_arret.setStyleSheet("background:#c0392b;color:white;font-weight:bold;")
        for b in (self.bouton_scan, self.bouton_dossier, self.bouton_loc,
                  self.bouton_approche, self.bouton_arret):
            b.setMinimumHeight(40)

        self.barre = QProgressBar()
        self.label_etat = QLabel("")
        self.label_scan = QLabel("Aucun scan")
        self.label_resultat = QLabel("")
        for label in (self.label_etat, self.label_scan, self.label_resultat):
            label.setWordWrap(True)

        formulaire = QFormLayout()
        formulaire.addRow("IP du robot :", self.ip)
        formulaire.addRow("Distance du pivot :", self.rayon)
        formulaire.addRow("Angle de balayage :", self.angle)
        formulaire.addRow("Pas par balayage :", self.pas)
        formulaire.addRow("Voxel ICP :", self.voxel)
        formulaire.addRow("Distance d'approche :", self.distance)

        layout = QVBoxLayout()
        layout.addLayout(formulaire)
        layout.addWidget(self.bouton_scan)
        layout.addWidget(self.bouton_dossier)
        layout.addWidget(self.label_scan)
        layout.addWidget(self.bouton_loc)
        layout.addWidget(self.label_resultat)
        layout.addWidget(self.bouton_approche)
        layout.addWidget(self.barre)
        layout.addWidget(self.label_etat)
        layout.addWidget(self.bouton_arret)
        layout.addStretch()
        self.setLayout(layout)

        self.bouton_scan.clicked.connect(self._demander_scan)
        self.bouton_dossier.clicked.connect(self._choisir_scan)
        self.bouton_loc.clicked.connect(self._demander_localisation)
        self.bouton_approche.clicked.connect(self._demander_approche)
        self.bouton_arret.clicked.connect(self.arret_demande.emit)

        self.setEnabled(False)           # actif seulement quand un modèle est chargé
        self._maj_boutons()

    def preparer(self):
        """Appelé quand un nouveau modèle est chargé."""
        self.setEnabled(True)
        self._localisation_ok = False
        self.label_resultat.setText("")
        self._maj_boutons()

    def _maj_boutons(self):
        libre = not self._en_cours
        self.bouton_scan.setEnabled(libre)
        self.bouton_dossier.setEnabled(libre)
        self.bouton_loc.setEnabled(libre and self.dossier_scan is not None)
        self.bouton_approche.setEnabled(libre and self._localisation_ok)
        self.bouton_arret.setEnabled(self._en_cours)

    def _demander_scan(self):
        self.scan_demande.emit({
            "ip": self.ip.text().strip(), "rayon": self.rayon.value() / 100,
            "angle_deg": self.angle.value(), "n": self.pas.value(),
        })

    def _choisir_scan(self):
        dossier = QFileDialog.getExistingDirectory(self, "Dossier d'un scan", "data/scans_robot")
        if dossier:
            self.definir_scan(dossier)

    def _demander_localisation(self):
        self.localisation_demandee.emit({
            "dossier_scan": self.dossier_scan, "voxel_mm": self.voxel.value(), "n_starts": 30,
        })

    def _demander_approche(self):
        self.approche_demandee.emit({
            "ip": self.ip.text().strip(), "distance": self.distance.value() / 100,
        })

    def definir_scan(self, dossier):
        self.dossier_scan = dossier
        self._localisation_ok = False
        self.label_scan.setText(f"Scan : {dossier}")
        self.label_resultat.setText("")
        self._maj_boutons()

    def definir_en_cours(self, en_cours):
        self._en_cours = en_cours
        if not en_cours:
            self.barre.setValue(0)
        self._maj_boutons()

    def definir_progression(self, valeur, message):
        self.barre.setValue(valeur)
        self.label_etat.setText(message)

    def afficher_localisation(self, resultat, acceptable):
        self._localisation_ok = acceptable
        verdict = ("Localisation acceptable." if acceptable
                   else "Localisation insuffisante : n'approchez pas.")
        self.label_resultat.setText(
            f"Fitness {resultat['fitness']:.2f} | RMSE {resultat['rmse_mm']:.2f} mm | "
            f"P95 {resultat['p95_mm']:.2f} mm\n{verdict}"
        )
        self._maj_boutons()