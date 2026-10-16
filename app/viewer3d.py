import numpy as np

from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import Signal, Qt
from pyvistaqt import QtInteractor
import pyvista as pv

from app.modules.marquage import ZoneMarquee

COULEUR_OS = "#b89b6a"     # beige os
COULEUR_ZONE = "#1f6feb"   # zone marquée (le rouge reste réservé à la sécurité)


class Viewer3D(QWidget):
    zone_modifiee = Signal(float)   # aire de la zone marquée, en mm²
    modele_charge = Signal()

    def __init__(self):
        """Initialise le widget Viewer3D avec
        un QtInteractor pour l'affichage 3D."""
        super().__init__()
        self.plotter = QtInteractor(self)
        layout = QVBoxLayout()
        layout.addWidget(self.plotter)
        self.setLayout(layout)
        self.plotter.set_background("#e9edf2")

        self.zone = None
        self.acteur = None
        self.rayon_mm = 3.0
        self.gomme = False

        self.plotter.add_mesh(pv.Sphere())

    def charger_stl(self, chemin):
        """Charge un modèle (.vtp ou .stl) et prépare le marquage."""
        maillage = pv.read(chemin)
        self.plotter.disable_picking()
        self.plotter.clear()

        self.zone = ZoneMarquee(maillage)
        self.gomme = False
        maillage.cell_data["zone"] = self.zone.masque.astype(np.uint8)

        self.acteur = self.plotter.add_mesh(
            maillage,
            scalars="zone",                    # 0 = os, 1 = zone marquée
            cmap=[COULEUR_OS, COULEUR_ZONE],
            clim=[0, 1],
            show_scalar_bar=False,
            smooth_shading=True,
            ambient=0.25,
            diffuse=0.75,
            specular=0.2,
            specular_power=15,
        )
        self.plotter.enable_anti_aliasing("fxaa")
        self.plotter.enable_eye_dome_lighting()
        self.plotter.reset_camera()
        self.modele_charge.emit()

    # ----- vues -----
    def dessus(self):
        self.plotter.view_xy()

    def face(self):
        self.plotter.view_xz()

    def cote(self):
        self.plotter.view_yz()

    def recentrer(self):
        self.plotter.reset_camera()

    # ----- marquage -----
    def activer_marquage(self, actif):
        """Active ou coupe le marquage par clic gauche."""
        if actif and self.zone is not None:
            self.plotter.enable_surface_point_picking(
                callback=self._point_clique,
                left_clicking=True,
                show_message=False,
                show_point=False,
                picker="cell",
            )
        else:
            self.plotter.disable_picking()
        actif_reel = actif and self.zone is not None
        self.plotter.setCursor(
            Qt.CursorShape.CrossCursor if actif_reel else Qt.CursorShape.ArrowCursor
        )

    def definir_rayon(self, rayon_mm):
        self.rayon_mm = rayon_mm

    def definir_gomme(self, actif):
        self.gomme = actif

    def annuler(self):
        if self.zone is not None and self.zone.annuler():
            self._rafraichir()

    def retablir(self):
        if self.zone is not None and self.zone.retablir():
            self._rafraichir()

    def reinitialiser_zone(self):
        if self.zone is not None:
            self.zone.reinitialiser()
            self._rafraichir()

    def _point_clique(self, point):
        if self.zone is None:
            return
        if self.gomme:
            self.zone.gommer(point, self.rayon_mm)
        else:
            self.zone.ajouter(point, self.rayon_mm)
        self._rafraichir()

    def _rafraichir(self):
        donnees = self.acteur.mapper.dataset
        donnees.cell_data["zone"][:] = self.zone.masque.astype(np.uint8)
        donnees.Modified()
        self.plotter.render()
        self.zone_modifiee.emit(self.zone.aire_mm2())