import sys
from PySide6.QtWidgets import QApplication
from app.main_window import MainWindow
from app.theme import appliquer_theme


def main():
    app = QApplication(sys.argv)
    appliquer_theme(app, "clair")   # ou "sombre"
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()



