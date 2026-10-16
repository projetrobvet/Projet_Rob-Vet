from PySide6.QtWidgets import QWidget, QVBoxLayout
from pyvistaqt import QtInteractor
import pyvista as pv

class Viewer3D(QWidget):
    def __init__(self):
        """Initialise le widget Viewer3D avec 
        un QtInteractor pour l'affichage 3D."""
        super().__init__()
        self.plotter = QtInteractor(self)
        layout = QVBoxLayout()
        layout.addWidget(self.plotter)
        self.setLayout(layout)
        self.plotter.set_background("#e9edf2")

        self.plotter.add_mesh(pv.Sphere())

    def charger_stl(self, chemin):
        maillage = pv.read(chemin)
        self.plotter.clear()
        self.plotter.add_mesh(
            maillage,
            color="#b89b6a",       # beige os, plus soutenu que l'ivoire
            smooth_shading=True,   # adoucit les facettes
            ambient=0.25,          # lumière de base : évite les zones trop noires
            diffuse=0.75,          # lumière directe : moins agressive qu'avant
            specular=0.2,          # reflets discrets
            specular_power=15,
        )
        self.plotter.enable_anti_aliasing("fxaa")  # contours plus nets
        self.plotter.enable_eye_dome_lighting()
        self.plotter.reset_camera()

    def dessus(self):
        self.plotter.view_xy()

    def face(self):
        self.plotter.view_xz()

    def cote(self):
        self.plotter.view_yz()

    def recentrer(self):
        self.plotter.reset_camera()