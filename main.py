import sys
from PySide6.QtWidgets import QApplication
from app.main_window import  MainWindow

def main():
    app = QApplication(sys.argv) #crée l'app
    window = MainWindow() #crée la fenêtre
    window.show() #Affiche
    sys.exit(app.exec())

if __name__ == "__main__": main() 




