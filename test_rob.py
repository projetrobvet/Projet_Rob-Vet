"""
Mouvements simples pour UR3 avec ur_rtde.

Usage :
    python mouvements_simples.py 192.168.1.50
"""
# --- Imports ---------------------------------------------------------------
import sys            # Module standard : donne accès aux arguments de la ligne de commande (sys.argv)
import rtde_control   # ur_rtde : interface pour ENVOYER des commandes de mouvement au robot
import rtde_receive   # ur_rtde : interface pour LIRE l'état du robot (positions, vitesses, forces...)

# --- Paramètres ------------------------------------------------------------
ip = sys.argv[1]      # sys.argv[0] = nom du script, sys.argv[1] = 1er argument -> l'adresse IP du robot
VITESSE = 0.05        # Vitesse linéaire de l'outil (TCP) en m/s : 5 cm/s, donc lent et sûr
ACCEL = 0.3           # Accélération de l'outil en m/s² (montée/descente en vitesse au début/fin de chaque mouvement)

# --- Connexion au robot ----------------------------------------------------
recv = rtde_receive.RTDEReceiveInterface(ip)
# Ouvre une connexion RTDE (port 30004) en LECTURE seule.
# Le robot envoie en continu son état (jusqu'à 500 Hz sur e-Series) ; cet objet le reçoit en tâche de fond.

ctrl = rtde_control.RTDEControlInterface(ip)
# Ouvre une connexion de CONTRÔLE : ur_rtde téléverse un petit programme URScript sur le robot
# et le lance. Ce programme attend ensuite nos ordres (moveL, moveJ, stop...).
# Sur un UR e-Series, le robot doit être en mode "Remote Control" pour que ça marche.

# --- Lecture de la position de départ --------------------------------------
depart = recv.getActualTCPPose()
# Renvoie la pose actuelle du TCP (bout de l'outil) dans le repère de la BASE du robot,
# sous forme de liste de 6 nombres : [x, y, z, rx, ry, rz]
#   x, y, z    : position en mètres
#   rx, ry, rz : orientation en "vecteur rotation" (axe-angle), en radians

print("Départ :", [round(v, 3) for v in depart])
# Affiche la pose, chaque valeur arrondie à 3 décimales (au millimètre près pour x, y, z)


# --- Fonction de déplacement -----------------------------------------------
def deplacer(dx=0, dy=0, dz=0):
    """Déplace l'outil de dx, dy, dz mètres par rapport au départ (orientation inchangée)."""
    # dx, dy, dz ont 0 comme valeur par défaut : on ne précise que les axes qui bougent.
    actuelle = recv.getActualTCPPose()     # relit la position du robot maintenant
    print("Position :", [round(v, 3) for v in actuelle[:3]])

    cible = actuelle.copy()                # part de la position actuelle
    # Copie la liste de départ. Sans .copy(), "cible" serait le MÊME objet que "depart"
    

    cible[0] += dx    # x de la cible = x de départ + dx
    cible[1] += dy    # y de la cible = y de départ + dy
    cible[2] += dz    # z de la cible = z de départ + dz
    # cible[3], [4], [5] (rx, ry, rz) ne changent pas -> l'outil garde la même orientation

    print(f"-> dx={dx} dy={dy} dz={dz}")   # Affiche le décalage demandé (f-string = texte avec variables)

    ctrl.moveL(cible, VITESSE, ACCEL)
    # moveL = mouvement LINÉAIRE : le TCP va en LIGNE DROITE jusqu'à "cible"
    # (le robot calcule lui-même les angles des articulations).
    # Par défaut, l'appel est BLOQUANT : Python attend que le robot soit arrivé
    # avant de passer à la ligne suivante.
    # (À comparer avec moveJ, qui bouge les articulations directement : trajectoire courbe.)


# --- Séquence de mouvements ------------------------------------------------
# Rappel : chaque décalage est mesuré depuis le point de DÉPART, pas depuis la position précédente.
try:                              # "try" : si une erreur survient, le bloc "finally" s'exécute quand même
    deplacer(dz=0.05)     # monte de 5 cm
    deplacer(dx=0.05)     # avance de 5 cm en X (reste en hauteur)
    deplacer(dy=0.05)     # décale de 5 cm en Y (garde X)
    deplacer(dx=-0.05)    # recule de 5 cm en X
    deplacer(dy=-0.05)    # revient de 5 cm en Y -> au-dessus du départ
    deplacer(dz=-0.05)    # redescend au départ
    print("Terminé.")
finally:
    ctrl.stopScript()
    # Arrête le programme URScript lancé par RTDEControlInterface sur le robot.
    # Placé dans "finally" pour être exécuté même en cas d'erreur ou de Ctrl+C,
    # afin de ne pas laisser le robot avec un script de contrôle actif.