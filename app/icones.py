"""Icônes de la barre d'outils, dessinées en SVG (aucun fichier image à gérer)."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer

_FORMES = {
    "crayon": '<path d="M4 20h4l10.5 -10.5a2.828 2.828 0 1 0 -4 -4l-10.5 10.5v4"/>'
              '<path d="M13.5 6.5l4 4"/>',
    "gomme": '<path d="M19 20h-10.5l-4.21 -4.3a1 1 0 0 1 0 -1.41l10 -10a1 1 0 0 1 1.41 0'
             'l5 5a1 1 0 0 1 0 1.41l-9.2 9.3"/><path d="M18 13.3l-6.3 -6.3"/>',
    "annuler": '<path d="M9 14l-4 -4l4 -4"/><path d="M5 10h11a4 4 0 1 1 0 8h-1"/>',
    "retablir": '<path d="M15 14l4 -4l-4 -4"/><path d="M19 10h-11a4 4 0 1 0 0 8h1"/>',
}


def _pixmap(nom, couleur, taille):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{taille}" height="{taille}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{couleur}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">{_FORMES[nom]}</svg>'
    )
    rendu = QSvgRenderer(svg.encode())
    pixmap = QPixmap(taille, taille)
    pixmap.fill(Qt.GlobalColor.transparent)
    peintre = QPainter(pixmap)
    rendu.render(peintre)
    peintre.end()
    return pixmap


def icone(nom, couleur="#1f2933", couleur_active="#ffffff", taille=48):
    """Icône avec deux états : normal (couleur) et enclenché (couleur_active)."""
    ic = QIcon()
    ic.addPixmap(_pixmap(nom, couleur, taille), QIcon.Mode.Normal, QIcon.State.Off)
    ic.addPixmap(_pixmap(nom, couleur_active, taille), QIcon.Mode.Normal, QIcon.State.On)
    return ic