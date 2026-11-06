from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QGroupBox
from PySide6.QtCore import Signal

class ViewPanel(QWidget):
    dessus_demande = Signal()
    face_demandee = Signal()
    cote_demande = Signal()
    recentrer_demande = Signal()

    def __init__(self):
        """Initialise le panneau de vue avec des
        boutons pour changer la vue du modèle 3D."""
        super().__init__()
        layout = QVBoxLayout()
        bouton_dessus = QPushButton("Vue de dessus")
        bouton_face = QPushButton("Vue de face")
        bouton_cote = QPushButton("Vue de côté")
        bouton_recentrer = QPushButton("Recentrer")
        layout.addWidget(bouton_dessus)
        layout.addWidget(bouton_face)
        layout.addWidget(bouton_cote)
        layout.addWidget(bouton_recentrer)
        layout.addStretch()
        self.setLayout(layout)
        bouton_dessus.clicked.connect(self.dessus_demande.emit)
        bouton_face.clicked.connect(self.face_demandee.emit)
        bouton_cote.clicked.connect(self.cote_demande.emit)
        bouton_recentrer.clicked.connect(self.recentrer_demande.emit)
        bouton_dessus.setMinimumHeight(40)
        bouton_face.setMinimumHeight(40)
        bouton_cote.setMinimumHeight(40)
        bouton_recentrer.setMinimumHeight(40)
        for bouton in (bouton_dessus, bouton_face, bouton_cote, bouton_recentrer):
            bouton.setProperty("secondaire", True)