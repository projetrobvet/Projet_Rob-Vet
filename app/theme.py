"""Thème de l'application : couleurs et style des widgets."""
from string import Template

from PySide6.QtGui import QPalette, QColor

THEMES = {
    "clair": {
        "fond": "#f3f5f8", "panneau": "#ffffff",
        "texte": "#1f2933", "texte_doux": "#52606d",
        "bordure": "#cbd2d9", "accent": "#1f6feb", "accent_survol": "#1a5fd0",
        "accent_texte": "#ffffff", "inactif_fond": "#e4e7eb", "inactif_texte": "#9aa5b1",
    },
    "sombre": {
        "fond": "#1e2227", "panneau": "#2a3037",
        "texte": "#e6e9ed", "texte_doux": "#a9b2bc",
        "bordure": "#3d4650", "accent": "#4c9aff", "accent_survol": "#6aaeff",
        "accent_texte": "#0b1620", "inactif_fond": "#2a3037", "inactif_texte": "#6b7580",
    },
}

STYLE = Template("""
QPushButton {
    background-color: $accent; color: $accent_texte;
    border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600;
}
QPushButton:hover { background-color: $accent_survol; }
QPushButton:pressed { background-color: $accent_survol; }
QPushButton:disabled { background-color: $inactif_fond; color: $inactif_texte; }

QPushButton[secondaire="true"] {
    background-color: $panneau; color: $texte; border: 1px solid $bordure;
}
QPushButton[secondaire="true"]:hover { background-color: $fond; }

QGroupBox {
    border: 1px solid $bordure; border-radius: 6px;
    margin-top: 14px; padding-top: 8px; font-weight: 600;
}
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }

QDockWidget::title {
    background-color: $panneau; padding: 6px;
    border-bottom: 1px solid $bordure; font-weight: 600;
}

QProgressBar {
    border: 1px solid $bordure; border-radius: 4px;
    background-color: $panneau; text-align: center;
}
QProgressBar::chunk { background-color: $accent; border-radius: 3px; }

QToolTip { background-color: $panneau; color: $texte; border: 1px solid $bordure; }

QToolBar { background-color: $panneau; border-bottom: 1px solid $bordure; spacing: 4px; padding: 4px; }
QToolButton { background-color: transparent; border: 1px solid transparent; border-radius: 6px; padding: 6px; }
QToolButton:hover { background-color: $fond; border-color: $bordure; }
QToolButton:checked { background-color: $accent; border-color: $accent; }
""")


def appliquer_theme(app, nom="clair"):
    """Applique le thème 'clair' ou 'sombre' à toute l'application."""
    c = THEMES[nom]
    app.setStyle("Fusion")  # style uniforme, qui respecte la palette

    p = QPalette()
    R, G = QPalette.ColorRole, QPalette.ColorGroup
    p.setColor(R.Window, QColor(c["fond"]))
    p.setColor(R.WindowText, QColor(c["texte"]))
    p.setColor(R.Base, QColor(c["panneau"]))
    p.setColor(R.AlternateBase, QColor(c["fond"]))
    p.setColor(R.Text, QColor(c["texte"]))
    p.setColor(R.Button, QColor(c["panneau"]))
    p.setColor(R.ButtonText, QColor(c["texte"]))
    p.setColor(R.Highlight, QColor(c["accent"]))
    p.setColor(R.HighlightedText, QColor(c["accent_texte"]))
    p.setColor(R.ToolTipBase, QColor(c["panneau"]))
    p.setColor(R.ToolTipText, QColor(c["texte"]))
    p.setColor(R.PlaceholderText, QColor(c["texte_doux"]))
    for role in (R.WindowText, R.Text, R.ButtonText):
        p.setColor(G.Disabled, role, QColor(c["inactif_texte"]))
    app.setPalette(p)

    app.setStyleSheet(STYLE.substitute(c))