"""Réglages et résultats de la simulation caméra virtuelle / ICP."""

import os

import numpy as np
from PySide6.QtCore import QRectF, Signal, Qt
from PySide6.QtGui import QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.modules.icp import gpu_icp_status
from app.modules.simu_cam import CameraConfig



class DepthRoiPreviewLabel(QLabel):
    """Affiche et sélectionne un rectangle normalisé sur l'aperçu profondeur."""
    roi_changed = Signal(object)

    def __init__(self):
        super().__init__("Profondeur")
        self._roi = None
        self._drag_start = None
        self._drag_end = None
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

    @property
    def roi(self):
        return self._roi

    def effacer_roi(self):
        self._roi = None
        self._drag_start = None
        self._drag_end = None
        self.roi_changed.emit(None)
        self.update()

    def _image_rect(self):
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            return QRectF()
        width, height = pixmap.width(), pixmap.height()
        scale = min(self.width() / width, self.height() / height)
        scaled_width, scaled_height = width * scale, height * scale
        return QRectF(
            (self.width() - scaled_width) / 2,
            (self.height() - scaled_height) / 2,
            scaled_width,
            scaled_height,
        )

    def _normaliser(self, position):
        rect = self._image_rect()
        if not rect.contains(position) or rect.width() <= 0 or rect.height() <= 0:
            return None
        return (
            min(1.0, max(0.0, (position.x() - rect.x()) / rect.width())),
            min(1.0, max(0.0, (position.y() - rect.y()) / rect.height())),
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = self._normaliser(event.position())
            if point is not None:
                self._drag_start = point
                self._drag_end = point
                self._roi = None
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start is not None:
            point = self._normaliser(event.position())
            if point is not None:
                self._drag_end = point
                self.update()
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            point = self._normaliser(event.position())
            if point is not None:
                self._drag_end = point
            x0, x1 = sorted((self._drag_start[0], self._drag_end[0]))
            y0, y1 = sorted((self._drag_start[1], self._drag_end[1]))
            self._roi = (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None
            self._drag_start = None
            self._drag_end = None
            self.roi_changed.emit(self._roi)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        roi = self._roi
        if self._drag_start is not None:
            roi = (
                min(self._drag_start[0], self._drag_end[0]),
                min(self._drag_start[1], self._drag_end[1]),
                max(self._drag_start[0], self._drag_end[0]),
                max(self._drag_start[1], self._drag_end[1]),
            )
        if roi is None:
            return
        image_rect = self._image_rect()
        left, top, right, bottom = roi
        selection = QRectF(
            image_rect.x() + left * image_rect.width(),
            image_rect.y() + top * image_rect.height(),
            (right - left) * image_rect.width(),
            (bottom - top) * image_rect.height(),
        )
        painter = QPainter(self)
        painter.setPen(QPen(Qt.GlobalColor.green, 2))
        painter.drawRect(selection)


class SimulationPanel(QWidget):
    MAX_VUES_L515 = 20

    simulation_demandee = Signal(object, object)
    scan_import_demandee = Signal(object)
    xtion_demarrage_demandee = Signal(str, str)
    xtion_arret_demandee = Signal()
    xtion_capture_demandee = Signal(int, object)
    xtion_conversion_demandee = Signal(object, object, str)
    fusion_l515_demandee = Signal(object, str)
    apercu_l515_demandee = Signal(object)
    selection_cadrage_demandee = Signal(float)
    effacer_cadrage_demande = Signal()
    effacer_demande = Signal()

    def __init__(self):
        super().__init__()
        self._modele_disponible = False
        self._scan_disponible = False
        self._en_cours = False
        self._donnees_roi = None

        source_group = QGroupBox("Source du scan")
        source_form = QFormLayout()
        self.source = QComboBox()
        self.source.addItem("Simulation virtuelle", "simulation")
        self.source.addItem("Intel RealSense L515 en direct", "l515")
        self.source.addItem("Importer un scan caméra (PLY / PCD)", "fichier")
        source_form.addRow("Mode :", self.source)
        source_group.setLayout(source_form)

        self.camera_group = QGroupBox("Caméra virtuelle")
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

        self.zone_group = QGroupBox("Surface à scanner")
        zone_form = QFormLayout()
        self.marge_cadrage = self._decimal(0, 50, 2, 0.5, " mm")
        self.bouton_cadrage = QPushButton("Tracer un rectangle sur le modèle 3D")
        self.bouton_cadrage.setProperty("secondaire", True)
        self.bouton_effacer_cadrage = QPushButton("Effacer le cadrage")
        self.bouton_effacer_cadrage.setProperty("secondaire", True)
        self.bouton_effacer_cadrage.setEnabled(False)
        self.label_roi = QLabel(
            "Orientez la vue vers la face, cliquez sur le bouton, puis faites glisser "
            "un rectangle sur le modèle. La surface sélectionnée sera remplie en vert."
        )
        self.label_roi.setWordWrap(True)
        zone_form.addRow("Marge autour de la surface :", self.marge_cadrage)
        zone_form.addRow(self.bouton_cadrage)
        zone_form.addRow(self.bouton_effacer_cadrage)
        zone_form.addRow(self.label_roi)
        self.zone_group.setLayout(zone_form)
        self.camera_group.setLayout(camera_form)

        self.groupe_fichier = QGroupBox("Fichier du scan caméra")
        fichier_form = QFormLayout()
        chemin_ligne = QWidget()
        chemin_layout = QVBoxLayout(chemin_ligne)
        chemin_layout.setContentsMargins(0, 0, 0, 0)
        self.chemin_scan = QLineEdit()
        self.chemin_scan.setPlaceholderText("Choisissez un nuage de points .ply ou .pcd")
        self.bouton_parcourir = QPushButton("Parcourir…")
        chemin_layout.addWidget(self.chemin_scan)
        chemin_layout.addWidget(self.bouton_parcourir)
        self.unite_scan = QComboBox()
        self.unite_scan.addItem("Choisir l'unité…", None)
        self.unite_scan.addItem("mètres", "m")
        self.unite_scan.addItem("centimètres", "cm")
        self.unite_scan.addItem("millimètres", "mm")
        self.aide_scan = QLabel(
            "Les caméras RGB-D fournissent des images couleur et profondeur, pas un "
            "fichier 3D unique. Importez ici un nuage exporté par un logiciel compatible. "
            "Le PLY/PCD n'indique pas toujours l'unité : vérifiez l'export "
            "(par exemple, 1 m vaut 1 en mètres ou 1000 en millimètres)."
        )
        self.aide_scan.setWordWrap(True)
        fichier_form.addRow("Nuage de points :", chemin_ligne)
        fichier_form.addRow("Unité des coordonnées :", self.unite_scan)
        fichier_form.addRow(self.aide_scan)
        self.groupe_fichier.setLayout(fichier_form)
        self.groupe_fichier.setVisible(False)

        self.groupe_xtion = QGroupBox("Caméra RGB-D en direct")
        xtion_layout = QVBoxLayout()
        self.bouton_connecter = QPushButton("Connecter la Xtion")
        self.bouton_deconnecter = QPushButton("Déconnecter")
        self.bouton_deconnecter.setEnabled(False)
        camera_actions = QHBoxLayout()
        camera_actions.addWidget(self.bouton_connecter)
        camera_actions.addWidget(self.bouton_deconnecter)
        apercus = QHBoxLayout()
        self.apercu_rgb = QLabel("Flux couleur")
        self.apercu_profondeur = DepthRoiPreviewLabel()
        for preview in (self.apercu_rgb, self.apercu_profondeur):
            preview.setMinimumSize(120, 90)
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            preview.setStyleSheet("background: #20252b; color: white;")
            apercus.addWidget(preview, 1)
        self.aide_roi_l515 = QLabel(
            "L515 : faites glisser un rectangle sur la profondeur pour cadrer l'objet."
        )
        self.aide_roi_l515.setWordWrap(True)
        self.bouton_effacer_roi = QPushButton("Effacer la ROI")
        self.bouton_effacer_roi.setProperty("secondaire", True)
        self.aide_vues_l515 = QLabel(
            "Capturez chaque angle à l'arrêt; déplacez ensuite la caméra en gardant "
            "une large zone commune avec la vue précédente. Sous WSL, si librealsense "
            "ne détecte pas la caméra, chargez plutôt les captures Windows (.npz)."
        )
        self.aide_vues_l515.setWordWrap(True)
        self.bouton_effacer_vues = QPushButton("Effacer les vues L515")
        self.bouton_effacer_vues.setProperty("secondaire", True)
        self.bouton_charger_captures = QPushButton(
            "Charger des captures L515 (.npz)…"
        )
        self.bouton_charger_captures.setProperty("secondaire", True)
        self.bouton_apercu_nuage = QPushButton("Aperçu 3D du nuage capturé")
        self.bouton_apercu_nuage.setEnabled(False)
        self.nombre_images = QSpinBox()
        self.nombre_images.setRange(1, 60)
        self.nombre_images.setValue(5)
        self.bouton_capturer = QPushButton("Capturer (médiane de profondeur)")
        self.bouton_capturer.setEnabled(False)
        capture_form = QFormLayout()
        capture_form.addRow("Images à capturer :", self.nombre_images)
        capture_form.addRow(self.bouton_capturer)
        self.bouton_convertir = QPushButton("Convertir la capture en nuage PLY…")
        self.bouton_convertir.setEnabled(False)
        self.etat_xtion = QLabel(
            "La couleur du support importe peu : gardez une surface plane visible "
            "autour de l'objet pour que le fond soit séparé du nuage."
        )
        self.etat_xtion.setWordWrap(True)
        xtion_layout.addLayout(camera_actions)
        xtion_layout.addLayout(apercus)
        xtion_layout.addWidget(self.aide_roi_l515)
        xtion_layout.addWidget(self.bouton_effacer_roi)
        xtion_layout.addWidget(self.aide_vues_l515)
        xtion_layout.addWidget(self.bouton_charger_captures)
        xtion_layout.addWidget(self.bouton_effacer_vues)
        xtion_layout.addLayout(capture_form)
        xtion_layout.addWidget(self.bouton_apercu_nuage)
        xtion_layout.addWidget(self.bouton_convertir)
        xtion_layout.addWidget(self.etat_xtion)
        self.groupe_xtion.setLayout(xtion_layout)
        self.groupe_xtion.setVisible(False)
        self._camera_prete = False
        self._capture_en_cours = False
        self._conversion_en_cours = False
        self._camera_demarrage = False
        self._camera_arret = False
        self._capture_profondeur = None
        self._capture_calibration = None
        self._captures_l515 = []
        self._captures_l515_roi_appliquee = []
        self._roi_capture_en_cours = None
        self._apercu_en_cours = False
        self._source_precedente = "simulation"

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
        self.backend = QComboBox()
        self.backend.addItem("Processeur (CPU)", "cpu")
        self.backend.addItem("Carte graphique (GPU / CUDA)", "gpu")
        gpu_disponible, raison_indisponible = gpu_icp_status()
        gpu_index = self.backend.findData("gpu")
        if not gpu_disponible:
            self.backend.model().item(gpu_index).setEnabled(False)
            self.backend.setItemData(
                gpu_index,
                raison_indisponible,
                Qt.ItemDataRole.ToolTipRole,
            )
        icp_form.addRow("Taille des voxels :", self.voxel)
        icp_form.addRow("Départs ICP :", self.depart_ics)
        icp_form.addRow("Répétitions :", self.repetitions)
        icp_form.addRow("Calcul du recalage :", self.backend)
        icp_group.setLayout(icp_form)

        self.bouton_simuler = QPushButton("Simuler la caméra et lancer l'ICP")
        self.bouton_simuler.setMinimumHeight(40)
        self.bouton_simuler.setEnabled(False)
        self.bouton_effacer = QPushButton("Effacer le scan / résultat ICP")
        self.bouton_effacer.setProperty("secondaire", True)
        self.bouton_effacer.setEnabled(False)
        self.progression = QProgressBar()
        self.progression.setValue(0)
        self.etat = QLabel("Chargez un modèle 3D pour activer la caméra + ICP.")
        self.etat.setWordWrap(True)
        self.resultat = QLabel(
            "Après le calcul, le scan et sa superposition au modèle seront affichés côte à côte."
        )
        self.resultat.setWordWrap(True)

        note = QLabel(
            "La simulation virtuelle n'est pas calibrée sur une caméra réelle. "
            "L'import PLY/PCD sert aux scans exportés; les scores ICP ne constituent "
            "pas une validation médicale. "
            "Le lancer de rayons caméra reste sur CPU; le recalage ICP utilise "
            "le processeur ou le GPU selon le choix ci-dessus. La génération "
            "DICOM et maillage reste sur CPU."
        )
        note.setWordWrap(True)

        layout = QVBoxLayout()
        layout.addWidget(source_group)
        layout.addWidget(self.camera_group)
        layout.addWidget(self.zone_group)
        layout.addWidget(self.groupe_xtion)
        layout.addWidget(self.groupe_fichier)
        layout.addWidget(icp_group)
        layout.addWidget(self.bouton_simuler)
        layout.addWidget(self.progression)
        layout.addWidget(self.etat)
        layout.addWidget(self.resultat)
        layout.addWidget(self.bouton_effacer)
        layout.addWidget(note)
        layout.addStretch()
        self.setLayout(layout)

        self.source.currentIndexChanged.connect(self._changer_source)
        self.bouton_parcourir.clicked.connect(self._choisir_scan)
        self.bouton_connecter.clicked.connect(self._demarrer_xtion)
        self.bouton_deconnecter.clicked.connect(
            lambda: self.xtion_arret_demandee.emit()
        )
        self.bouton_capturer.clicked.connect(self._demander_capture_camera)
        self.bouton_effacer_roi.clicked.connect(self.apercu_profondeur.effacer_roi)
        self.bouton_effacer_vues.clicked.connect(self.effacer_vues_l515)
        self.bouton_charger_captures.clicked.connect(
            self.charger_captures_l515_depuis_fichiers
        )
        self.bouton_apercu_nuage.clicked.connect(self._demander_apercu_l515)
        self.apercu_profondeur.roi_changed.connect(self._selection_roi_modifiee)
        self.bouton_convertir.clicked.connect(self._convertir_capture)
        self.chemin_scan.textChanged.connect(self._mettre_a_jour_boutons)
        self.unite_scan.currentIndexChanged.connect(self._mettre_a_jour_boutons)
        self.bouton_simuler.clicked.connect(self._demander_action)
        self.bouton_cadrage.clicked.connect(
            lambda: self.selection_cadrage_demandee.emit(self.marge_cadrage.value())
        )
        self.bouton_effacer_cadrage.clicked.connect(
            self.effacer_cadrage_demande.emit
        )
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
            compute_backend=self.backend.currentData(),
        )
        self.progression.setValue(0)
        self.resultat.setText("")
        self.simulation_demandee.emit(config, self._donnees_roi)

    def _demander_action(self):
        if self.source.currentData() == "simulation":
            self._demander_simulation()
            return
        if self.source.currentData() in {"xtion", "l515"}:
            return
        self.resultat.setText("")
        self.progression.setValue(0)
        self.scan_import_demandee.emit({
            "path": self.chemin_scan.text().strip(),
            "unit": self.unite_scan.currentData(),
            "voxel_mm": self.voxel.value(),
            "n_starts": self.depart_ics.value(),
            "compute_backend": self.backend.currentData(),
        })

    def _choisir_scan(self):
        chemin, _ = QFileDialog.getOpenFileName(
            self,
            "Choisir un scan caméra",
            self.chemin_scan.text(),
            "Nuages de points (*.ply *.pcd);;Tous les fichiers (*.*)",
        )
        if chemin:
            self.chemin_scan.setText(chemin)

    def _convertir_capture(self):
        l515 = self.source.currentData() == "l515"
        if l515:
            if not self._captures_l515:
                return
        elif self._capture_profondeur is None or self._capture_calibration is None:
            return
        chemin, _ = QFileDialog.getSaveFileName(
            self,
            (
                "Enregistrer le nuage multi-vue L515"
                if l515 else "Enregistrer le nuage de points Xtion"
            ),
            "scan_l515.ply" if l515 else "scan_xtion.ply",
            "Nuage de points PLY (*.ply)",
        )
        if not chemin:
            return
        if not os.path.splitext(chemin)[1]:
            chemin += ".ply"
        if os.path.splitext(chemin)[1].lower() != ".ply":
            self.etat_xtion.setText("Choisissez une destination avec l'extension .ply.")
            return
        self._conversion_en_cours = True
        self._mettre_a_jour_boutons()
        if l515:
            self.etat_xtion.setText(
                f"Fusion de {len(self._captures_l515)} vues L515…"
            )
            try:
                captures = self._captures_l515_pour_traitement()
            except ValueError as error:
                self._conversion_en_cours = False
                self.etat_xtion.setText(str(error))
                self._mettre_a_jour_boutons()
                return
            self.fusion_l515_demandee.emit(captures, chemin)
        else:
            self.etat_xtion.setText("Extraction de l'objet et création du nuage PLY…")
            self.xtion_conversion_demandee.emit(
                self._capture_profondeur.copy(),
                self._capture_calibration.copy(),
                chemin,
            )

    def _demander_apercu_l515(self):
        if not self._captures_l515 or self._apercu_en_cours:
            return
        try:
            captures = self._captures_l515_pour_traitement()
        except ValueError as error:
            self.etat_xtion.setText(str(error))
            return
        self.definir_apercu_en_cours(
            True, "Préparation de l'aperçu 3D du nuage capturé…"
        )
        self.apercu_l515_demandee.emit(captures)

    def _changer_source(self):
        mode = self.source.currentData()
        camera_live = mode in {"xtion", "l515"}
        if self._source_precedente in {"xtion", "l515"} and mode != self._source_precedente:
            if self._camera_prete or self._camera_demarrage:
                self.xtion_arret_demandee.emit()
        self._source_precedente = mode
        simulation = mode == "simulation"
        xtion = mode == "xtion"
        self.groupe_fichier.setVisible(mode == "fichier")
        self.groupe_xtion.setVisible(camera_live)
        self.groupe_xtion.setTitle(
            "Caméra Xtion — OpenNI2"
            if xtion else "Intel RealSense L515 — librealsense"
        )
        self.aide_roi_l515.setVisible(mode == "l515")
        self.bouton_effacer_roi.setVisible(mode == "l515")
        self.aide_vues_l515.setVisible(mode == "l515")
        self.bouton_effacer_vues.setVisible(mode == "l515")
        self.bouton_charger_captures.setVisible(mode == "l515")
        self.bouton_connecter.setText(
            "Connecter la Xtion" if xtion else "Connecter la L515"
        )
        self.bouton_simuler.setText(
            "Simuler la caméra et lancer l'ICP"
            if simulation else "Importer le scan et lancer l'ICP"
        )
        self._mettre_a_jour_boutons()

    def _demander_capture_camera(self):
        roi = (
            self.apercu_profondeur.roi
            if self.source.currentData() == "l515" else None
        )
        self._roi_capture_en_cours = roi
        self.xtion_capture_demandee.emit(self.nombre_images.value(), roi)

    def _selection_roi_modifiee(self, roi):
        if self.source.currentData() != "l515":
            return
        if roi is None:
            self.aide_roi_l515.setText(
                "Faites glisser un rectangle sur la profondeur pour cadrer l'objet."
            )
        else:
            x0, y0, x1, y1 = roi
            self.aide_roi_l515.setText(
                f"ROI sélectionnée : {x1 - x0:.0%} × {y1 - y0:.0%} de l'image. "
                "Chaque vue utilisera ce cadrage."
            )

    def effacer_vues_l515(self):
        self._captures_l515.clear()
        self._captures_l515_roi_appliquee.clear()
        self._mettre_a_jour_boutons()
        if self.source.currentData() == "l515":
            self.etat_xtion.setText(
                "Vues effacées. Sélectionnez une ROI puis capturez le premier angle."
            )

    def charger_captures_l515_depuis_fichiers(self):
        chemins, _ = QFileDialog.getOpenFileNames(
            self,
            "Charger des captures de profondeur L515",
            "",
            "Captures L515 (*.npz)",
        )
        if not chemins:
            return
        if len(chemins) > self.MAX_VUES_L515:
            QMessageBox.warning(
                self,
                "Trop de captures",
                f"Sélectionnez au maximum {self.MAX_VUES_L515} fichiers NPZ.",
            )
            return
        try:
            captures = [lire_capture_l515(chemin) for chemin in chemins]
        except (OSError, ValueError) as error:
            QMessageBox.critical(self, "Capture L515 invalide", str(error))
            return

        self._captures_l515 = captures
        self._captures_l515_roi_appliquee = [False] * len(captures)
        self.apercu_profondeur.effacer_roi()
        self.afficher_apercu_xtion(None, captures[0][0])
        self.etat_xtion.setText(
            f"{len(captures)} capture(s) L515 chargée(s). "
            "Sélectionnez éventuellement la ROI sur l'aperçu profondeur, "
            "puis affichez le nuage 3D ou enregistrez le PLY."
        )
        self._mettre_a_jour_boutons()

    def _captures_l515_pour_traitement(self):
        roi = self.apercu_profondeur.roi
        captures = []
        for index, (depth, calibration) in enumerate(self._captures_l515):
            deja_decoupee = (
                index < len(self._captures_l515_roi_appliquee)
                and self._captures_l515_roi_appliquee[index]
            )
            if roi is not None and not deja_decoupee:
                depth, calibration = decouper_roi_profondeur(
                    depth, calibration, roi
                )
            captures.append((depth.copy(), calibration.copy()))
        return captures

    def _demarrer_xtion(self):
        self._camera_demarrage = True
        mode = self.source.currentData()
        self.etat_xtion.setText(
            "Connexion à la caméra OpenNI…"
            if mode == "xtion" else "Connexion à la RealSense L515…"
        )
        self._mettre_a_jour_boutons()
        self.xtion_demarrage_demandee.emit(
            mode,
            "",
        )

    def definir_cadrage(self, roi, message):
        self._donnees_roi = roi
        self.label_roi.setText(message)
        self.bouton_effacer_cadrage.setEnabled(roi is not None and not self._en_cours)

    def definir_message_cadrage(self, message):
        self.label_roi.setText(message)

    def definir_modele_charge(self, disponible):
        self._modele_disponible = bool(disponible)
        self._scan_disponible = False
        self._donnees_roi = None
        self.label_roi.setText(
            "Orientez la vue vers la face, cliquez sur « Tracer un rectangle », puis "
            "faites glisser sur le modèle. La surface sélectionnée sera remplie en vert."
            if disponible else "Chargez un modèle 3D pour définir un cadrage."
        )
        self._mettre_a_jour_boutons()

    def definir_modele_disponible(self, disponible):
        self._modele_disponible = bool(disponible)
        self._scan_disponible = False
        self._mettre_a_jour_boutons()

    def definir_en_cours(self, en_cours):
        self._en_cours = bool(en_cours)
        self.source.setEnabled(not self._en_cours)
        self.resolution.setEnabled(not self._en_cours)
        self.distance.setEnabled(not self._en_cours)
        self.bruit.setEnabled(not self._en_cours)
        self.pixels_manquants.setEnabled(not self._en_cours)
        self.marge_cadrage.setEnabled(not self._en_cours)
        self.bouton_cadrage.setEnabled(not self._en_cours)
        self.bouton_effacer_cadrage.setEnabled(not self._en_cours)
        self.chemin_scan.setEnabled(not self._en_cours)
        self.bouton_parcourir.setEnabled(not self._en_cours)
        self.unite_scan.setEnabled(not self._en_cours)
        self.voxel.setEnabled(not self._en_cours)
        self.depart_ics.setEnabled(not self._en_cours)
        self.repetitions.setEnabled(not self._en_cours)
        self.backend.setEnabled(not self._en_cours)
        self._mettre_a_jour_boutons()
        if en_cours:
            backend = "GPU CUDA" if self.backend.currentData() == "gpu" else "CPU"
            source = (
                "Simulation caméra"
                if self.source.currentData() == "simulation"
                else "Import et recalage du scan"
            )
            self.etat.setText(f"{source} en cours (ICP sur {backend})…")
            self.progression.setValue(0)

    def definir_scan_disponible(self, disponible):
        self._scan_disponible = bool(disponible)
        self._mettre_a_jour_boutons()

    def _mettre_a_jour_boutons(self):
        mode = self.source.currentData()
        self.source.setEnabled(
            not self._en_cours
            and not self._capture_en_cours
            and not self._conversion_en_cours
            and not self._apercu_en_cours
        )
        l515 = mode == "l515"
        self.bouton_capturer.setText(
            "Capturer cette vue" if l515 else "Capturer (médiane de profondeur)"
        )
        self.bouton_convertir.setText(
            f"Fusionner {len(self._captures_l515)} vues et enregistrer le PLY…"
            if l515 else "Convertir la capture en nuage PLY…"
        )
        fichier_pret = (
            mode == "fichier"
            and bool(self.chemin_scan.text().strip())
            and self.unite_scan.currentData() is not None
        )
        source_prete = mode == "simulation" or fichier_pret
        self.bouton_simuler.setEnabled(
            self._modele_disponible and source_prete and not self._en_cours
        )
        self.bouton_simuler.setVisible(mode not in {"xtion", "l515"})
        self.bouton_effacer.setEnabled(self._scan_disponible and not self._en_cours)
        simulation_active = mode == "simulation"
        self.camera_group.setVisible(simulation_active)
        self.zone_group.setVisible(simulation_active)
        self.camera_group.setEnabled(simulation_active and not self._en_cours)
        self.zone_group.setEnabled(simulation_active and not self._en_cours)
        self.groupe_fichier.setEnabled(mode == "fichier" and not self._en_cours)
        camera_live = mode in {"xtion", "l515"}
        self.groupe_xtion.setEnabled(
            camera_live and not self._en_cours and not self._apercu_en_cours
        )
        self.bouton_effacer_cadrage.setEnabled(
            simulation_active and self._donnees_roi is not None and not self._en_cours
        )
        self.bouton_cadrage.setEnabled(
            simulation_active and self._modele_disponible and not self._en_cours
        )
        self.bouton_connecter.setEnabled(
            camera_live and not self._camera_prete
            and not self._camera_demarrage and not self._camera_arret
            and not self._en_cours
        )
        self.bouton_deconnecter.setEnabled(
            camera_live and (self._camera_prete or self._camera_demarrage)
            and not self._camera_arret and not self._en_cours
        )
        self.bouton_capturer.setEnabled(
            camera_live and self._camera_prete
            and not self._capture_en_cours and not self._conversion_en_cours
            and not self._apercu_en_cours
            and (not l515 or len(self._captures_l515) < self.MAX_VUES_L515)
        )
        self.bouton_convertir.setEnabled(
            camera_live and (
                bool(self._captures_l515) if l515
                else self._capture_profondeur is not None
            )
            and not self._conversion_en_cours and not self._en_cours
            and not self._apercu_en_cours
        )
        self.bouton_apercu_nuage.setVisible(l515)
        self.bouton_apercu_nuage.setEnabled(
            l515 and bool(self._captures_l515)
            and not self._capture_en_cours and not self._conversion_en_cours
            and not self._apercu_en_cours and not self._en_cours
        )
        self.apercu_profondeur.setEnabled(
            l515 and (self._camera_prete or bool(self._captures_l515))
            and not self._capture_en_cours and not self._conversion_en_cours
            and not self._apercu_en_cours
        )
        self.bouton_charger_captures.setEnabled(
            l515 and not self._capture_en_cours
            and not self._conversion_en_cours and not self._apercu_en_cours
            and not self._en_cours
        )
        self.bouton_effacer_roi.setEnabled(
            l515 and not self._capture_en_cours and not self._conversion_en_cours
            and not self._apercu_en_cours
        )
        self.bouton_effacer_vues.setEnabled(
            l515 and bool(self._captures_l515) and not self._conversion_en_cours
            and not self._apercu_en_cours
        )
        self.nombre_images.setEnabled(
            camera_live and self._camera_prete
            and not self._capture_en_cours and not self._conversion_en_cours
            and not self._apercu_en_cours
        )

    def definir_apercu_en_cours(self, en_cours, message=None):
        self._apercu_en_cours = bool(en_cours)
        if message:
            self.etat_xtion.setText(message)
        self._mettre_a_jour_boutons()

    def terminer_apercu_l515(self):
        self.definir_apercu_en_cours(False)

    def definir_camera_prete(self, disponible):
        self._camera_prete = bool(disponible)
        self._camera_demarrage = False
        self._camera_arret = False
        if not disponible:
            self._capture_en_cours = False
        self._mettre_a_jour_boutons()

    def definir_camera_arret(self):
        self._camera_arret = True
        self.etat_xtion.setText("Déconnexion de la caméra…")
        self._mettre_a_jour_boutons()

    def definir_camera_echec(self, message):
        self._camera_prete = False
        self._camera_demarrage = False
        self._camera_arret = False
        self._capture_en_cours = False
        self.etat_xtion.setText(message)
        self._mettre_a_jour_boutons()

    def definir_capture_en_cours(self, en_cours):
        self._capture_en_cours = bool(en_cours)
        if en_cours:
            self.etat_xtion.setText(
                f"Capture de la vue : médiane de {self.nombre_images.value()} images…"
            )
        self._mettre_a_jour_boutons()

    def afficher_apercu_xtion(self, rgb, depth_mm):
        if rgb is None:
            self.apercu_rgb.setText("Flux couleur indisponible")
        else:
            image = np.ascontiguousarray(rgb)
            height, width, _ = image.shape
            qimage = QImage(
                image.data, width, height, 3 * width,
                QImage.Format.Format_RGB888,
            ).copy()
            self.apercu_rgb.setPixmap(QPixmap.fromImage(qimage).scaled(
                self.apercu_rgb.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

        depth = np.asarray(depth_mm, dtype=np.float32)
        valid = np.isfinite(depth) & (depth > 0)
        gray = np.zeros(depth.shape, dtype=np.uint8)
        if np.any(valid):
            low, high = np.percentile(depth[valid], (5, 95))
            if high <= low:
                high = low + 1
            gray[valid] = np.clip(
                (depth[valid] - low) * (255 / (high - low)), 0, 255
            ).astype(np.uint8)
        gray = np.ascontiguousarray(gray)
        height, width = gray.shape
        qimage = QImage(
            gray.data, width, height, width, QImage.Format.Format_Grayscale8
        ).copy()
        self.apercu_profondeur.setPixmap(QPixmap.fromImage(qimage).scaled(
            self.apercu_profondeur.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))

    def definir_capture_xtion(self, depth_mm, calibration):
        self._capture_profondeur = np.asarray(depth_mm, dtype=np.float32).copy()
        self._capture_calibration = dict(calibration)
        self._capture_en_cours = False
        if self.source.currentData() == "l515":
            self._captures_l515.append((
                self._capture_profondeur.copy(),
                self._capture_calibration.copy(),
            ))
            self._captures_l515_roi_appliquee.append(
                self._roi_capture_en_cours is not None
            )
            self._roi_capture_en_cours = None
            self.etat_xtion.setText(
                f"Vue {len(self._captures_l515)}/{self.MAX_VUES_L515} capturée. "
                "Déplacez la caméra vers un angle proche avec une zone commune, "
                "puis capturez la vue suivante."
            )
        else:
            self.etat_xtion.setText(
                "Capture stabilisée par médiane. Vérifiez la profondeur puis extrayez l'objet en PLY."
            )
        self._mettre_a_jour_boutons()

    def definir_conversion_xtion(self, en_cours, message=None):
        self._conversion_en_cours = bool(en_cours)
        if message:
            self.etat_xtion.setText(message)
        self._mettre_a_jour_boutons()

    def charger_scan_xtion(self, chemin):
        self._conversion_en_cours = False
        self.chemin_scan.setText(chemin)
        self.unite_scan.setCurrentIndex(self.unite_scan.findData("m"))
        self.source.setCurrentIndex(self.source.findData("fichier"))
        self.etat.setText(
            "Nuage caméra créé et chargé. Cliquez sur « Importer le scan et lancer l'ICP »."
        )
        self.resultat.setText(
            f"Nuage créé : {chemin}\nUnité du fichier : mètres. Lancez l'ICP pour le recaler."
        )
        self._mettre_a_jour_boutons()

    def definir_progression(self, valeur, message):
        self.progression.setValue(valeur)
        self.etat.setText(message)

    def afficher_resultat(self, result):
        self.progression.setValue(100)
        is_file = result.get("source") == "fichier"
        self.etat.setText(
            "Recalage du fichier terminé."
            if is_file else "Simulation terminée. Le scan et l'ICP sont affichés côte à côte."
        )
        self.definir_scan_disponible(True)
        if is_file:
            self.resultat.setText(
                f"Fichier : {result['file_name']}\n"
                f"Calcul ICP : {'GPU CUDA' if result['compute_backend'] == 'gpu' else 'CPU'}\n"
                f"Nuage : {result['n_scan']} points\n"
                f"Correspondances ICP : {result['fitness']:.1%} · "
                f"RMSE {result['rmse_mm']:.2f} mm · P95 {result['p95_mm']:.2f} mm\n"
                f"Points à moins de {result['match_threshold_mm']:.2f} mm de la surface : "
                f"{result['surface_match_rate']:.1%} · "
                f"P95 surface {result['surface_p95_mm']:.2f} mm\n"
                f"Durée : {result['elapsed_seconds']:.1f} s\n"
                "La pose ICP est une estimation géométrique, pas une validation médicale."
            )
            return
        self.resultat.setText(
            f"Calcul ICP : {'GPU CUDA' if result['compute_backend'] == 'gpu' else 'CPU'}\n"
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
        self.etat.setText("L'opération caméra / ICP a échoué.")
        self.resultat.setText(message)
