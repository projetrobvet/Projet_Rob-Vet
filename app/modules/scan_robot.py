"""Scan de la vertèbre avec l'UR5 : balayage autour d'un pivot, une vue L515 à chaque arrêt."""
import json
import os
import time
import warnings

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation as R

# Position de la caméra dans le repère du TCP.
# HYPOTHÈSE : 5 cm selon l'axe y de l'outil, axes caméra parallèles à ceux de l'outil.
# À remplacer par la calibration main-œil dès qu'elle sera faite.
T_TCP_CAM = np.eye(4)
T_TCP_CAM[:3, 3] = [0.0, 0.05, 0.0]


def pose_vers_matrice(pose):
    """Pose UR [x, y, z, rx, ry, rz] (m, vecteur rotation) -> matrice 4x4."""
    pose = np.asarray(pose, dtype=float)
    T = np.eye(4)
    T[:3, :3] = R.from_rotvec(pose[3:6]).as_matrix()
    T[:3, 3] = pose[:3]
    return T


def matrice_vers_pose(T):
    """Matrice 4x4 -> pose UR."""
    return [float(v) for v in (*T[:3, 3], *R.from_matrix(T[:3, :3]).as_rotvec())]


def trajectoire_balayage(depart, rayon=0.30, angle_deg=15.0, n=8):
    """Même géométrie que balayage_25cm.script : l'outil pivote autour d'un point
    placé `rayon` devant lui (balayage vertical puis horizontal).
    Retourne ([(pose, capturer), ...], centre du pivot dans le repère base)."""
    T0 = pose_vers_matrice(depart)
    centre = T0[:3, 3] + T0[:3, 2] * rayon
    vx, vy = T0[0, 2], T0[1, 2]
    nh = np.hypot(vx, vy)
    horizontal = np.array([vy / nh, -vx / nh, 0.0]) if nh > 1e-6 else np.array([1.0, 0.0, 0.0])
    vertical = np.array([0.0, 0.0, 1.0])

    def pivoter(axe, a):
        Rm = R.from_rotvec(axe * a).as_matrix()
        T = np.eye(4)
        T[:3, :3] = Rm
        T[:3, 3] = centre - Rm @ centre
        return matrice_vers_pose(T @ T0)

    angles = np.radians(angle_deg) * np.linspace(-1, 1, n + 1)
    trajet = [(pivoter(horizontal, a), True) for a in angles]
    trajet.append((list(map(float, depart)), False))
    trajet += [(pivoter(vertical, a), abs(a) > 1e-9) for a in angles]
    trajet.append((list(map(float, depart)), False))
    return trajet, centre


class CameraL515:
    """Intel RealSense L515 : profondeur 1024x768, couleur alignée sur la profondeur."""

    def __init__(self):
        import pyrealsense2 as rs
        self.pipe = rs.pipeline()
        cfg = rs.config()
        cfg.enable_stream(rs.stream.depth, 1024, 768, rs.format.z16, 30)
        cfg.enable_stream(rs.stream.color, 1280, 720, rs.format.rgb8, 30)
        profil = self.pipe.start(cfg)
        capteur = profil.get_device().first_depth_sensor()
        self.echelle = capteur.get_depth_scale()
        try:                                    # preset « portée courte » : mesure dès 25 cm environ
            capteur.set_option(rs.option.visual_preset,
                               float(int(rs.l500_visual_preset.short_range)))
        except Exception:
            pass
        self.align = rs.align(rs.stream.depth)
        for _ in range(30):                       # chauffe, auto-exposition
            self.pipe.wait_for_frames()

    def capturer(self, n=5):
        """Médiane de n images de profondeur (robot immobile)."""
        piles = []
        for _ in range(n):
            cadres = self.align.process(self.pipe.wait_for_frames())
            piles.append(np.asanyarray(cadres.get_depth_frame().get_data()).astype(np.float32))
        couleur = np.asanyarray(cadres.get_color_frame().get_data()).copy()
        i = cadres.get_depth_frame().profile.as_video_stream_profile().intrinsics
        pile = np.stack(piles)
        pile[pile == 0] = np.nan                   # 0 = mesure absente
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            mediane = np.nanmedian(pile, axis=0)
        profondeur = np.nan_to_num(mediane).astype(np.uint16)
        return profondeur, couleur, np.array([i.fx, i.fy, i.ppx, i.ppy])

    def fermer(self):
        self.pipe.stop()


def scanner(ip, dossier_sortie, rayon=0.30, angle_deg=15.0, n=8,
            vitesse=0.05, acceleration=0.3, progression=None, doit_arreter=None):
    """Balaye autour du point visé, s'arrête à chaque pose et enregistre
    profondeur + couleur + pose réelle du TCP dans `dossier_sortie`."""
    from rtde_control import RTDEControlInterface
    from rtde_receive import RTDEReceiveInterface

    doit_arreter = doit_arreter or (lambda: False)
    rr = RTDEReceiveInterface(ip)
    rc = RTDEControlInterface(ip)
    camera = None
    try:
        depart = rr.getActualTCPPose()
        trajet, centre = trajectoire_balayage(depart, rayon, angle_deg, n)
        if hasattr(rc, "isPoseWithinSafetyLimits"):
            for pose, _ in trajet:
                if not rc.isPoseWithinSafetyLimits(pose):
                    raise ValueError(
                        "Un point du balayage sort des limites de sécurité : "
                        "réduisez l'angle ou le rayon, ou changez la pose de départ."
                    )
        camera = CameraL515()
        os.makedirs(dossier_sortie, exist_ok=True)
        total = sum(1 for _, capturer in trajet if capturer)
        k = 0
        for pose, capturer in trajet:
            if doit_arreter():
                rc.stopL(2.0)
                raise RuntimeError("Scan interrompu")
            rc.moveL(pose, vitesse, acceleration)
            if not capturer:
                continue
            time.sleep(0.4)                        # vibrations amorties
            pose_reelle = rr.getActualTCPPose()
            profondeur, couleur, intr = camera.capturer()
            nom = os.path.join(dossier_sortie, f"vue_{k:03d}")
            np.savez_compressed(nom + ".npz", profondeur=profondeur, couleur=couleur,
                                intr=intr, echelle=camera.echelle, pose=pose_reelle,
                                horodatage=time.time())
            Image.fromarray(couleur).save(nom + ".png")
            k += 1
            if progression:
                progression(100 * k // total, f"Vue {k}/{total}")
        with open(os.path.join(dossier_sortie, "session.json"), "w") as f:
            json.dump({"centre_pivot": centre.tolist(), "depart": list(depart),
                       "rayon": rayon, "angle_deg": angle_deg, "n": n, "vues": k}, f, indent=2)
    finally:
        if camera is not None:
            camera.fermer()
        rc.stopScript()
        rc.disconnect()
        rr.disconnect()