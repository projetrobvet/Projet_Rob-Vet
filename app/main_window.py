import os

import numpy as np
from PySide6.QtWidgets import (
    QMainWindow, QLabel, QDockWidget, QFileDialog, QWidget, QVBoxLayout,
    QMessageBox, QToolBar, QTabWidget,
)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QAction, QActionGroup
from app.icones import icone
from app.panels.import_panel import ImportPanel
from app.viewer3d import Viewer3D
from app.panels.view_panel import ViewPanel
from app.modules.dicom_loader import decrire_series
from app.workers import (
    GenerationThread,
    L515FusionThread,
    PointCloudConversionThread,
    RegistrationThread,
    SimulationThread,
    RealSenseL515CameraThread,
    XtionCameraThread,
)
from app.panels.marking_panel import MarkingPanel
from app.panels.simulation_panel import SimulationPanel
from app.panels.simulation_comparison import SimulationComparison
from app.panels.point_cloud_preview import PointCloudPreviewDialog
from app.modules.simu_cam import CameraROI
from app.preferences import render_backend, set_render_backend


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Assistant chirurgical")
        self.resize(1400, 850)
        self.dossier_dicom = None
        self.thread_generation = None
        self.thread_simulation = None
        self.thread_recalage = None
        self.thread_xtion = None
        self.thread_conversion_xtion = None
        self.thread_fusion_l515 = None
        self._apercu_l515_dialog = None
        self._revision_simulation = None
        self._revision_recalage = None
        self._erreur_xtion = None
        self._fermeture_apres_xtion = False
        self._fermeture_apres_fusion = False
        self._creer_menu()
        self._creer_zone_centrale()
        self._creer_barre_outils()
        self._creer_docks()
        self._creer_barre_etat()


    def _creer_menu(self):
        """Crée la barre de menu de l'application avec les
        menus "Fichier", "Affichage", "Paramètres" et "Aide".
        """
        menu_bar = self.menuBar()
        fichier = menu_bar.addMenu("&Fichier")
        self.menu_affichage = menu_bar.addMenu("&Affichage")
        parametres = menu_bar.addMenu("&Paramètres")
        aide = menu_bar.addMenu("&Aide")
        self.action_importer = fichier.addAction("Importer un dossier DICOM")
        self.action_ouvrir_stl = fichier.addAction("Ouvrir un modèle 3D")
        self.action_ouvrir_stl.triggered.connect(self._ouvrir_stl)
        quitter = fichier.addAction("Quitter")
        quitter.triggered.connect(self.close)

        menu_rendu = parametres.addMenu("Rendu 3D")
        groupe_rendu = QActionGroup(self)
        groupe_rendu.setExclusive(True)
        self.action_rendu_gpu = QAction("GPU (OpenGL)", self)
        self.action_rendu_cpu = QAction("CPU (rendu logiciel)", self)
        for action in (self.action_rendu_gpu, self.action_rendu_cpu):
            action.setCheckable(True)
            groupe_rendu.addAction(action)
            menu_rendu.addAction(action)
        mode = render_backend()
        self.action_rendu_gpu.setChecked(mode == "gpu")
        self.action_rendu_cpu.setChecked(mode == "cpu")
        self.action_rendu_gpu.triggered.connect(
            lambda: self._choisir_mode_rendu("gpu")
        )
        self.action_rendu_cpu.triggered.connect(
            lambda: self._choisir_mode_rendu("cpu")
        )
        menu_rendu.addSeparator()
        info_calcul = menu_rendu.addAction("Répartition CPU/GPU")
        info_calcul.triggered.connect(self._afficher_repartition_calculs)

    def _choisir_mode_rendu(self, mode):
        if render_backend() == mode:
            return
        set_render_backend(mode)
        QMessageBox.information(
            self,
            "Redémarrage nécessaire",
            "Le mode de rendu a été enregistré. Fermez puis relancez "
            "l’application pour l’appliquer. Le mode GPU utilise le pilote "
            "OpenGL choisi par le système; il ne sélectionne pas directement "
            "une carte précise. Sous Windows, pour privilégier la RTX, "
            "choisissez l’exécutable Python de l’application dans "
            "Paramètres > Système > Affichage > Graphiques > Hautes performances.",
        )

    def _afficher_repartition_calculs(self):
        QMessageBox.information(
            self,
            "Répartition CPU/GPU",
            "Affichage 3D : OpenGL matériel par défaut (ou rendu logiciel CPU "
            "si ce mode est choisi).\n\n"
            "Lecture DICOM, segmentation, maillage et lancer de rayons caméra : "
            "CPU. Le recalage ICP utilise le CPU par défaut, ou le GPU CUDA si "
            "les dépendances GPU sont installées et le mode GPU sélectionné.",
        )
        

    def _ouvrir_stl(self):
        """Ouvre une boîte de dialogue pour 
        sélectionner un fichier STL et
        charge le modèle dans le Viewer3D."""
        chemin, _ = QFileDialog.getOpenFileName(self, "Ouvrir un modèle 3D", "", "Modèles 3D (*.stl *.vtp)")
        if chemin:
            self.vue3d.charger_stl(chemin)

    def _creer_zone_centrale(self):
        """Crée les onglets du modèle et de comparaison des résultats caméra/ICP."""
        self.vue3d = Viewer3D()
        self.panneau_comparaison = SimulationComparison()
        self.onglets_principaux = QTabWidget()
        self.onglets_principaux.addTab(self.vue3d, "Modèle + cadrage")
        self.onglets_principaux.addTab(self.panneau_comparaison, "Scan / superposition ICP")
        self.setCentralWidget(self.onglets_principaux)

    def _creer_docks(self):
        """Crée les docks : outils, marquage, sécurité, journal."""
        # ----- Dock Outils : import + vues -----
        self.docks_outils = QDockWidget("Outils", self)

        self.panneau_import = ImportPanel()
        self.panneau_simulation = SimulationPanel()
        self.panneau_vues = ViewPanel()

        self.onglets_outils = QTabWidget()
        self.onglets_outils.addTab(self.panneau_import, "DICOM")
        self.onglets_outils.addTab(self.panneau_simulation, "Caméra + ICP")
        conteneur = QWidget()
        layout = QVBoxLayout()
        layout.addWidget(self.onglets_outils)
        layout.addWidget(self.panneau_vues)
        conteneur.setLayout(layout)
        self.docks_outils.setWidget(conteneur)

        self.action_importer.triggered.connect(self.panneau_import._choisir_dossier)
        self.panneau_import.dossier_choisi.connect(self._dossier_choisi)
        self.panneau_import.generation_demandee.connect(self._lancer_generation)
        self.panneau_simulation.simulation_demandee.connect(self._lancer_simulation)
        self.panneau_simulation.scan_import_demandee.connect(
            self._lancer_recalage_fichier
        )
        self.panneau_simulation.xtion_demarrage_demandee.connect(self._demarrer_xtion)
        self.panneau_simulation.xtion_arret_demandee.connect(
            self._arreter_xtion
        )
        self.panneau_simulation.xtion_capture_demandee.connect(
            self._capturer_xtion
        )
        self.panneau_simulation.xtion_conversion_demandee.connect(
            self._convertir_capture_xtion
        )
        self.panneau_simulation.fusion_l515_demandee.connect(
            self._fusionner_vues_l515
        )
        self.panneau_simulation.apercu_l515_demandee.connect(
            self._apercu_vues_l515
        )
        self.panneau_simulation.selection_cadrage_demandee.connect(
            self._demarrer_cadrage
        )
        self.panneau_simulation.effacer_cadrage_demande.connect(
            self._effacer_cadrage
        )
        self.vue3d.cadrage_termine.connect(self._cadrage_termine)
        self.vue3d.modele_charge.connect(self._modele_charge_simulation)
        self.panneau_simulation.effacer_demande.connect(self._effacer_scan_simule)

        self.panneau_vues.dessus_demande.connect(self.vue3d.dessus)
        self.panneau_vues.face_demandee.connect(self.vue3d.face)
        self.panneau_vues.cote_demande.connect(self.vue3d.cote)
        self.panneau_vues.recentrer_demande.connect(self.vue3d.recentrer)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.docks_outils)

        # ----- Dock Marquage -----
        self.docks_marquage = QDockWidget("Marquage", self)
        self.panneau_marquage = MarkingPanel()
        self.docks_marquage.setWidget(self.panneau_marquage)
        self.docks_marquage.setMinimumWidth(240)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.docks_marquage)

        pm = self.panneau_marquage
        pm.rayon_change.connect(self.vue3d.definir_rayon)
        pm.reinitialiser_demande.connect(self.vue3d.reinitialiser_zone)
        pm.enregistrer_demande.connect(self._enregistrer_zone)
        pm.charger_demande.connect(self._charger_zone)
        self.vue3d.zone_modifiee.connect(pm.afficher_aire)
        self.vue3d.modele_charge.connect(pm.preparer)

        # ----- Dock Sécurité (provisoire) -----
        self.docks_securite = QDockWidget("Sécurité", self)
        self.docks_securite.setWidget(QLabel("Contenu temporaire"))
        self.docks_securite.setMinimumWidth(240)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.docks_securite)

        # ----- Dock Journal (provisoire) -----
        self.docks_journal = QDockWidget("Journal", self)
        self.docks_journal.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.docks_journal)

        # ----- Menu Affichage -----
        self.menu_affichage.addAction(self.docks_outils.toggleViewAction())
        self.menu_affichage.addAction(self.docks_marquage.toggleViewAction())
        self.menu_affichage.addAction(self.docks_securite.toggleViewAction())
        self.menu_affichage.addAction(self.docks_journal.toggleViewAction())

        

        

    def _creer_barre_etat(self):
        """Crée la barre d'état de l'application."""
        self.statusBar().showMessage("Prêt")



    def _dossier_choisi(self, dossier):
        """Analyse le dossier DICOM et règle les bornes des coupes."""
        try:
            series = decrire_series(dossier)
        except ValueError as e:
            series = []
            self.statusBar().showMessage(str(e))

        if not series:
            self.panneau_import.afficher_series([])
            self.panneau_import.bouton_generer.setEnabled(False)
            self.statusBar().showMessage("Aucun fichier DICOM dans ce dossier")
            return

        self.dossier_dicom = dossier
        self.panneau_import.afficher_series(
            [f"{serie_id} ({nb} coupes)" for serie_id, nb in series]
        )
        nb_principale = max(series, key=lambda s: s[1])[1]
        self.panneau_import.definir_nombre_coupes(nb_principale)
        self.statusBar().showMessage(f"Dossier : {dossier} ({nb_principale} coupes)")

    def _lancer_generation(self):
        """Lance la génération du modèle dans un thread."""
        p = self.panneau_import.parametres()
        if p["z_debut"] >= p["z_fin"]:
            self.statusBar().showMessage("La première coupe doit précéder la dernière")
            return
        if p["seuil_bas"] >= p["seuil_haut"]:
            self.statusBar().showMessage("Le seuil bas doit être inférieur au seuil haut")
            return

        nom = f"modele_{p['z_debut']}_{p['z_fin']}.vtp"
        chemin = os.path.abspath(os.path.join("data", "sorties", nom))

        self.panneau_import.definir_en_cours(True)
        self.thread_generation = GenerationThread(
            dossier=self.dossier_dicom, chemin_sortie=chemin, **p
        )
        self.thread_generation.progression.connect(self.panneau_import.definir_progression)
        self.thread_generation.termine.connect(self._generation_terminee)
        self.thread_generation.erreur.connect(self._generation_echouee)
        self.thread_generation.start()

    def _generation_terminee(self, chemin):
        """Affiche le modèle généré dans la vue 3D."""
        self.panneau_import.definir_en_cours(False)
        self.vue3d.charger_stl(chemin)   # pv.read lit aussi le .vtp
        self.statusBar().showMessage(f"Modèle enregistré : {chemin}")

    def _generation_echouee(self, message):
        """Affiche l'erreur de génération."""
        self.panneau_import.definir_en_cours(False)
        self.panneau_import.definir_progression(0, "Échec")
        self.statusBar().showMessage("Échec de la génération")
        QMessageBox.critical(self, "Génération impossible", message)

    def _modele_charge_simulation(self):
        self.panneau_simulation.definir_modele_charge(True)
        self.panneau_comparaison.effacer()
        self.onglets_principaux.setCurrentWidget(self.vue3d)

    def _demarrer_cadrage(self, marge_mm):
        try:
            self.vue3d.demarrer_selection_cadrage(marge_mm)
        except ValueError as error:
            self.panneau_simulation.definir_message_cadrage(str(error))

    def _cadrage_termine(self, donnees, message):
        if donnees is None:
            self.panneau_simulation.definir_message_cadrage(message)
            self.statusBar().showMessage(message)
            return
        roi = CameraROI(
            origin=np.asarray(donnees["origin"]) * 1e-3,
            basis=np.asarray(donnees["basis"]),
            minimum=np.asarray(donnees["minimum"]) * 1e-3,
            maximum=np.asarray(donnees["maximum"]) * 1e-3,
            camera_position=np.asarray(donnees["camera_position"]) * 1e-3,
            camera_up=np.asarray(donnees["camera_up"]),
            selected_triangles=np.asarray(
                donnees["selected_triangles"], dtype=np.int64
            ),
        )
        self.panneau_simulation.definir_cadrage(roi, message)
        self.statusBar().showMessage(message)

    def _effacer_cadrage(self):
        self.vue3d.effacer_zone_camera()
        self.panneau_simulation.definir_cadrage(
            None,
            "Cadrage effacé. La caméra simule maintenant le modèle entier.",
        )

    def _lancer_simulation(self, config, donnees_roi):
        """Lance la simulation caméra et l'ICP hors du thread de l'interface."""
        try:
            points, triangles = self.vue3d.donnees_maillage_simulation()
        except ValueError as error:
            QMessageBox.warning(self, "Modèle indisponible", str(error))
            return

        self._revision_simulation = self.vue3d.revision_modele
        roi = donnees_roi
        self.panneau_simulation.definir_en_cours(True)
        self.thread_simulation = SimulationThread(points, triangles, config, roi)
        self.thread_simulation.progression.connect(
            self.panneau_simulation.definir_progression
        )
        self.thread_simulation.termine.connect(self._simulation_terminee)
        self.thread_simulation.erreur.connect(self._simulation_echouee)
        self.thread_simulation.start()
        self.statusBar().showMessage("Simulation caméra et recalage ICP en cours…")

    def _lancer_recalage_fichier(self, parametres):
        """Lance l'import et le recalage ICP d'un nuage caméra hors interface."""
        try:
            points, triangles = self.vue3d.donnees_maillage_simulation()
        except ValueError as error:
            QMessageBox.warning(self, "Modèle indisponible", str(error))
            return

        self._revision_recalage = self.vue3d.revision_modele
        self.panneau_simulation.definir_en_cours(True)
        self.thread_recalage = RegistrationThread(
            points=points,
            triangles=triangles,
            chemin_scan=parametres["path"],
            unite=parametres["unit"],
            voxel_mm=parametres["voxel_mm"],
            n_starts=parametres["n_starts"],
            compute_backend=parametres["compute_backend"],
        )
        self.thread_recalage.progression.connect(
            self.panneau_simulation.definir_progression
        )
        self.thread_recalage.termine.connect(self._recalage_fichier_termine)
        self.thread_recalage.erreur.connect(self._recalage_fichier_echoue)
        self.thread_recalage.start()
        self.statusBar().showMessage("Import du scan et recalage ICP en cours…")

    def _demarrer_xtion(self, mode_camera, dossier_runtime):
        if self.thread_xtion is not None and self.thread_xtion.isRunning():
            self.panneau_simulation.definir_camera_echec(
                "La connexion précédente est encore active ou en fermeture. Réessayez dans un instant."
            )
            return
        if mode_camera == "l515":
            self.panneau_simulation.effacer_vues_l515()
        self._erreur_xtion = None
        self.thread_xtion = (
            XtionCameraThread(dossier_runtime)
            if mode_camera == "xtion"
            else RealSenseL515CameraThread()
        )
        self.thread_xtion.apercu_disponible.connect(
            self.panneau_simulation.afficher_apercu_xtion
        )
        self.thread_xtion.pret.connect(self._xtion_pret)
        self.thread_xtion.statut.connect(self.panneau_simulation.etat_xtion.setText)
        self.thread_xtion.capture_terminee.connect(
            self.panneau_simulation.definir_capture_xtion
        )
        self.thread_xtion.erreur.connect(self._xtion_echec)
        self.thread_xtion.finished.connect(self._xtion_terminee)
        self.thread_xtion.start()

    def _xtion_pret(self, message):
        self.panneau_simulation.definir_camera_prete(True)
        self.panneau_simulation.etat_xtion.setText(message)
        self.statusBar().showMessage(message)

    def _arreter_xtion(self):
        if self.thread_xtion is None or not self.thread_xtion.isRunning():
            self.panneau_simulation.definir_camera_prete(False)
            return
        self.panneau_simulation.definir_camera_arret()
        self.thread_xtion.requestInterruption()

    def _xtion_terminee(self):
        message = self._erreur_xtion or "Caméra déconnectée."
        self.panneau_simulation.definir_camera_prete(False)
        if self.panneau_simulation.source.currentData() in {"xtion", "l515"}:
            self.panneau_simulation.etat_xtion.setText(message)
            self.statusBar().showMessage(message)
        self._erreur_xtion = None

    def _xtion_echec(self, message):
        self._erreur_xtion = message
        self.panneau_simulation.definir_camera_echec(message)
        self.statusBar().showMessage("Échec de la caméra")
        QMessageBox.critical(self, "Caméra indisponible", message)

    def _capturer_xtion(self, nombre_images, roi):
        if self.thread_xtion is None or not self.thread_xtion.isRunning():
            self.panneau_simulation.definir_camera_echec(
                "La caméra n'est pas connectée."
            )
            return
        if self.panneau_simulation.source.currentData() == "l515":
            capture_demandee = self.thread_xtion.demander_capture(
                nombre_images, roi
            )
        else:
            capture_demandee = self.thread_xtion.demander_capture(nombre_images)
        if not capture_demandee:
            self.panneau_simulation.etat_xtion.setText(
                "Une capture est déjà en cours."
            )
            return
        self.panneau_simulation.definir_capture_en_cours(True)

    def _convertir_capture_xtion(self, profondeur, calibration, chemin):
        self.panneau_simulation.definir_conversion_xtion(
            True, "Extraction de l'objet et création du nuage PLY…"
        )
        self.thread_conversion_xtion = PointCloudConversionThread(
            profondeur, calibration, chemin
        )
        self.thread_conversion_xtion.termine.connect(self._nuage_xtion_termine)
        self.thread_conversion_xtion.erreur.connect(self._nuage_xtion_echec)
        self.thread_conversion_xtion.start()

    def _fusionner_vues_l515(self, captures, chemin):
        if self.thread_fusion_l515 is not None and self.thread_fusion_l515.isRunning():
            self.panneau_simulation.definir_conversion_xtion(
                False, "Une fusion L515 est déjà en cours."
            )
            return
        self.thread_fusion_l515 = L515FusionThread(captures, chemin)
        self.thread_fusion_l515.progression.connect(
            self.panneau_simulation.etat_xtion.setText
        )
        self.thread_fusion_l515.termine.connect(self._nuage_xtion_termine)
        self.thread_fusion_l515.erreur.connect(self._nuage_xtion_echec)
        self.thread_fusion_l515.start()

    def _apercu_vues_l515(self, captures):
        if self.thread_fusion_l515 is not None and self.thread_fusion_l515.isRunning():
            self.panneau_simulation.definir_apercu_en_cours(
                False, "Une fusion L515 est déjà en cours."
            )
            return
        self.thread_fusion_l515 = L515FusionThread(captures)
        self.thread_fusion_l515.progression.connect(
            self.panneau_simulation.etat_xtion.setText
        )
        self.thread_fusion_l515.nuage_termine.connect(
            self._afficher_apercu_nuage_l515
        )
        self.thread_fusion_l515.erreur.connect(
            self._apercu_nuage_l515_echec
        )
        self.thread_fusion_l515.finished.connect(
            self.panneau_simulation.terminer_apercu_l515
        )
        self.thread_fusion_l515.start()

    def _afficher_apercu_nuage_l515(self, points):
        try:
            self._apercu_l515_dialog = PointCloudPreviewDialog(points, self)
        except (ValueError, RuntimeError) as error:
            self._apercu_nuage_l515_echec(str(error))
            return
        self._apercu_l515_dialog.show()
        self.panneau_simulation.etat_xtion.setText(
            f"Aperçu 3D prêt : {len(points)} points. "
            "La fenêtre montre l'objet isolé, sans texture couleur."
        )

    def _apercu_nuage_l515_echec(self, message):
        self.panneau_simulation.definir_apercu_en_cours(
            False, f"Impossible de créer l'aperçu : {message}"
        )
        QMessageBox.critical(self, "Aperçu du nuage impossible", message)

    def _nuage_xtion_termine(self, chemin):
        self.panneau_simulation.definir_conversion_xtion(False)
        self.panneau_simulation.charger_scan_xtion(chemin)
        self.statusBar().showMessage(f"Nuage caméra enregistré : {chemin}")

    def _nuage_xtion_echec(self, message):
        self.panneau_simulation.definir_conversion_xtion(False, message)
        self.statusBar().showMessage("Échec de l'extraction du nuage caméra")
        QMessageBox.critical(self, "Conversion impossible", message)

    def _recalage_fichier_termine(self, resultat):
        self.panneau_simulation.definir_en_cours(False)
        if self._revision_recalage != self.vue3d.revision_modele:
            self.panneau_simulation.definir_modele_disponible(
                self.vue3d.zone is not None
            )
            self.panneau_simulation.definir_echec(
                "Le modèle a changé pendant le calcul. Relancez le recalage sur le modèle actuel."
            )
            self.statusBar().showMessage("Résultat ignoré : le modèle a changé")
            return
        try:
            self.panneau_comparaison.afficher_resultat(resultat)
        except (ValueError, RuntimeError) as error:
            self.panneau_simulation.definir_echec(str(error))
            QMessageBox.critical(self, "Affichage impossible", str(error))
            return
        self.onglets_principaux.setCurrentWidget(self.panneau_comparaison)
        self.action_crayon.setChecked(False)
        self.action_gomme.setChecked(False)
        self.panneau_simulation.afficher_resultat(resultat)
        self.statusBar().showMessage(
            f"Recalage terminé : fitness {resultat['fitness']:.1%}, "
            f"RMSE {resultat['rmse_mm']:.2f} mm"
        )

    def _recalage_fichier_echoue(self, message):
        self.panneau_simulation.definir_en_cours(False)
        self.panneau_simulation.definir_echec(message)
        self.statusBar().showMessage("Échec du recalage du scan")
        QMessageBox.critical(self, "Recalage impossible", message)

    def _simulation_terminee(self, resultat):
        self.panneau_simulation.definir_en_cours(False)
        if self._revision_simulation != self.vue3d.revision_modele:
            self.panneau_simulation.definir_modele_disponible(
                self.vue3d.zone is not None
            )
            self.panneau_simulation.definir_echec(
                "Le modèle a changé pendant le calcul. Relancez la simulation sur le modèle actuel."
            )
            self.statusBar().showMessage("Résultat ignoré : le modèle a changé")
            return
        try:
            self.panneau_comparaison.afficher_resultat(resultat)
        except (ValueError, RuntimeError) as error:
            self.panneau_simulation.definir_echec(str(error))
            QMessageBox.critical(self, "Affichage impossible", str(error))
            return
        self.onglets_principaux.setCurrentWidget(self.panneau_comparaison)
        self.action_crayon.setChecked(False)
        self.action_gomme.setChecked(False)
        self.panneau_simulation.afficher_resultat(resultat)
        self.statusBar().showMessage(
            f"Simulation terminée : erreur moyenne {resultat['mean_pose_error_mm']:.2f} mm"
        )

    def _simulation_echouee(self, message):
        self.panneau_simulation.definir_en_cours(False)
        self.panneau_simulation.definir_echec(message)
        self.statusBar().showMessage("Échec de la simulation caméra/ICP")
        QMessageBox.critical(self, "Simulation impossible", message)

    def _effacer_scan_simule(self):
        self.vue3d.effacer_scan_simule()
        self.panneau_comparaison.effacer()
        self.onglets_principaux.setCurrentWidget(self.vue3d)
        self.panneau_simulation.definir_scan_disponible(False)
        self.panneau_simulation.etat.setText("Nuage simulé effacé.")

    def _creer_barre_outils(self):
        """Barre d'outils de marquage : crayon, gomme, annuler, rétablir."""
        barre = QToolBar("Marquage", self)
        barre.setIconSize(QSize(24, 24))
        barre.setMovable(False)

        self.action_crayon = QAction(icone("crayon"), "Marquer la zone (M)", self)
        self.action_gomme = QAction(icone("gomme"), "Gomme (E)", self)
        self.action_annuler = QAction(icone("annuler"), "Annuler (Ctrl+Z)", self)
        self.action_retablir = QAction(icone("retablir"), "Rétablir (Ctrl+Y)", self)

        self.action_crayon.setShortcut("M")
        self.action_gomme.setShortcut("E")
        self.action_annuler.setShortcut("Ctrl+Z")
        self.action_retablir.setShortcut("Ctrl+Y")
        for action in (self.action_crayon, self.action_gomme,
                       self.action_annuler, self.action_retablir):
            action.setToolTip(action.text())

        # crayon et gomme : un seul actif à la fois, ou aucun
        self.action_crayon.setCheckable(True)
        self.action_gomme.setCheckable(True)
        groupe = QActionGroup(self)
        groupe.setExclusionPolicy(QActionGroup.ExclusionPolicy.ExclusiveOptional)
        groupe.addAction(self.action_crayon)
        groupe.addAction(self.action_gomme)

        barre.addAction(self.action_crayon)
        barre.addAction(self.action_gomme)
        barre.addSeparator()
        barre.addAction(self.action_annuler)
        barre.addAction(self.action_retablir)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, barre)

        self.action_crayon.toggled.connect(self._mode_marquage_change)
        self.action_gomme.toggled.connect(self._mode_marquage_change)
        self.action_annuler.triggered.connect(self.vue3d.annuler)
        self.action_retablir.triggered.connect(self.vue3d.retablir)
        self.vue3d.modele_charge.connect(self._modele_pret)

        self._outils_marquage = (self.action_crayon, self.action_gomme,
                                 self.action_annuler, self.action_retablir)
        for action in self._outils_marquage:
            action.setEnabled(False)   # actifs seulement quand un modèle est chargé

    def _mode_marquage_change(self):
        """Crayon ou gomme enclenché : on marque. Aucun : rotation normale."""
        crayon = self.action_crayon.isChecked()
        gomme = self.action_gomme.isChecked()
        self.vue3d.definir_gomme(gomme)
        self.vue3d.activer_marquage(crayon or gomme)

    def _modele_pret(self):
        """Un modèle vient d'être chargé : on active les outils, mode marquage coupé."""
        for action in self._outils_marquage:
            action.setEnabled(True)
        self.action_crayon.setChecked(False)
        self.action_gomme.setChecked(False)

    def _enregistrer_zone(self):
        """Enregistre la zone marquée comme un modèle 3D à part."""
        zone = self.vue3d.zone
        if zone is None or not zone.masque.any():
            self.statusBar().showMessage("Aucune zone marquée à enregistrer")
            return
        base = self.vue3d.chemin_modele
        defaut = os.path.splitext(base)[0] + "_zone.vtp" if base else "zone.vtp"
        chemin, _ = QFileDialog.getSaveFileName(
            self, "Enregistrer la zone", defaut,
            "Zone rechargeable (*.vtp);;Zone pour un autre logiciel (*.stl)",
        )
        if not chemin:
            return
        if not os.path.splitext(chemin)[1]:
            chemin += ".vtp"
        try:
            n = self.vue3d.exporter_zone(chemin)
        except Exception as e:
            QMessageBox.critical(self, "Enregistrement impossible", str(e))
            return
        self.statusBar().showMessage(f"Zone enregistrée ({n} triangles) : {chemin}")

    def _charger_zone(self):
        """Recharge une zone enregistrée sur le modèle affiché."""
        base = self.vue3d.chemin_modele
        dossier = os.path.dirname(base) if base else ""
        chemin, _ = QFileDialog.getOpenFileName(
            self, "Charger une zone", dossier, "Zone enregistrée (*.vtp)"
        )
        if not chemin:
            return
        try:
            n = self.vue3d.importer_zone(chemin)
        except Exception as e:
            QMessageBox.critical(self, "Chargement impossible", str(e))
            return
        self.statusBar().showMessage(f"Zone chargée ({n} triangles) : {chemin}")

    def closeEvent(self, event):
        if self.thread_xtion is not None and self.thread_xtion.isRunning():
            event.ignore()
            if not self._fermeture_apres_xtion:
                self._fermeture_apres_xtion = True
                self.thread_xtion.requestInterruption()
                self.thread_xtion.finished.connect(self.close)
            return
        if (
            self.thread_fusion_l515 is not None
            and self.thread_fusion_l515.isRunning()
        ):
            event.ignore()
            if not self._fermeture_apres_fusion:
                self._fermeture_apres_fusion = True
                self.thread_fusion_l515.finished.connect(self.close)
            return
        super().closeEvent(event)