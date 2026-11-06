"""Réglages et résultats de la simulation caméra virtuelle / ICP."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.modules.simu_cam import CameraConfig


class SimulationPanel(QWidget):
    simulation_demandee = Signal(object)
    effacer_demande = Signal()

    def __init__(self):
        super().__init__()
        self._modele_disponible = False
        self._scan_disponible = False
        self._en_cours = False

        camera_group = QGroupBox("Caméra virtuelle")
        camera_form = QFormLayout()

        self.resolution = QComboBox()
        for label, width, height in (
            ("320 × 240", 320, 240),
            ("640 × 360", 640, 360),
            ("1280 × 720", 1280, 720),
        ):
            self.resolution.addItem(label, (width, height))
        self.resolution.setCurrentIndex(1)

        self.distance = self._decimal(70, 500, 150, 5, " mm")
        self.bruit = self._decimal(0, 10, 0.5, 0.1, " mm")
        self.pixels_manquants = self._decimal(0, 99, 3, 1, " %")

        camera_form.addRow("Résolution :", self.resolution)
        camera_form.addRow("Distance caméra :", self.distance)
        camera_form.addRow("Bruit de profondeur :", self.bruit)
        camera_form.addRow("Pixels manquants :", self.pixels_manquants)
        camera_group.setLayout(camera_form)

        icp_group = QGroupBox("Recalage ICP")
        icp_form = QFormLayout()
        self.voxel = self._decimal(0.2, 10, 2, 0.2, " mm")
        self.depart_ics = QSpinBox()
        self.depart_ics.setRange(1, 150)
        self.depart_ics.setSingleStep(5)
        self.depart_ics.setValue(150)
        self.repetitions = QSpinBox()
        self.repetitions.setRange(1, 10)
        self.repetitions.setValue(1)
        icp_form.addRow("Taille des voxels :", self.voxel)
        icp_form.addRow("Départs ICP :", self.depart_ics)
        icp_form.addRow("Répétitions :", self.repetitions)
        icp_group.setLayout(icp_form)

        self.bouton_simuler = QPushButton("Simuler la caméra et lancer l'ICP")
        self.bouton_simuler.setMinimumHeight(40)
        self.bouton_simuler.setEnabled(False)
        self.bouton_effacer = QPushButton("Effacer le nuage simulé")
        self.bouton_effacer.setProperty("secondaire", True)
        self.bouton_effacer.setEnabled(False)
        self.progression = QProgressBar()
        self.progression.setValue(0)
        self.etat = QLabel("Chargez un modèle 3D pour activer la simulation.")
        self.etat.setWordWrap(True)
        self.resultat = QLabel(
            "Les points simulés seront affichés dans la vue 3D, superposés au modèle."
        )
        self.resultat.setWordWrap(True)

        note = QLabel(
            "Simulation synthétique non calibrée sur une caméra réelle. "
            "Les scores ne constituent pas une validation médicale."
        )
        note.setWordWrap(True)

        layout = QVBoxLayout()
        layout.addWidget(camera_group)
        layout.addWidget(icp_group)
        layout.addWidget(self.bouton_simuler)
        layout.addWidget(self.progression)
        layout.addWidget(self.etat)
        layout.addWidget(self.resultat)
        layout.addWidget(self.bouton_effacer)
        layout.addWidget(note)
        layout.addStretch()
        self.setLayout(layout)

        self.bouton_simuler.clicked.connect(self._demander_simulation)
        self.bouton_effacer.clicked.connect(self.effacer_demande.emit)

    @staticmethod
    def _decimal(minimum, maximum, value, step, suffix):
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(2)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.setSuffix(suffix)
        return spin

    def _demander_simulation(self):
        width, height = self.resolution.currentData()
        config = CameraConfig(
            width=width,
            height=height,
            distance_mm=self.distance.value(),
            noise_mm=self.bruit.value(),
            dropout=self.pixels_manquants.value() / 100,
            voxel_mm=self.voxel.value(),
            multistart_count=self.depart_ics.value(),
            trials=self.repetitions.value(),
        )
        self.progression.setValue(0)
        self.resultat.setText("")
        self.simulation_demandee.emit(config)

    def definir_modele_disponible(self, disponible):
        self._modele_disponible = bool(disponible)
        self._scan_disponible = False
        self._mettre_a_jour_boutons()
        if self._modele_disponible and not self._en_cours:
            self.etat.setText("Modèle prêt. Réglez la caméra puis lancez la simulation.")

    def definir_en_cours(self, en_cours):
        self._en_cours = bool(en_cours)
        for widget in (
            self.resolution,
            self.distance,
            self.bruit,
            self.pixels_manquants,
            self.voxel,
            self.depart_ics,
            self.repetitions,
        ):
            widget.setEnabled(not self._en_cours)
        self._mettre_a_jour_boutons()
        if en_cours:
            self.etat.setText("Simulation caméra et recalage ICP en cours…")
            self.progression.setValue(0)

    def definir_scan_disponible(self, disponible):
        self._scan_disponible = bool(disponible)
        self._mettre_a_jour_boutons()

    def _mettre_a_jour_boutons(self):
        self.bouton_simuler.setEnabled(self._modele_disponible and not self._en_cours)
        self.bouton_effacer.setEnabled(self._scan_disponible and not self._en_cours)

    def definir_progression(self, valeur, message):
        self.progression.setValue(valeur)
        self.etat.setText(message)

    def afficher_resultat(self, result):
        self.progression.setValue(100)
        self.etat.setText("Simulation terminée. Le nuage est superposé au modèle 3D.")
        self.definir_scan_disponible(True)
        self.resultat.setText(
            f"Essais avec erreur de pose < 1 mm : "
            f"{result['successful_trials']}/{result['trials']}\n"
            f"Nuage : {result['n_scan']} points ({result['n_valid']} pixels valides "
            f"sur {result['n_hits']} impacts)\n"
            f"Dernier essai ICP : fitness {result['fitness']:.1%} · "
            f"RMSE {result['rmse_mm']:.2f} mm\n"
            f"Erreur de pose moyenne : {result['mean_pose_error_mm']:.2f} mm · "
            f"rotation : {result['mean_rotation_error_deg']:.2f}°\n"
            f"Surface : {result['surface_match_rate']:.1%} des points à moins de "
            f"1 mm · P95 {result['surface_p95_mm']:.2f} mm\n"
            "Vue 3D : orange = à moins de 1 mm du modèle, rouge = au-delà."
        )

    def definir_echec(self, message):
        self.progression.setValue(0)
        self.etat.setText("La simulation a échoué.")
        self.resultat.setText(message)
