import numpy as np

from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import Qt, QEvent, Signal
from pyvistaqt import QtInteractor
import pyvista as pv
from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
from vtkmodules.util.numpy_support import vtk_to_numpy

from app.modules.marquage import ZoneMarquee
from app.modules.marquage import ZoneMarquee, extraire_zone, lire_indices_zone
from app.modules.maillage import sauvegarder_maillage

COULEUR_OS = "#b89b6a"     # beige os
COULEUR_ZONE = "#1f6feb"   # zone marquée (le rouge reste réservé à la sécurité)


class Viewer3D(QWidget):
    zone_modifiee = Signal(float)   # aire de la zone marquée, en mm²
    modele_charge = Signal()

    def __init__(self):
        """Vue 3D avec marquage de surface par glisser."""
        super().__init__()
        self.plotter = QtInteractor(self)
        layout = QVBoxLayout()
        layout.addWidget(self.plotter)
        self.setLayout(layout)
        self.plotter.set_background("#e9edf2")

        self.zone = None
        self.acteur = None
        self.localisateur = None
        self.chemin_modele = None
        self.rayon_mm = 3.0
        self.gomme = False
        self.marquage_actif = False
        self._trait_en_cours = False
        self._dernier_point = None

        # intercepte la souris sur la vue 3D pour le marquage
        self.plotter.installEventFilter(self)

        self.plotter.add_mesh(pv.Sphere())

    def charger_stl(self, chemin):
        """Charge un modèle (.vtp ou .stl) et prépare le marquage."""
        maillage = pv.read(chemin)
        self.chemin_modele = chemin
        self.marquage_actif = False
        self._trait_en_cours = False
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
        # index spatial pour trouver très vite le point sous la souris
        self.localisateur = vtkStaticCellLocator()
        self.localisateur.SetDataSet(self.acteur.mapper.dataset)
        self.localisateur.BuildLocator()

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
        """Active ou coupe le marquage (clic gauche maintenu = peindre)."""
        actif = bool(actif and self.zone is not None)
        if actif == self.marquage_actif:
            return
        if not actif and self._trait_en_cours:
            self._terminer_trait()
        self.marquage_actif = actif

        
        self.plotter.setCursor(
            Qt.CursorShape.CrossCursor if actif else Qt.CursorShape.ArrowCursor
        )
        self.plotter.render()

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

    def exporter_zone(self, chemin):
        """Enregistre uniquement la zone marquée. Renvoie son nombre de triangles."""
        if self.zone is None:
            raise ValueError("Aucun modèle chargé")
        sous = extraire_zone(self.zone.maillage, self.zone.masque)
        sauvegarder_maillage(sous, chemin)
        return sous.n_cells

    def importer_zone(self, chemin):
        """Recharge une zone enregistrée sur le modèle affiché."""
        if self.zone is None:
            raise ValueError("Chargez d'abord le modèle correspondant")
        indices = lire_indices_zone(chemin, self.zone.maillage)
        self.zone.definir_indices(indices)
        self._rafraichir()
        return len(indices)

    def eventFilter(self, source, event):
        """Souris sur la vue 3D : en mode marquage, le clic gauche peint."""
        if self.marquage_actif and source is self.plotter and self.zone is not None:
            type_evt = event.type()
            if (type_evt in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
                    and event.button() == Qt.MouseButton.LeftButton):
                self._trait_en_cours = True
                self._dernier_point = None
                self.zone.commencer_trait()
                self._peindre(event.position())
                return True
            if type_evt == QEvent.Type.MouseMove and self._trait_en_cours:
                self._peindre(event.position())
                return True
            if (type_evt == QEvent.Type.MouseButtonRelease
                    and event.button() == Qt.MouseButton.LeftButton
                    and self._trait_en_cours):
                self._terminer_trait()
                return True
        return super().eventFilter(source, event)

    def _terminer_trait(self):
        self._trait_en_cours = False
        self._dernier_point = None
        if self.zone is not None:
            self.zone.terminer_trait()

    def _point_sous_souris(self, position):
        """Point 3D (mm) de la surface sous la souris, ou None si on vise le vide."""
        if self.localisateur is None:
            return None
        ratio = self.plotter.devicePixelRatioF()
        x = position.x() * ratio
        y = (self.plotter.height() - position.y()) * ratio   # VTK : origine en bas
        rendu = self.plotter.renderer

        rendu.SetDisplayPoint(x, y, 0.0)
        rendu.DisplayToWorld()
        debut = np.array(rendu.GetWorldPoint())
        rendu.SetDisplayPoint(x, y, 1.0)
        rendu.DisplayToWorld()
        fin = np.array(rendu.GetWorldPoint())
        debut = debut[:3] / debut[3]
        fin = fin[:3] / fin[3]

        points = vtkPoints()
        ids = vtkIdList()
        if not self.localisateur.IntersectWithLine(debut.tolist(), fin.tolist(), 0.0, points, ids):
            return None
        coords = vtk_to_numpy(points.GetData())
        if len(coords) == 0:
            return None
        # le plus proche de la caméra = la face visible
        return coords[np.argmin(np.linalg.norm(coords - debut, axis=1))]

    def _peindre(self, position):
        point = self._point_sous_souris(position)
        if point is None:
            self._dernier_point = None
            return

        points = [point]
        if self._dernier_point is not None:
            # souris rapide : on comble les points manquants entre deux mesures
            distance = np.linalg.norm(point - self._dernier_point)
            pas = max(self.rayon_mm / 2, 0.5)
            if pas < distance < 20 * self.rayon_mm:
                n = int(distance // pas)
                t = np.arange(1, n + 1)[:, None] / (n + 1)
                points = list(self._dernier_point + (point - self._dernier_point) * t) + points
        self._dernier_point = point

        if self.gomme:
            self.zone.gommer(points, self.rayon_mm)
        else:
            self.zone.ajouter(points, self.rayon_mm)
        self._rafraichir()

    def _rafraichir(self):
        donnees = self.acteur.mapper.dataset
        donnees.cell_data["zone"][:] = self.zone.masque.astype(np.uint8)
        donnees.Modified()
        self.plotter.render()
        self.zone_modifiee.emit(self.zone.aire_mm2())