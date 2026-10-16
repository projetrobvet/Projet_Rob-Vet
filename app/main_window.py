import os

from PySide6.QtWidgets import QMainWindow, QLabel, QDockWidget, QFileDialog, QWidget, QVBoxLayout, QMessageBox
from PySide6.QtCore import Qt
from app.panels.import_panel import ImportPanel
from app.viewer3d import Viewer3D
from app.panels.view_panel import ViewPanel
from app.modules.dicom_loader import decrire_series
from app.workers import GenerationThread


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Assistant chirurgical")
        self.resize(1400, 850)
        self.dossier_dicom = None
        self.thread_generation = None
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
        self.menu_affichage = menu_bar.addMenu("&Affichage")
        parametres = menu_bar.addMenu("&Paramètres")
        aide = menu_bar.addMenu("&Aide")
        self.action_importer = fichier.addAction("Importer un dossier DICOM")
        action_stl = fichier.addAction("Ouvrir un modèle STL")
        action_stl.triggered.connect(self._ouvrir_stl)
        quitter = fichier.addAction("Quitter")
        quitter.triggered.connect(self.close)
        

    def _ouvrir_stl(self):
        """Ouvre une boîte de dialogue pour 
        sélectionner un fichier STL et
        charge le modèle dans le Viewer3D."""
        chemin, _ = QFileDialog.getOpenFileName(self, "Ouvrir un modèle 3D", "", "Modèles 3D (*.stl *.vtp)")
        if chemin:
            self.vue3d.charger_stl(chemin)

    def _creer_zone_centrale(self):
        """Crée la zone centrale de l'application avec
        un Viewer3D pour l'affichage 3D."""
        self.vue3d = Viewer3D()
        self.setCentralWidget(self.vue3d)

    def _creer_docks(self):
        """Crée les docks de l'application avec
        un QLabel affichant un texte temporaire.
        """  
        self.docks_outils = QDockWidget("Outils", self) #dock pour les outils 

        self.panneau_import = ImportPanel()
        self.panneau_vues = ViewPanel()
        
        conteneur = QWidget()
        layout = QVBoxLayout()
        layout.addWidget(self.panneau_import)
        layout.addWidget(self.panneau_vues)
        conteneur.setLayout(layout)
        self.docks_outils.setWidget(conteneur)

        self.panneau_import.dossier_choisi.connect(self._dossier_choisi)
        self.panneau_import.generation_demandee.connect(self._lancer_generation)
        
        self.panneau_vues.dessus_demande.connect(self.vue3d.dessus) # Connecter le signal du panneau de vues à la méthode
        self.panneau_vues.face_demandee.connect(self.vue3d.face)
        self.panneau_vues.cote_demande.connect(self.vue3d.cote)
        self.panneau_vues.recentrer_demande.connect(self.vue3d.recentrer)
        self.panneau_import.dossier_choisi.connect(
                    lambda d: self.statusBar().showMessage(f"Dossier : {d}")
                )
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.docks_outils)

        self.docks_securite = QDockWidget("Sécurité", self)
        self.docks_securite.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.docks_securite)

        self.docks_journal = QDockWidget("Journal", self)
        self.docks_journal.setWidget(QLabel("Contenu temporaire"))
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.docks_journal)

        self.menu_affichage.addAction(self.docks_outils.toggleViewAction())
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
