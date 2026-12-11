from rtde_receive import RTDEReceiveInterface

IP = "192.168.1.102"   # adresse du robot
rr = RTDEReceiveInterface(IP)
print("Pose TCP (m, rad)  :", [round(v, 4) for v in rr.getActualTCPPose()])
print("Articulations (rad):", [round(v, 3) for v in rr.getActualQ()])