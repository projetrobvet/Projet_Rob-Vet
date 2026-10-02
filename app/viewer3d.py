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
        self.plotter.set_background("#2b2b2b")

        self.plotter.add_mesh(pv.Sphere())

    def charger_stl(self, chemin):
        maillage = pv.read(chemin)
        self.plotter.clear()
        self.plotter.add_mesh(maillage, color="ivory")
        self.plotter.reset_camera()

    def dessus(self):
        self.plotter.view_xy()

    def face(self):
        self.plotter.view_xz()

    def cote(self):
        self.plotter.view_yz()

    def recentrer(self):
        self.plotter.reset_camera()