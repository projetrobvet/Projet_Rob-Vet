"""Vues côte à côte du scan caméra et de son recalage ICP."""
import numpy as np
import pyvista as pv
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from pyvistaqt import QtInteractor


class SimulationComparison(QWidget):
    """Affiche le scan synthétique et le résultat ICP dans deux vues 3D."""

    def __init__(self):
        super().__init__()
        self.vue_scan = QtInteractor(self)
        self.vue_superposition = QtInteractor(self)

        scan_group = QWidget()
        scan_layout = QVBoxLayout(scan_group)
        self.titre_scan = QLabel("Nuage caméra importé ou simulé")
        self.description_scan = QLabel("Bleu : points dans le repère d'acquisition.")
        scan_layout.addWidget(self.titre_scan)
        scan_layout.addWidget(self.description_scan)
        scan_layout.addWidget(self.vue_scan)

        overlay_group = QWidget()
        overlay_layout = QVBoxLayout(overlay_group)
        overlay_layout.addWidget(QLabel("Modèle et recalage ICP"))
        overlay_layout.addWidget(QLabel(
            "Beige : modèle · orange : proche de la surface · rouge : écart supérieur au seuil ICP."
        ))
        overlay_layout.addWidget(self.vue_superposition)

        self.message = QLabel(
            "Lancez une simulation ou importez un scan dans l'onglet « Caméra + ICP »."
        )
        self.message.setWordWrap(True)
        views = QHBoxLayout()
        views.addWidget(scan_group, 1)
        views.addWidget(overlay_group, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message)
        layout.addLayout(views, 1)

    def afficher_resultat(self, result):
        """Remplace les deux vues par les résultats du dernier essai."""
        self.vue_scan.clear()
        self.vue_superposition.clear()
        self.message.hide()
        if result.get("source") == "fichier":
            self.titre_scan.setText(f"Scan importé : {result['file_name']}")
            self.description_scan.setText(
                "Bleu : points du fichier avant application de la pose ICP."
            )
        else:
            self.titre_scan.setText("Scan caméra simulé")
            self.description_scan.setText(
                "Bleu : scan replacé dans le repère du modèle par la pose simulée connue."
            )

        scan = pv.PolyData(np.asarray(result["camera_scan_points_mm"]))
        self.vue_scan.add_points(
            scan,
            color="#168aad",
            point_size=5,
            render_points_as_spheres=True,
        )
        self._preparer_vue(self.vue_scan)

        vertices = np.asarray(result["model_points_mm"])
        triangles = np.asarray(result["model_triangles"], dtype=np.int64)
        faces = np.column_stack((
            np.full(len(triangles), 3, dtype=np.int64),
            triangles,
        )).ravel()
        surface = pv.PolyData(vertices, faces)
        self.vue_superposition.add_mesh(
            surface,
            color="#b89b6a",
            opacity=0.5,
            smooth_shading=True,
        )

        points = np.asarray(result["scan_points_mm"])
        matched = np.asarray(result["matched_mask"], dtype=bool)
        if np.any(matched):
            self.vue_superposition.add_points(
                pv.PolyData(points[matched]),
                color="#f0a202",
                point_size=6,
                render_points_as_spheres=True,
            )
        if np.any(~matched):
            self.vue_superposition.add_points(
                pv.PolyData(points[~matched]),
                color="#dc3545",
                point_size=6,
                render_points_as_spheres=True,
            )
        self._preparer_vue(self.vue_superposition)

    def effacer(self):
        self.vue_scan.clear()
        self.vue_superposition.clear()
        self.message.show()

    @staticmethod
    def _preparer_vue(plotter):
        plotter.add_axes()
        plotter.enable_anti_aliasing("fxaa")
        plotter.reset_camera()
        plotter.render()
