import sys
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from app.main_window import MainWindow
from app.preferences import render_backend
from app.theme import appliquer_theme


def main():
    if render_backend() == "cpu":
        QApplication.setAttribute(
            Qt.ApplicationAttribute.AA_UseSoftwareOpenGL, True
        )
    app = QApplication(sys.argv)
    appliquer_theme(app, "clair")   # ou "sombre"
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()



