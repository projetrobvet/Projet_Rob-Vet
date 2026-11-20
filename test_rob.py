"""
Mouvements simples pour UR3 avec ur_rtde.

Usage :
    python mouvements_simples.py 192.168.1.50
"""
import sys
import rtde_control
import rtde_receive

ip = sys.argv[1]
VITESSE = 0.05   # m/s (lent)
ACCEL = 0.3      # m/s²

recv = rtde_receive.RTDEReceiveInterface(ip)
ctrl = rtde_control.RTDEControlInterface(ip)

depart = recv.getActualTCPPose()   # [x, y, z, rx, ry, rz]
print("Départ :", [round(v, 3) for v in depart])

def deplacer(dx=0, dy=0, dz=0):
    """Déplace l'outil de dx, dy, dz mètres par rapport au départ (orientation inchangée)."""
    cible = depart.copy()
    cible[0] += dx
    cible[1] += dy
    cible[2] += dz
    print(f"-> dx={dx} dy={dy} dz={dz}")
    ctrl.moveL(cible, VITESSE, ACCEL)

try:
    deplacer(dz=0.05)            # monte de 5 cm
    deplacer(dx=0.05, dz=0.05)   # avance de 5 cm en X
    deplacer(dy=0.05, dz=0.05)   # décale de 5 cm en Y
    deplacer(dz=0.05)            # revient au-dessus du départ
    deplacer()                   # redescend au point de départ
    print("Terminé.")
finally:
    ctrl.stopScript()