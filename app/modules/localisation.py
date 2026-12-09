"""Fusion des vues dans le repère du robot, recalage ICP et approche de la zone."""
import glob
import json
import os
import time

import numpy as np
import pyvista as pv

from app.modules.scan_robot import T_TCP_CAM, matrice_vers_pose, pose_vers_matrice


def nuage_robot(dossier, t_tcp_cam=T_TCP_CAM, zmin=0.25, zmax=0.60, pas=2,
                rayon_crop=0.12, flottants_mm=10.0, retirer_plan=False):
    """Fusionne les vues dans le repère base : p_base = T_base_tcp · T_tcp_cam · p_cam.
    Retourne (nuage Open3D en m, position moyenne de la caméra)."""
    import open3d as o3d
    with open(os.path.join(dossier, "session.json")) as f:
        centre = np.array(json.load(f)["centre_pivot"])
    morceaux, positions = [], []
    for fichier in sorted(glob.glob(os.path.join(dossier, "vue_*.npz"))):
        d = np.load(fichier)
        z = d["profondeur"].astype(np.float32) * float(d["echelle"])
        fx, fy, cx, cy = d["intr"]
        valide = (z > zmin) & (z < zmax)
        for axe in (0, 1):                         # pixels volants : saut de profondeur
            for decalage in (1, -1):
                valide &= np.abs(z - np.roll(z, decalage, axis=axe)) < flottants_mm * 1e-3
        lignes, colonnes = np.mgrid[0:z.shape[0]:pas, 0:z.shape[1]:pas]
        zz, ok = z[::pas, ::pas], valide[::pas, ::pas]
        P = np.stack([(colonnes - cx) * zz / fx, (lignes - cy) * zz / fy, zz], axis=-1)[ok]
        T = pose_vers_matrice(d["pose"]) @ t_tcp_cam
        morceaux.append(P @ T[:3, :3].T + T[:3, 3])
        positions.append(T[:3, 3])
    if not morceaux:
        raise ValueError(f"Aucune vue vue_*.npz dans {dossier}")
    P = np.vstack(morceaux)
    P = P[np.linalg.norm(P - centre, axis=1) < rayon_crop]   # sphère autour du point visé
    if len(P) < 1000:
        raise ValueError("Trop peu de points autour du point visé : vérifiez le scan.")
    nuage = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(P))
    nuage = nuage.voxel_down_sample(0.001)
    nuage, _ = nuage.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
    if retirer_plan:                               # retire la table si elle est dans la sphère
        _, indices = nuage.segment_plane(0.002, 3, 500)
        nuage = nuage.select_by_index(indices, invert=True)
    return nuage, np.mean(positions, axis=0)


def localiser(dossier_scan, chemin_modele, voxel_mm=2.0, n_starts=30,
              t_tcp_cam=T_TCP_CAM, progression=None):
    """ICP du scan (repère base) sur le modèle (repère modèle, mm).
    Retourne un dict avec T = T_base←modèle (m) et les métriques."""
    from app.modules.icp import maillage_open3d, register
    if progression:
        progression(0, "Fusion des vues...")
    scan, pos_cam = nuage_robot(dossier_scan, t_tcp_cam)
    modele = pv.read(chemin_modele).triangulate()
    triangles = modele.faces.reshape(-1, 4)[:, 1:]
    echantillon = maillage_open3d(modele.points, triangles).sample_points_poisson_disk(60000)
    T, m = register(
        scan, echantillon, voxel_mm * 1e-3, n_starts=n_starts, compute_backend="cpu",
        progression=lambda k: progression(int(100 * k / n_starts),
                                          f"ICP — départ {k}/{n_starts}") if progression else None,
    )
    resultat = {"T": np.asarray(T).tolist(), "pos_cam": pos_cam.tolist(),
                "fitness": float(m["fitness"]), "rmse_mm": float(m["rmse_mm"]),
                "p95_mm": float(m["p95_mm"]), "n_points": len(scan.points)}
    with open(os.path.join(dossier_scan, "localisation.json"), "w") as f:
        json.dump(resultat, f, indent=2)
    return resultat


def pose_approche(chemin_zone, localisation, pose_actuelle, distance):
    """Pose du TCP à `distance` (m) au-dessus du centre de la zone, outil face à la surface."""
    T = np.array(localisation["T"])
    zone = pv.read(chemin_zone).triangulate().compute_normals(cell_normals=True, point_normals=False)
    centres = zone.cell_centers().points                       # mm, repère modèle
    aires = zone.compute_cell_sizes(length=False, volume=False)["Area"]
    normales = zone.cell_data["Normals"]
    barycentre = (centres * aires[:, None]).sum(axis=0) / aires.sum()
    cible = centres[np.argmin(np.linalg.norm(centres - barycentre, axis=1))]   # point sur la surface
    voisins = np.linalg.norm(centres - cible, axis=1) < 5.0
    n = (normales[voisins] * aires[voisins, None]).sum(axis=0)
    n /= np.linalg.norm(n)

    p_base = T[:3, :3] @ (cible * 1e-3) + T[:3, 3]
    n_base = T[:3, :3] @ n
    if n_base @ (np.array(localisation["pos_cam"]) - p_base) < 0:
        n_base = -n_base                                       # normale tournée vers la caméra
    z = -n_base                                                # l'outil pointe vers l'os
    Ta = pose_vers_matrice(pose_actuelle)
    angle = np.degrees(np.arccos(np.clip(Ta[:3, 2] @ z, -1.0, 1.0)))
    if angle > 60:
        raise ValueError(f"L'outil devrait tourner de {angle:.0f}° : replacez le robot face à la zone.")
    x = Ta[:3, 0] - (Ta[:3, 0] @ z) * z                        # garde l'axe x le plus proche
    x /= np.linalg.norm(x)
    Tc = np.eye(4)
    Tc[:3, :3] = np.column_stack([x, np.cross(z, x), z])
    Tc[:3, 3] = p_base + n_base * distance
    return matrice_vers_pose(Tc), p_base


def approcher(ip, chemin_zone, localisation, distance, vitesse=0.02,
              acceleration=0.1, doit_arreter=None):
    """Déplace le TCP lentement à `distance` de la zone, arrêt possible à tout moment."""
    from rtde_control import RTDEControlInterface
    from rtde_receive import RTDEReceiveInterface

    doit_arreter = doit_arreter or (lambda: False)
    rr = RTDEReceiveInterface(ip)
    rc = RTDEControlInterface(ip)
    try:
        cible, _ = pose_approche(chemin_zone, localisation, rr.getActualTCPPose(), distance)
        if hasattr(rc, "isPoseWithinSafetyLimits") and not rc.isPoseWithinSafetyLimits(cible):
            raise ValueError("La pose d'approche est hors des limites de sécurité du robot.")
        rc.moveL(cible, vitesse, acceleration, True)           # asynchrone : on garde la main
        debut = time.time()
        while time.time() - debut < 120:
            if doit_arreter():
                rc.stopL(2.0)
                raise RuntimeError("Approche interrompue")
            ecart = np.linalg.norm(np.array(rr.getActualTCPPose()[:3]) - np.array(cible[:3]))
            if ecart < 5e-4 and np.linalg.norm(rr.getActualTCPSpeed()[:3]) < 1e-3:
                break
            time.sleep(0.02)
        else:
            raise TimeoutError("Le robot n'a pas atteint la pose cible.")
        return cible
    finally:
        rc.stopScript()
        rc.disconnect()
        rr.disconnect()