import os
os.environ.setdefault("MESA_D3D12_DEFAULT_ADAPTER_NAME", "NVIDIA")
import numpy as np

from PySide6.QtWidgets import QWidget, QVBoxLayout, QRubberBand
from PySide6.QtCore import Qt, QEvent, Signal, QPoint, QRect
from pyvistaqt import QtInteractor
import pyvista as pv
from vtkmodules.vtkCommonCore import vtkIdList, vtkPoints
from vtkmodules.vtkCommonDataModel import vtkStaticCellLocator
from vtkmodules.util.numpy_support import vtk_to_numpy

from app.modules.marquage import ZoneMarquee, extraire_zone, lire_indices_zone
from app.modules.maillage import sauvegarder_maillage

COULEUR_OS = "#b89b6a"     # beige os
COULEUR_ZONE = "#1f6feb"   # zone marquée (le rouge reste réservé à la sécurité)


class Viewer3D(QWidget):
    zone_modifiee = Signal(float)   # aire de la zone marquée, en mm²
    modele_charge = Signal()
    cadrage_termine = Signal(object, str)

    def __init__(self):
        """Vue 3D avec marquage de surface par glisser."""
        super().__init__()
        self.plotter = QtInteractor(self)
        print(self.plotter.render_window.ReportCapabilities())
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
        self._revision_modele = 0
        self._acteurs_scan_simule = []
        self.zone_camera = None
        self._acteur_zone_camera = None
        self._acteur_contour_zone_camera = None
        self._selection_cadrage_active = False
        self._debut_cadrage = None
        self._marge_cadrage_mm = 2.0
        self._cadre_souris = QRubberBand(QRubberBand.Shape.Rectangle, self.plotter)

        # intercepte la souris sur la vue 3D pour le marquage
        self.plotter.installEventFilter(self)

        self.plotter.add_mesh(pv.Sphere())

    def charger_stl(self, chemin):
        """Charge un modèle (.vtp ou .stl) et prépare le marquage."""
        maillage = pv.read(chemin).triangulate(inplace=False)
        self.chemin_modele = chemin
        self._revision_modele += 1
        self._acteurs_scan_simule = []
        self.zone_camera = None
        self._acteur_zone_camera = None
        self._acteur_contour_zone_camera = None
        self._selection_cadrage_active = False
        self._cadre_souris.hide()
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
        self.localisateur.SetDataSet(self.zone.maillage)
        self.localisateur.BuildLocator()

        self.plotter.enable_anti_aliasing("fxaa")
        self.plotter.enable_eye_dome_lighting()
        self.plotter.reset_camera()
        self.modele_charge.emit()

    @property
    def revision_modele(self):
        return self._revision_modele

    def demarrer_selection_cadrage(self, marge_mm):
        if self.zone is None:
            raise ValueError("Chargez un modèle 3D avant de cadrer la caméra.")
        if marge_mm < 0:
            raise ValueError("La marge de cadrage doit être positive ou nulle.")
        self.activer_marquage(False)
        self._marge_cadrage_mm = float(marge_mm)
        self._debut_cadrage = None
        self._selection_cadrage_active = True
        self.plotter.setCursor(Qt.CursorShape.CrossCursor)
        self.plotter.setFocus()
        self.cadrage_termine.emit(
            None,
            "Faites glisser un rectangle sur la surface à scanner (Échap pour annuler).",
        )

    def annuler_selection_cadrage(self):
        self._selection_cadrage_active = False
        self._debut_cadrage = None
        self._cadre_souris.hide()
        self.plotter.setCursor(Qt.CursorShape.ArrowCursor)
        self.cadrage_termine.emit(None, "Sélection du cadrage annulée.")

    def _creer_cadrage_depuis_rectangle(self, rectangle):
        bounds = rectangle.normalized().intersected(self.plotter.rect())
        if bounds.width() < 12 or bounds.height() < 12:
            raise ValueError("Rectangle trop petit : encadrez une zone plus grande.")

        camera = self.plotter.camera
        camera_position = np.asarray(camera.GetPosition(), dtype=float)
        focal_point = np.asarray(camera.GetFocalPoint(), dtype=float)
        view_distance = np.linalg.norm(focal_point - camera_position)
        if view_distance < 1e-8:
            raise ValueError("La vue caméra est invalide. Recentrez le modèle et réessayez.")
        viewport_height = self.plotter.renderer.GetSize()[1]
        view_angle = np.radians(camera.GetViewAngle())
        pixels_per_mm = viewport_height / (
            2 * view_distance * np.tan(view_angle / 2)
        )
        padding_px = int(np.ceil(self._marge_cadrage_mm * pixels_per_mm))
        ratio = self.plotter.devicePixelRatioF()
        padding_logical = int(np.ceil(padding_px / ratio))
        sampling_bounds = bounds.adjusted(
            -padding_logical,
            -padding_logical,
            padding_logical,
            padding_logical,
        ).intersected(self.plotter.rect())

        sample_rows = min(101, max(12, int(np.ceil(sampling_bounds.height() / 2)) + 1))
        sample_columns = min(
            101, max(12, int(np.ceil(sampling_bounds.width() / 2)) + 1)
        )
        samples = []
        for row in np.linspace(
            sampling_bounds.top(), sampling_bounds.bottom(), sample_rows
        ):
            for column in np.linspace(
                sampling_bounds.left(), sampling_bounds.right(), sample_columns
            ):
                hit = self._surface_sous_position(
                    QPoint(int(column), int(row))
                )
                if hit is not None:
                    samples.append(hit)
        if len(samples) < 12:
            raise ValueError(
                "Pas assez de surface visible dans le rectangle. "
                "Tournez le modèle vers la caméra, puis réessayez."
            )
        indices = np.unique([cell_id for _, cell_id in samples])

        forward = np.asarray(camera.GetFocalPoint(), dtype=float) - camera_position
        forward_length = np.linalg.norm(forward)
        if forward_length < 1e-8:
            raise ValueError("La vue caméra est invalide. Recentrez le modèle et réessayez.")
        forward /= forward_length
        camera_up = np.asarray(camera.GetViewUp(), dtype=float)
        right = np.cross(forward, camera_up)
        right_length = np.linalg.norm(right)
        if right_length < 1e-8:
            raise ValueError("La vue caméra est singulière. Réorientez le modèle et réessayez.")
        right /= right_length
        up = np.cross(right, forward)
        basis = np.column_stack((right, up, forward))

        surface = self.zone.maillage.extract_cells(indices).extract_surface()
        points = np.asarray(surface.points, dtype=float)
        origin = points.mean(axis=0)
        local_points = (points - origin) @ basis
        minimum = local_points.min(axis=0)
        maximum = local_points.max(axis=0)
        if len(indices) < 10:
            raise ValueError(
                f"Le rectangle ne couvre que {len(indices)} triangles. "
                "Agrandissez le rectangle ou augmentez la marge."
            )
        self.effacer_zone_camera()

        self._acteur_zone_camera = self.plotter.add_mesh(
            surface,
            color="#2aa876",
            opacity=0.75,
            show_edges=False,
            name="zone-camera-selectionnee",
        )
        contour = surface.extract_feature_edges(
            boundary_edges=True,
            feature_edges=False,
            manifold_edges=False,
            non_manifold_edges=False,
        )
        self._acteur_contour_zone_camera = self.plotter.add_mesh(
            contour,
            color="#075c3b",
            line_width=4,
            name="contour-surface-camera",
        )
        self.zone_camera = {
            "origin": origin,
            "basis": basis,
            "minimum": minimum,
            "maximum": maximum,
            "camera_position": camera_position,
            "camera_up": up,
            "selected_triangles": indices,
            "n_triangles": len(indices),
        }
        self.plotter.render()
        return len(indices)

    def effacer_zone_camera(self):
        for acteur in (self._acteur_zone_camera, self._acteur_contour_zone_camera):
            if acteur is not None:
                self.plotter.remove_actor(acteur, render=False)
        self._acteur_zone_camera = None
        self._acteur_contour_zone_camera = None
        self.zone_camera = None
        self.plotter.render()

    def keyPressEvent(self, event):
        if self._selection_cadrage_active and event.key() == Qt.Key.Key_Escape:
            self.annuler_selection_cadrage()
            return
        super().keyPressEvent(event)

    def donnees_maillage_simulation(self):
        """Retourne des copies des sommets (mm) et triangles du modèle affiché."""
        if self.zone is None:
            raise ValueError("Chargez un modèle 3D avant de lancer une simulation.")
        maillage = self.zone.maillage.triangulate(inplace=False)
        faces = np.asarray(maillage.faces, dtype=np.int64)
        if not len(faces) or len(faces) % 4:
            raise ValueError("Le modèle affiché ne contient pas de surface triangulée.")
        faces = faces.reshape(-1, 4)
        if np.any(faces[:, 0] != 3):
            raise ValueError("Le modèle affiché contient des cellules qui ne sont pas triangulaires.")
        return np.asarray(maillage.points).copy(), faces[:, 1:].copy()

    def afficher_scan_recale(self, points_mm, matched_mask):
        """Superpose les points ICP recalés au modèle affiché, en coordonnées millimétriques."""
        points = np.asarray(points_mm, dtype=float)
        matched = np.asarray(matched_mask, dtype=bool)
        if points.ndim != 2 or points.shape[1] != 3 or len(points) != len(matched):
            raise ValueError("Le nuage recalé ou son masque de correspondance est invalide.")
        if not len(points):
            raise ValueError("Le nuage recalé ne contient aucun point à afficher.")
        self.effacer_scan_simule()
        self.activer_marquage(False)
        points_correspondants = pv.PolyData(points[matched])
        points_hors_tolerance = pv.PolyData(points[~matched])
        if points_correspondants.n_points:
            self._acteurs_scan_simule.append(self.plotter.add_points(
                points_correspondants,
                color="#f0a202",
                point_size=6,
                render_points_as_spheres=True,
                name="scan-simule-correspondant",
            ))
        if points_hors_tolerance.n_points:
            self._acteurs_scan_simule.append(self.plotter.add_points(
                points_hors_tolerance,
                color="#dc3545",
                point_size=6,
                render_points_as_spheres=True,
                name="scan-simule-hors-tolerance",
            ))
        self.plotter.render()

    def effacer_scan_simule(self):
        """Retire le nuage simulé sans modifier le modèle ni le marquage."""
        for acteur in self._acteurs_scan_simule:
            self.plotter.remove_actor(acteur, render=False)
        self._acteurs_scan_simule.clear()
        self.plotter.render()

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
        if self._selection_cadrage_active and source is self.plotter:
            event_type = event.type()
            if event_type == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.annuler_selection_cadrage()
                return True
            if (event_type == QEvent.Type.MouseButtonPress
                    and event.button() == Qt.MouseButton.LeftButton):
                self._debut_cadrage = event.position().toPoint()
                self._cadre_souris.setGeometry(
                    QRect(self._debut_cadrage, self._debut_cadrage)
                )
                self._cadre_souris.show()
                return True
            if event_type == QEvent.Type.MouseMove and self._debut_cadrage is not None:
                self._cadre_souris.setGeometry(
                    QRect(self._debut_cadrage, event.position().toPoint()).normalized()
                )
                return True
            if (event_type == QEvent.Type.MouseButtonRelease
                    and event.button() == Qt.MouseButton.LeftButton
                    and self._debut_cadrage is not None):
                rectangle = QRect(
                    self._debut_cadrage, event.position().toPoint()
                ).normalized()
                self._debut_cadrage = None
                self._cadre_souris.hide()
                self._selection_cadrage_active = False
                self.plotter.setCursor(Qt.CursorShape.ArrowCursor)
                try:
                    count = self._creer_cadrage_depuis_rectangle(rectangle)
                    self.cadrage_termine.emit(
                        self.zone_camera,
                        f"Surface à scanner sélectionnée : {count} triangles (vert). "
                        "Retracez un rectangle pour la modifier.",
                    )
                except ValueError as error:
                    self.cadrage_termine.emit(None, str(error))
                return True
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
        hit = self._surface_sous_position(position)
        return None if hit is None else hit[0]

    def _surface_sous_position(self, position):
        """Point visible et indice du triangle sous une coordonnée écran."""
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
        if len(coords) == 0 or ids.GetNumberOfIds() != len(coords):
            return None
        index = np.argmin(np.linalg.norm(coords - debut, axis=1))
        return coords[index], ids.GetId(int(index))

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