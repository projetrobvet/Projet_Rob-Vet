"""Aperçu 3D d'un nuage de points capturé."""

import numpy as np
import pyvista as pv
from pyvistaqt import QtInteractor
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout


class PointCloudPreviewDialog(QDialog):
    def __init__(self, points, parent=None):
        super().__init__(parent)
        points = np.asarray(points, dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != 3:
            raise ValueError("Le nuage à afficher doit avoir la forme N × 3.")
        points = points[np.isfinite(points).all(axis=1)]
        if not len(points):
            raise ValueError("Le nuage à afficher ne contient aucun point valide.")

        self.setWindowTitle("Aperçu 3D du nuage capturé")
        self.resize(900, 700)
        self.plotter = QtInteractor(self)
        self.plotter.set_background("#e9edf2")
        self.plotter.add_points(
            pv.PolyData(points),
            color="#d89a24",
            point_size=4,
            render_points_as_spheres=True,
            name="nuage-capture",
        )
        self.plotter.add_axes()
        self.plotter.view_isometric()
        self.plotter.reset_camera()

        layout = QVBoxLayout(self)
        layout.addWidget(self.plotter)
        layout.addWidget(QLabel(
            f"{len(points):,} points · coordonnées en mètres · "
            "faites glisser pour tourner et utilisez la molette pour zoomer."
        ))

    def closeEvent(self, event):
        self.plotter.close()
        super().closeEvent(event)
