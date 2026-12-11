from rtde_control import RTDEControlInterface
from rtde_receive import RTDEReceiveInterface

IP = "192.168.1.102"
rr = RTDEReceiveInterface(IP)
rc = RTDEControlInterface(IP)
try:
    depart = rr.getActualTCPPose()
    haut = list(depart)
    haut[2] += 0.02                 # 2 cm selon l'axe z de la base
    rc.moveL(haut, 0.02, 0.1)       # vitesse 2 cm/s, accélération 0,1 m/s²
    rc.moveL(depart, 0.02, 0.1)
finally:
    rc.stopScript()
    rc.disconnect()