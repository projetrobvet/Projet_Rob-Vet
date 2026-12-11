"""Interface autonome de scan 3D multi-vues pour Intel RealSense L515 (monté sur UR5).

Optimisé pour les petits objets détaillés à angles vifs (3-6 cm) :
- Aide visuelle temps réel (code couleur de distance optimale 27-38 cm, stabilité, auto-Z)
- Vidéo .bag complète en cache disque temporaire : navigation image par image,
  saut à une image/un temps,
  frise temporelle avec courbe de mouvement, ROI clés interpolées, extraction automatique
- Rejet des flying pixels sur les arêtes vives + médiane temporelle optionnelle
- Détection du plan de table sur la bordure de la ROI (préserve les faces planes de l'objet)
- Recalage multi-vues (ICP point-à-plan filtré par normales + GICP + Pose Graph + consensus)
- Recalage ICP du résultat fusionné sur le modèle 3D (CAD) de l'objet, avec diagnostics

Dépendances : numpy, scipy, opencv-python, open3d, pyrealsense2 (torch optionnel).
"""

import base64
import bisect
import os
import tempfile
import threading
import time
import tkinter as tk
import warnings
from collections import deque
from tkinter import filedialog, messagebox, ttk

import cv2
import numpy as np
import open3d as o3d
from scipy.spatial import cKDTree

try:
    import pyrealsense2 as rs
except ImportError:
    rs = None

try:
    import torch
except ImportError:
    torch = None


# ==============================================================================
# MOTEUR 3D : FILTRAGE D'ARÊTES, ISOLATION TABLE, FUSION ET RECALAGE SUR CAD
# ==============================================================================


def gpu_disponible():
    if torch is None:
        return False, "PyTorch absent (mode CPU actif)"
    try:
        if torch.cuda.is_available():
            return True, f"GPU CUDA : {torch.cuda.get_device_name(0)}"
    except RuntimeError:
        pass
    return False, "CUDA indisponible (mode CPU actif)"


def _clamp_roi(roi_xyxy, w, h):
    x1, y1, x2, y2 = roi_xyxy
    return max(0, min(x1, x2)), max(0, min(y1, y2)), min(w, max(x1, x2)), min(h, max(y1, y2))


def mesurer_mouvement_frames(depth_frames, roi_xyxy):
    if len(depth_frames) < 2:
        return 0.0
    h, w = depth_frames[-1].shape
    x1, y1, x2, y2 = _clamp_roi(roi_xyxy, w, h)

    mouvements = []
    for precedent, courant in zip(depth_frames, depth_frames[1:]):
        ancien = precedent[y1:y2, x1:x2]
        nouveau = courant[y1:y2, x1:x2]
        valides = (
            (ancien > 0.0)
            & (nouveau > 0.0)
            & np.isfinite(ancien)
            & np.isfinite(nouveau)
        )
        if int(valides.sum()) > 20:
            mouvements.append(float(np.median(np.abs(nouveau[valides] - ancien[valides])) * 1e3))
    return max(mouvements, default=0.0)


def selectionner_frames_stables(depth_frames, roi_xyxy, seuil_mm=2.2):
    mouvement_mm = mesurer_mouvement_frames(depth_frames, roi_xyxy)
    if len(depth_frames) >= 3 and mouvement_mm <= seuil_mm:
        return depth_frames, mouvement_mm
    return [depth_frames[-1]], mouvement_mm


def filtrer_profondeur_l515(depth_frames, roi_xyxy, rejeter_bords=True):
    """Médiane temporelle + rejet des sauts de profondeur (flying pixels sur arêtes vives)."""
    if not depth_frames:
        raise RuntimeError("Aucune trame de profondeur disponible.")

    h, w = depth_frames[-1].shape
    x1, y1, x2, y2 = _clamp_roi(roi_xyxy, w, h)

    crops = []
    for d in depth_frames:
        sub = d[y1:y2, x1:x2].astype(np.float32).copy()
        sub[sub <= 0.0] = np.nan
        crops.append(sub)

    bouge_mm = mesurer_mouvement_frames(depth_frames, roi_xyxy)

    stack = np.stack(crops, axis=0)
    valid_counts = np.sum(np.isfinite(stack), axis=0)
    min_valid = max(1, len(crops) // 2)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        med = np.nanmedian(stack, axis=0)

    invalides = (valid_counts < min_valid) | (~np.isfinite(med))
    med[invalides] = 0.0

    # Filtrage bilatéral léger (sigma 4 mm) : réduit le bruit de surface sans arrondir les angles
    if np.any(~invalides):
        filled = med.copy()
        filled[invalides] = float(np.median(med[~invalides]))
        filtered = cv2.bilateralFilter(filled, d=5, sigmaColor=0.004, sigmaSpace=4.0)
        filtered[invalides] = 0.0
        med = filtered

    # Rejet des flying pixels LiDAR aux discontinuités d'arêtes (> 3,5 mm entre pixels voisins).
    # Les voisins invalides (0) comptent aussi comme discontinuité : on érode ainsi d'un pixel
    # le contour des zones sans mesure, là où le L515 est le moins fiable.
    if rejeter_bords and med.shape[0] > 4 and med.shape[1] > 4:
        valid_mask = med > 0.0
        padded = np.pad(med, 1, mode="edge")
        d_up = np.abs(med - padded[:-2, 1:-1])
        d_dn = np.abs(med - padded[2:, 1:-1])
        d_lt = np.abs(med - padded[1:-1, :-2])
        d_rt = np.abs(med - padded[1:-1, 2:])
        saut_max = np.maximum(np.maximum(d_up, d_dn), np.maximum(d_lt, d_rt))
        bords = valid_mask & (saut_max > 0.0035)
        med[bords] = 0.0

    out = np.zeros((h, w), dtype=np.float32)
    out[y1:y2, x1:x2] = med
    return out, bouge_mm


def extraire_nuage_roi(depth_m, color_bgr, intrinsics, roi_xyxy, z_min_m, z_max_m):
    """Projette la ROI 2D/Z en nuage Open3D en marquant les pixels de bordure (table)."""
    if color_bgr.shape[:2] != depth_m.shape:
        raise ValueError("Les flux couleur et profondeur ne sont pas alignés sur la même grille.")

    h, w = depth_m.shape
    x1, y1, x2, y2 = _clamp_roi(roi_xyxy, w, h)

    if (x2 - x1) < 12 or (y2 - y1) < 12:
        raise ValueError("La zone ROI sélectionnée est trop petite.")

    sub_depth = depth_m[y1:y2, x1:x2]
    sub_rgb = cv2.cvtColor(color_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
    vv, uu = np.mgrid[y1:y2, x1:x2]

    # Masque de bordure de la ROI (anneau périphérique de 16 % où se trouve la table)
    rh, rw = sub_depth.shape
    mx = max(4, int(rw * 0.16))
    my = max(4, int(rh * 0.16))
    border_2d = np.ones((rh, rw), dtype=bool)
    border_2d[my : rh - my, mx : rw - mx] = False

    valid = (sub_depth >= z_min_m) & (sub_depth <= z_max_m) & np.isfinite(sub_depth)
    if int(valid.sum()) < 80:
        raise ValueError("Trop peu de points valides dans la ROI et la plage Z.")

    z = sub_depth[valid].astype(np.float64)
    x = (uu[valid] - intrinsics["ppx"]) * z / intrinsics["fx"]
    y = (vv[valid] - intrinsics["ppy"]) * z / intrinsics["fy"]
    is_border = border_2d[valid]

    pcd = o3d.geometry.PointCloud()
    pcd.points = o3d.utility.Vector3dVector(np.column_stack((x, y, z)))
    pcd.colors = o3d.utility.Vector3dVector(sub_rgb[valid].astype(np.float64) / 255.0)
    return pcd, is_border


def isoler_objet_capture(
    pcd,
    is_border=None,
    supprimer_table=True,
    hauteur_coupe_mm=2.0,
    garder_objet_central=True,
    rayon_cluster_mm=6.0,
    min_points=40,
):
    """Détecte le plan de table sur le pourtour de la ROI et extrait l'objet intact."""
    cloud = o3d.geometry.PointCloud(pcd)
    pts_all = np.asarray(cloud.points)
    if len(pts_all) < min_points:
        raise ValueError("Nuage initial trop petit.")

    if supprimer_table and len(pts_all) >= 80:
        # Ajuste le plan sur la bordure de la ROI pour ne jamais couper une face plane de l'objet
        plan_trouve = False
        if is_border is not None and int(np.sum(is_border)) >= 40:
            border_cloud = cloud.select_by_index(np.flatnonzero(is_border))
            plane_model, inliers_b = border_cloud.segment_plane(
                distance_threshold=0.0018, ransac_n=3, num_iterations=1200
            )
            # Le plan doit expliquer une part significative de la bordure, sinon l'objet
            # déborde sur l'anneau et on risquerait d'ajuster une de ses faces.
            if len(inliers_b) >= 25 and len(inliers_b) >= 0.35 * len(border_cloud.points):
                plan_trouve = True

        if not plan_trouve:
            plane_model, inliers_all = cloud.segment_plane(
                distance_threshold=0.0018, ransac_n=3, num_iterations=1500
            )
            plan_trouve = len(inliers_all) > 0

        if plan_trouve:
            a, b, c, d = plane_model
            normal = np.array([a, b, c], dtype=np.float64)
            norm_len = np.linalg.norm(normal)
            if norm_len > 1e-8:
                normal /= norm_len
                d /= norm_len
                # Oriente la normale du plateau vers la caméra [0, 0, 0]
                if np.dot(normal, -pts_all.mean(axis=0)) < 0:
                    normal = -normal
                    d = -d

                signed_dist = pts_all @ normal + d
                au_dessus = np.flatnonzero(signed_dist > (hauteur_coupe_mm * 1e-3))
                if len(au_dessus) < min_points:
                    raise ValueError(
                        "Aucun point au-dessus de la table. "
                        "Baissez la hauteur de coupe ou élargissez légèrement la ROI."
                    )
                cloud = cloud.select_by_index(au_dessus)

    cloud, _ = cloud.remove_statistical_outlier(nb_neighbors=16, std_ratio=1.8)
    if len(cloud.points) < min_points:
        raise ValueError("Trop peu de points restants après nettoyage.")

    labels = np.asarray(
        cloud.cluster_dbscan(
            eps=rayon_cluster_mm * 1e-3,
            min_points=min_points,
            print_progress=False,
        )
    )
    valides = labels[labels >= 0]
    if len(valides) == 0:
        raise ValueError("Impossible d'isoler l'objet (augmentez le rayon DBSCAN).")

    if garder_objet_central:
        amas_principal = int(np.bincount(valides).argmax())
        cloud = cloud.select_by_index(np.flatnonzero(labels == amas_principal))
    else:
        cloud = cloud.select_by_index(np.flatnonzero(labels >= 0))

    if len(cloud.points) < min_points:
        raise ValueError("L'objet isolé contient trop peu de points.")

    # Normales fines orientées vers le capteur [0, 0, 0]
    cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=0.0025, max_nn=30))
    cloud.orient_normals_towards_camera_location(np.array([0.0, 0.0, 0.0]))
    return cloud


def extraire_objet_depuis_frames(
    depth_frames,
    color_bgr,
    intrinsics,
    roi_xyxy,
    z_min_m,
    z_max_m,
    rejeter_bords=True,
    supprimer_table=True,
    hauteur_coupe_mm=2.0,
    garder_objet_central=True,
    rayon_cluster_mm=6.0,
):
    depth_clean, bouge_mm = filtrer_profondeur_l515(
        depth_frames, roi_xyxy, rejeter_bords=rejeter_bords
    )
    nuage_roi, is_border = extraire_nuage_roi(
        depth_clean, color_bgr, intrinsics, roi_xyxy, z_min_m, z_max_m
    )
    objet = isoler_objet_capture(
        nuage_roi,
        is_border=is_border,
        supprimer_table=supprimer_table,
        hauteur_coupe_mm=hauteur_coupe_mm,
        garder_objet_central=garder_objet_central,
        rayon_cluster_mm=rayon_cluster_mm,
    )
    return objet, bouge_mm


def convertir_couleur_bgr(color_frame):
    """Convertit n'importe quelle trame couleur RealSense en image BGR 8 bits (h, w, 3).

    La forme renvoyée par get_data() dépend du format (YUYV -> 2 canaux, RGBA -> 4, image aplatie,
    MJPEG compressé, niveaux de gris...). On se fie donc à la taille réelle du flux, pas seulement
    au nom du format, pour ne jamais passer à OpenCV un nombre de canaux inattendu.
    """
    fmt = color_frame.get_profile().format()
    video = color_frame.get_profile().as_video_stream_profile()
    w, h = video.width(), video.height()
    brut = np.asanyarray(color_frame.get_data())

    if fmt == rs.format.mjpeg:
        image = cv2.imdecode(brut.reshape(-1), cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError("Trame couleur MJPEG illisible.")
        return image

    if brut.dtype == np.uint16:  # y16 / raw16 : on ramène sur 8 bits
        brut = (brut >> 8).astype(np.uint8)

    # Remet l'image à la forme (h, w, canaux) d'après le nombre d'octets réel
    nb_canaux = brut.size // max(h * w, 1)
    if brut.size != h * w * nb_canaux or nb_canaux not in (1, 2, 3, 4):
        raise RuntimeError(
            f"Format couleur non pris en charge : {fmt}, forme {brut.shape}, flux {w}x{h}."
        )
    image = brut.reshape(h, w) if nb_canaux == 1 else brut.reshape(h, w, nb_canaux)

    if nb_canaux == 1:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if nb_canaux == 2:
        code = cv2.COLOR_YUV2BGR_UYVY if fmt == rs.format.uyvy else cv2.COLOR_YUV2BGR_YUY2
        return cv2.cvtColor(image, code)
    if nb_canaux == 3:
        if fmt == rs.format.rgb8:
            return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        return image.copy()
    return cv2.cvtColor(image, cv2.COLOR_RGBA2BGR if fmt == rs.format.rgba8 else cv2.COLOR_BGRA2BGR)


# ------------------------------------------------------------------------------
# Outils ICP vectorisés (scipy.cKDTree) — ~50 à 100x plus rapides que des boucles Python
# ------------------------------------------------------------------------------


def _unit(n):
    n = np.asarray(n, dtype=np.float64)
    norme = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.maximum(norme, 1e-12)


def _appariements_normales(pts_s, nrm_s, tree, nrm_t, seuil, cos_min):
    """Plus proche voisin cible pour chaque point source, filtré par distance ET par normales."""
    d, idx = tree.query(pts_s, k=1, distance_upper_bound=seuil)
    ok = np.isfinite(d)
    src_ok = np.flatnonzero(ok)
    tgt_ok = idx[ok]
    cos = np.einsum("ij,ij->i", nrm_s[src_ok], nrm_t[tgt_ok])
    bon = cos >= cos_min
    return src_ok[bon], tgt_ok[bon], d[ok][bon]


def _angle_deg(T):
    c = (np.trace(T[:3, :3]) - 1.0) / 2.0
    return float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))


def _evaluer_avec_normales(source_down, target_down, threshold, transform, cos_min=0.76):
    """Évalue un alignement en imposant la cohérence des normales (évite les retournements)."""
    pts_s0 = np.asarray(source_down.points)
    pts_t = np.asarray(target_down.points)
    if len(pts_s0) == 0 or len(pts_t) == 0:
        return 0.0, 1e9

    R, t = transform[:3, :3], transform[:3, 3]
    pts_s = pts_s0 @ R.T + t
    nrm_s = _unit(np.asarray(source_down.normals)) @ R.T
    nrm_t = _unit(np.asarray(target_down.normals))
    tree = cKDTree(pts_t)
    _, _, d = _appariements_normales(pts_s, nrm_s, tree, nrm_t, threshold, cos_min)

    fitness = len(d) / max(len(pts_s), 1)
    rmse = float(np.sqrt(np.mean(d**2))) if len(d) else 1e9
    return fitness, rmse


def _evaluer_reciproque(source, target, threshold, transform):
    """Évite de valider un alignement qui ne couvre qu'une petite partie d'une des vues."""
    fitness_st, rmse_st = _evaluer_avec_normales(source, target, threshold, transform)
    fitness_ts, rmse_ts = _evaluer_avec_normales(
        target, source, threshold, np.linalg.inv(transform)
    )
    correspondances = min(
        round(fitness_st * len(source.points)),
        round(fitness_ts * len(target.points)),
    )
    return min(fitness_st, fitness_ts), max(rmse_st, rmse_ts), correspondances


def _alignement_fiable(metrics, source, target, fitness_min, voxel_mm):
    points_min = min(len(source.points), len(target.points))
    correspondances_min = max(8, int(np.ceil(points_min * 0.08)))
    return (
        metrics["fitness"] >= fitness_min
        and metrics["correspondances"] >= correspondances_min
        and metrics["rmse_mm"] <= voxel_mm * 1.6
    )


def _icp_normales_filtrees(source, target, threshold, init_T, max_iter=50, cos_min=0.80):
    """ICP point-à-plan robuste (Tukey) filtrant les paires dont les normales divergent.

    La rotation incrémentale est linéarisée autour du barycentre des paires (meilleur
    conditionnement que autour de l'origine caméra, située à ~30 cm de l'objet).
    """
    T = np.array(init_T, dtype=np.float64)
    pts_s0 = np.asarray(source.points)
    nrm_s0 = _unit(np.asarray(source.normals))
    pts_t = np.asarray(target.points)
    nrm_t = _unit(np.asarray(target.normals))
    if len(pts_s0) < 12 or len(pts_t) < 12:
        return T
    tree = cKDTree(pts_t)

    for _ in range(max_iter):
        R = T[:3, :3]
        t = T[:3, 3]
        pts_s = pts_s0 @ R.T + t
        nrm_s = nrm_s0 @ R.T

        si, ti, _d = _appariements_normales(pts_s, nrm_s, tree, nrm_t, threshold, cos_min)
        if len(si) < 12:
            break

        P = pts_s[si]
        N = nrm_t[ti]
        r = np.einsum("ij,ij->i", P - pts_t[ti], N)

        # Pondération robuste de Tukey
        u = r / max(threshold, 1e-9)
        w = np.where(np.abs(u) < 1.0, (1.0 - u * u) ** 2, 0.0)
        if np.sum(w > 1e-6) < 12:
            break

        c = P.mean(axis=0)
        J = np.hstack((np.cross(P - c, N), N))
        Jw = J * np.sqrt(w)[:, None]
        H = Jw.T @ Jw
        H += np.eye(6) * (1e-9 * np.trace(H) / 6.0 + 1e-12)
        b = -(J.T @ (w * r))
        dx = np.linalg.solve(H, b)

        Rd = o3d.geometry.get_rotation_matrix_from_axis_angle(dx[:3])
        delta = np.eye(4)
        delta[:3, :3] = Rd
        delta[:3, 3] = c - Rd @ c + dx[3:]
        T = delta @ T

        if np.linalg.norm(dx) < 1e-8:
            break

    return T


def diagnostic_contraintes(source, target, T, threshold, cos_min=0.80):
    """Mesure si l'alignement est bien contraint dans les 6 degrés de liberté.

    Un ratio proche de 0 signifie qu'une direction de glissement est libre (surface trop plane,
    cylindrique ou lisse) : l'ICP peut alors converger vers une pose décalée sans que le RMSE
    ne le montre.
    """
    pts_s = np.asarray(source.points) @ T[:3, :3].T + T[:3, 3]
    nrm_s = _unit(np.asarray(source.normals)) @ T[:3, :3].T
    pts_t = np.asarray(target.points)
    nrm_t = _unit(np.asarray(target.normals))
    tree = cKDTree(pts_t)
    si, ti, _ = _appariements_normales(pts_s, nrm_s, tree, nrm_t, threshold, cos_min)
    if len(si) < 12:
        return {"ratio": 0.0, "mode_faible": "indéterminé", "paires": int(len(si))}
    P = pts_s[si]
    N = nrm_t[ti]
    c = P.mean(axis=0)
    L = max(float(np.sqrt(np.mean(np.sum((P - c) ** 2, axis=1)))), 1e-6)
    J = np.hstack((np.cross(P - c, N) / L, N))  # rotation normalisée par le rayon de l'objet
    valeurs, vecteurs = np.linalg.eigh(J.T @ J)
    noms = ["rotation X", "rotation Y", "rotation Z", "translation X", "translation Y", "translation Z"]
    faible = vecteurs[:, 0]
    return {
        "ratio": float(np.sqrt(max(valeurs[0], 0.0) / max(valeurs[-1], 1e-18))),
        "mode_faible": noms[int(np.argmax(np.abs(faible)))],
        "paires": int(len(si)),
    }


# ------------------------------------------------------------------------------
# Recalage de paires et fusion multi-vues
# ------------------------------------------------------------------------------


def _preparer_descripteurs(pcd, voxel):
    down = pcd.voxel_down_sample(voxel)
    down.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2.5, max_nn=30))
    down.orient_normals_towards_camera_location(np.array([0.0, 0.0, 0.0]))
    fpfh = o3d.pipelines.registration.compute_fpfh_feature(
        down, o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 4.5, max_nn=100)
    )
    return down, fpfh


def _initialisation_globale(source_down, target_down, source_fpfh, target_fpfh, voxel):
    """Teste Identité, FGR et RANSAC orienté et retient l'hypothèse géométriquement cohérente."""
    reg = o3d.pipelines.registration
    dist_thresh = voxel * 2.0
    candidats = [np.eye(4)]

    try:
        fgr = reg.registration_fgr_based_on_feature_matching(
            source_down,
            target_down,
            source_fpfh,
            target_fpfh,
            reg.FastGlobalRegistrationOption(maximum_correspondence_distance=dist_thresh),
        )
        candidats.append(fgr.transformation)
    except RuntimeError:
        pass

    try:
        ransac = reg.registration_ransac_based_on_feature_matching(
            source_down,
            target_down,
            source_fpfh,
            target_fpfh,
            mutual_filter=True,
            max_correspondence_distance=dist_thresh,
            estimation_method=reg.TransformationEstimationPointToPoint(False),
            ransac_n=3,
            checkers=[
                reg.CorrespondenceCheckerBasedOnEdgeLength(0.85),
                reg.CorrespondenceCheckerBasedOnDistance(dist_thresh),
                reg.CorrespondenceCheckerBasedOnNormal(np.radians(30.0)),
            ],
            criteria=reg.RANSACConvergenceCriteria(150000, 0.9995),
        )
        candidats.append(ransac.transformation)
    except RuntimeError:
        pass

    meilleur_T = np.eye(4)
    meilleur_score = -1e9
    eval_dist = voxel * 1.8
    for T in candidats:
        fit, rmse, _correspondances = _evaluer_reciproque(source_down, target_down, eval_dist, T)
        score = fit - (rmse / max(eval_dist, 1e-6)) * 0.25
        # Léger biais vers l'identité : entre deux vues séparées de quelques degrés,
        # une hypothèse globale très éloignée est presque toujours un faux positif.
        score -= 0.02 * _angle_deg(T) / 10.0
        if score > meilleur_score:
            meilleur_score = score
            meilleur_T = T
    return meilleur_T


def _version_fine(pcd, voxel, cache):
    cle = (id(pcd), round(voxel * 1e7))
    if cache is not None and cle in cache:
        return cache[cle]
    fin = pcd.voxel_down_sample(voxel)
    fin.normalize_normals()
    if cache is not None:
        cache[cle] = fin
    return fin


def _aligner_paire(source, target, voxel_mm=0.55, use_global_ransac=True, cache=None):
    """Recale finement une paire de vues en préservant les angles vifs."""
    reg = o3d.pipelines.registration
    voxel = voxel_mm * 1e-3

    if use_global_ransac:
        coarse_voxel = voxel * 2.2
        src_c, fpfh_s = _preparer_descripteurs(source, coarse_voxel)
        tgt_c, fpfh_t = _preparer_descripteurs(target, coarse_voxel)
        transform = _initialisation_globale(src_c, tgt_c, fpfh_s, fpfh_t, coarse_voxel)
    else:
        transform = np.eye(4)

    src_fine = _version_fine(source, voxel, cache)
    tgt_fine = _version_fine(target, voxel, cache)

    # 1. Descente multi-échelle point-à-plan avec filtrage strict des normales
    for threshold, iters in ((voxel * 4.0, 35), (voxel * 2.0, 45), (voxel * 1.1, 60)):
        transform = _icp_normales_filtrees(
            src_fine, tgt_fine, threshold, transform, max_iter=iters, cos_min=0.80
        )

    # 2. Affinage final Generalized ICP (verrouille les arêtes et dièdres vifs)
    try:
        gicp = reg.registration_generalized_icp(
            src_fine,
            tgt_fine,
            voxel * 1.4,
            transform,
            reg.TransformationEstimationForGeneralizedICP(),
            reg.ICPConvergenceCriteria(relative_fitness=1e-6, relative_rmse=1e-6, max_iteration=40),
        )
        # Ne garde GICP que s'il améliore ou maintient la cohérence des normales
        fit_after, _ = _evaluer_avec_normales(src_fine, tgt_fine, voxel * 1.6, gicp.transformation)
        fit_before, _ = _evaluer_avec_normales(src_fine, tgt_fine, voxel * 1.6, transform)
        if fit_after >= fit_before * 0.95:
            transform = gicp.transformation
    except RuntimeError:
        pass

    eval_threshold = voxel * 1.6
    fitness, rmse, correspondances = _evaluer_reciproque(src_fine, tgt_fine, eval_threshold, transform)
    info = reg.get_information_matrix_from_point_clouds(src_fine, tgt_fine, eval_threshold, transform)
    return transform, info, {
        "fitness": float(fitness),
        "rmse_mm": float(rmse * 1e3) if rmse < 1.0 else 99.9,
        "correspondances": int(correspondances),
        "rot_deg": _angle_deg(transform),
        "trans_mm": float(np.linalg.norm(transform[:3, 3]) * 1e3),
    }


def fusionner_captures(
    captures,
    voxel_mm=0.55,
    fitness_min=0.30,
    use_global_ransac=False,
    fermeture_boucle=False,
    consensus_global=True,
    colorer_par_vue=False,
    progress_cb=None,
):
    """Assemble toutes les vues via Pose Graph + affinage par consensus global.

    `captures` doit être trié dans l'ordre de parcours de la caméra (vues adjacentes
    qui se recouvrent). Pour de petites rotations (quelques degrés), laisser
    use_global_ransac=False : l'identité est le bon point de départ et FPFH sur un
    petit patch partiel n'apporte que des faux positifs.
    """
    if len(captures) < 2:
        raise ValueError("Au moins 2 captures sont requises pour la fusion.")

    t0 = time.perf_counter()
    reg = o3d.pipelines.registration
    voxel = voxel_mm * 1e-3
    n = len(captures)
    cache = {}

    valides = [0]
    poses_init = {0: np.eye(4)}
    aretes = []
    rapports = [f"Vue 1 : référence ({len(captures[0].points)} pts)"]

    if progress_cb:
        progress_cb(int(70 / n), rapports[-1])

    def fmt(m):
        return (
            f"recouvrement {m['fitness'] * 100:.0f} %, RMSE {m['rmse_mm']:.2f} mm, "
            f"Δ {m['rot_deg']:.1f}° / {m['trans_mm']:.1f} mm"
        )

    for i in range(1, n):
        prev_idx = valides[-1]
        T_prev, info_prev, m_prev = _aligner_paire(
            captures[i], captures[prev_idx], voxel_mm=voxel_mm,
            use_global_ransac=use_global_ransac, cache=cache,
        )

        if _alignement_fiable(m_prev, captures[i], captures[prev_idx], fitness_min, voxel_mm):
            valides.append(i)
            poses_init[i] = poses_init[prev_idx] @ T_prev
            aretes.append((i, prev_idx, T_prev, info_prev, False))
            msg = f"Vue {i + 1} -> Vue {prev_idx + 1} : OK ({fmt(m_prev)})"
            rapports.append(msg)

            # Liens de voisinage élargi (i-2 et i-3) pour rigidifier la chaîne
            for offset in (2, 3):
                if len(valides) > offset:
                    nb_idx = valides[-(offset + 1)]
                    T_nb, info_nb, m_nb = _aligner_paire(
                        captures[i], captures[nb_idx], voxel_mm=voxel_mm,
                        use_global_ransac=use_global_ransac, cache=cache,
                    )
                    if _alignement_fiable(m_nb, captures[i], captures[nb_idx], fitness_min, voxel_mm):
                        aretes.append((i, nb_idx, T_nb, info_nb, True))

            # Fermeture de boucle sur les dernières vues vers le début (utile seulement
            # si la caméra revient réellement vers son point de départ)
            if fermeture_boucle and i >= max(3, n - 2):
                for target_loop in (0, 1):
                    if target_loop in valides and prev_idx != target_loop:
                        T_loop, info_loop, m_loop = _aligner_paire(
                            captures[i], captures[target_loop], voxel_mm=voxel_mm,
                            use_global_ransac=True, cache=cache,
                        )
                        if _alignement_fiable(m_loop, captures[i], captures[target_loop], fitness_min, voxel_mm):
                            aretes.append((i, target_loop, T_loop, info_loop, True))
                            rapports.append(
                                f"  ↳ Fermeture boucle Vue {i + 1} <-> Vue {target_loop + 1} ({fmt(m_loop)})"
                            )
        else:
            meilleur_rattrapage = None
            for candidate_idx in valides:
                if candidate_idx == prev_idx:
                    continue
                T_candidate, info_candidate, metrics_candidate = _aligner_paire(
                    captures[i], captures[candidate_idx], voxel_mm=voxel_mm,
                    use_global_ransac=True, cache=cache,
                )
                if not _alignement_fiable(
                    metrics_candidate, captures[i], captures[candidate_idx], fitness_min, voxel_mm
                ):
                    continue
                score_candidate = (
                    metrics_candidate["fitness"],
                    metrics_candidate["correspondances"],
                    -metrics_candidate["rmse_mm"],
                )
                if meilleur_rattrapage is None or score_candidate > meilleur_rattrapage[0]:
                    meilleur_rattrapage = (
                        score_candidate, candidate_idx, T_candidate, info_candidate, metrics_candidate,
                    )

            if meilleur_rattrapage is not None:
                _score, target_idx, T_best, info_best, m_best = meilleur_rattrapage
                valides.append(i)
                poses_init[i] = poses_init[target_idx] @ T_best
                aretes.append((i, target_idx, T_best, info_best, False))
                msg = f"Vue {i + 1} -> Vue {target_idx + 1} (rattrapage) : OK ({fmt(m_best)})"
                rapports.append(msg)
            else:
                msg = (
                    f"Vue {i + 1} : ignorée (meilleur recouvrement "
                    f"{m_prev['fitness'] * 100:.0f} %, seuil {fitness_min * 100:.0f} % "
                    f"ou trop peu de correspondances)"
                )
                rapports.append(msg)

        if progress_cb:
            progress_cb(int(70 * (i + 1) / n), msg)

    if len(valides) < 2:
        raise RuntimeError(
            "Moins de 2 captures alignées. Rapprochez les images choisies (recouvrement > 60 %)."
        )

    remap = {orig_idx: new_idx for new_idx, orig_idx in enumerate(valides)}
    pose_graph = reg.PoseGraph()
    for orig_idx in valides:
        pose_graph.nodes.append(reg.PoseGraphNode(poses_init[orig_idx]))
    for s_orig, t_orig, T_st, info_st, uncertain in aretes:
        if s_orig in remap and t_orig in remap:
            pose_graph.edges.append(
                reg.PoseGraphEdge(remap[s_orig], remap[t_orig], T_st, info_st, uncertain=uncertain)
            )

    if len(pose_graph.edges) >= 2:
        if progress_cb:
            progress_cb(78, "Optimisation globale du graphe de poses...")
        option = reg.GlobalOptimizationOption(
            max_correspondence_distance=voxel * 1.8,
            edge_prune_threshold=0.25,
            preference_loop_closure=1.5 if fermeture_boucle else 0.6,
            reference_node=0,
        )
        reg.global_optimization(
            pose_graph,
            reg.GlobalOptimizationLevenbergMarquardt(),
            reg.GlobalOptimizationConvergenceCriteria(),
            option,
        )

    poses = [np.array(pose_graph.nodes[k].pose, dtype=np.float64) for k in range(len(valides))]

    # Passe de consensus global : recale chaque vue contre le modèle formé par toutes les autres
    vues_down = [_version_fine(captures[orig_idx], voxel, cache) for orig_idx in valides]
    if consensus_global and len(valides) >= 3:
        if progress_cb:
            progress_cb(88, "Affinage multi-vues (élimination des doubles parois)...")
        for _ in range(2):
            for k in range(1, len(valides)):
                autres = o3d.geometry.PointCloud()
                for m_idx in range(len(valides)):
                    if m_idx == k:
                        continue
                    tmp = o3d.geometry.PointCloud(vues_down[m_idx])
                    tmp.transform(poses[m_idx])
                    autres += tmp
                autres = autres.voxel_down_sample(voxel)
                autres.normalize_normals()
                poses[k] = _icp_normales_filtrees(
                    vues_down[k], autres, voxel * 1.4, poses[k], max_iter=25, cos_min=0.82
                )

    # Contrôle qualité : « épaisseur » = distance médiane de chaque vue au reste du modèle.
    # Si elle dépasse ~0,3 mm, il reste des doubles parois (recalage imparfait).
    if len(valides) >= 2:
        monde = [np.asarray(v.points) @ poses[k][:3, :3].T + poses[k][:3, 3] for k, v in enumerate(vues_down)]
        epaisseurs = []
        for k in range(len(valides)):
            reste = np.vstack([monde[m] for m in range(len(valides)) if m != k])
            d, _ = cKDTree(reste).query(monde[k], k=1)
            epaisseurs.append(float(np.median(d)) * 1e3)
        rapports.append(
            f"Contrôle qualité : distance médiane vue↔reste = {np.mean(epaisseurs):.2f} mm "
            f"(max {np.max(epaisseurs):.2f} mm, vue {int(np.argmax(epaisseurs)) + 1})"
        )

    palette = [
        [0.95, 0.35, 0.35], [0.35, 0.85, 0.45], [0.35, 0.60, 0.98], [0.95, 0.80, 0.25],
        [0.85, 0.40, 0.95], [0.25, 0.90, 0.90], [0.98, 0.55, 0.25],
    ]
    modele = o3d.geometry.PointCloud()
    for new_idx, orig_idx in enumerate(valides):
        vue = o3d.geometry.PointCloud(captures[orig_idx])
        vue.transform(poses[new_idx])
        if colorer_par_vue:
            vue.paint_uniform_color(palette[new_idx % len(palette)])
        modele += vue

    modele = modele.voxel_down_sample(voxel * 0.85)
    modele, _ = modele.remove_statistical_outlier(nb_neighbors=18, std_ratio=2.0)
    modele.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2.8, max_nn=30))
    # Toutes les vues sont exprimées dans le repère caméra de la vue 1 : on oriente les
    # normales vers cette caméra. (orient_normals_consistent_tangent_plane peut retourner
    # globalement les normales sur un patch ouvert, ce qui casserait l'ICP vers le CAD.)
    modele.orient_normals_towards_camera_location(np.array([0.0, 0.0, 0.0]))

    duree = time.perf_counter() - t0
    rapports.append(
        f"Fusion terminée ({len(valides)}/{n} vues) en {duree:.2f} s — "
        f"{len(modele.points)} points finaux."
    )
    return modele, rapports


def reconstruire_maillage_ball_pivoting(pcd, voxel_mm=0.55):
    """Reconstruit un maillage triangulaire fidèle aux angles vifs (Ball Pivoting)."""
    cloud = o3d.geometry.PointCloud(pcd)
    if not cloud.has_normals():
        cloud.estimate_normals()
    v = voxel_mm * 1e-3
    radii = o3d.utility.DoubleVector([v * 1.5, v * 2.5, v * 4.0])
    mesh = o3d.geometry.TriangleMesh.create_from_point_cloud_ball_pivoting(cloud, radii)
    mesh.compute_vertex_normals()
    return mesh


# ------------------------------------------------------------------------------
# Recalage ICP du scan fusionné sur le modèle 3D (CAD) de l'objet
# ------------------------------------------------------------------------------


def charger_modele_cad(chemin, unite="mm", voxel_mm=0.8, max_points=400000):
    """Charge un maillage (STL/OBJ/PLY/OFF) et l'échantillonne en nuage avec normales SORTANTES."""
    mesh = o3d.io.read_triangle_mesh(chemin)
    if len(mesh.triangles) == 0:
        raise ValueError(
            "Maillage vide ou format non lisible. Exportez le CAD en STL/OBJ/PLY "
            "(les formats STEP/IGES ne sont pas lus par Open3D)."
        )
    mesh.scale(1e-3 if unite == "mm" else 1.0, center=(0.0, 0.0, 0.0))
    mesh.remove_duplicated_vertices()
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    mesh.compute_triangle_normals()
    # Orientation sortante : sur un maillage fermé, un volume négatif = triangles à l'envers
    try:
        if mesh.is_watertight() and mesh.is_orientable():
            mesh.orient_triangles()
            if mesh.get_volume() < 0:
                mesh.triangles = o3d.utility.Vector3iVector(np.asarray(mesh.triangles)[:, ::-1])
    except RuntimeError:
        pass
    mesh.compute_vertex_normals()

    voxel = voxel_mm * 1e-3
    n = int(np.clip(mesh.get_surface_area() / voxel**2 * 2.0, 20000, max_points))
    pcd = mesh.sample_points_uniformly(number_of_points=n)
    pcd = pcd.voxel_down_sample(voxel)
    pcd.normalize_normals()
    return mesh, pcd


def _fibonacci_sphere(n):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    theta = np.pi * (1 + 5**0.5) * i
    return np.column_stack((np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)))


def _rotation_alignant(a, b):
    """Rotation minimale envoyant le vecteur unitaire a sur b."""
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -0.999999:
        axe = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(axe) < 1e-6:
            axe = np.cross(a, [0.0, 1.0, 0.0])
        axe /= np.linalg.norm(axe)
        return o3d.geometry.get_rotation_matrix_from_axis_angle(axe * np.pi)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1.0 + c)


def _score_rapide(pts_s, nrm_s, tree, nrm_t, T):
    """Score d'une pose candidate (plus petit = meilleur), sans seuil dur."""
    R, t = T[:3, :3], T[:3, 3]
    p = pts_s @ R.T + t
    d, idx = tree.query(p, k=1)
    cos = np.einsum("ij,ij->i", nrm_s @ R.T, nrm_t[idx])
    return float(np.mean(np.minimum(d, 0.01)) / 0.01 + 0.5 * np.mean(cos < 0.5))


def recaler_scan_sur_cad(scan, cad_pcd, voxel_mm=0.8, nb_directions=48, utiliser_fpfh=True,
                         T_init=None, progress_cb=None, graine=0):
    """ICP du scan partiel (repère caméra) vers le CAD complet (repère objet).

    Le scan ne voyant qu'une petite partie de l'objet, il n'existe pas de bon départ évident :
    on teste plusieurs hypothèses (FPFH/RANSAC + balayage d'orientations posant le patch sur
    chaque région du CAD), puis on affine les meilleures par ICP point-à-plan avec filtre de
    normales (les faces cachées du CAD ne peuvent pas matcher un scan orienté vers la caméra).
    Retourne un dict dont T_scan_vers_cad est la transformation caméra -> repère CAD.
    """
    rng = np.random.default_rng(graine)
    voxel = voxel_mm * 1e-3
    scan_f = scan.voxel_down_sample(voxel)
    if not scan_f.has_normals():
        scan_f.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 4, max_nn=30))
        scan_f.orient_normals_towards_camera_location(np.zeros(3))
    scan_f.normalize_normals()
    scan_c = scan.voxel_down_sample(voxel * 3.0)
    if not scan_c.has_normals():
        scan_c.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 8, max_nn=30))
        scan_c.orient_normals_towards_camera_location(np.zeros(3))
    scan_c.normalize_normals()
    if len(scan_c.points) < 30:
        raise ValueError("Scan trop petit pour un recalage fiable.")

    pts_c = np.asarray(scan_c.points)
    nrm_c = _unit(np.asarray(scan_c.normals))
    sous = rng.choice(len(pts_c), size=min(len(pts_c), 800), replace=False)
    pts_q, nrm_q = pts_c[sous], nrm_c[sous]

    pts_cad = np.asarray(cad_pcd.points)
    nrm_cad = _unit(np.asarray(cad_pcd.normals))
    tree_cad = cKDTree(pts_cad)

    candidats = []
    if T_init is not None:
        candidats.append(np.array(T_init, dtype=np.float64))

    # --- Hypothèses A : le patch posé sur chaque région du CAD, sous plusieurs orientations ---
    if progress_cb:
        progress_cb(5, "CAD : génération des hypothèses d'orientation...")
    n_moy = _unit(np.mean(nrm_c, axis=0, keepdims=True))[0]
    c_scan = pts_c.mean(axis=0)
    for d in _fibonacci_sphere(nb_directions):
        proches = np.flatnonzero(nrm_cad @ d > 0.97)
        if len(proches) == 0:
            continue
        for q in rng.choice(proches, size=min(3, len(proches)), replace=False):
            R0 = _rotation_alignant(n_moy, d)
            for roll in np.linspace(0, 2 * np.pi, 6, endpoint=False):
                R = o3d.geometry.get_rotation_matrix_from_axis_angle(d * roll) @ R0
                T = np.eye(4)
                T[:3, :3] = R
                T[:3, 3] = pts_cad[q] - R @ c_scan
                candidats.append(T)

    # --- Hypothèses B : correspondances FPFH + RANSAC (échelle plus grossière) ---
    if utiliser_fpfh:
        if progress_cb:
            progress_cb(15, "CAD : hypothèses FPFH/RANSAC...")
        reg = o3d.pipelines.registration
        vg = max(voxel * 2.0, 0.0015)
        try:
            src_g, f_s = _preparer_descripteurs(scan, vg)
            tgt_g, f_t = _preparer_descripteurs(cad_pcd, vg)
            for essai in range(4):
                o3d.utility.random.seed(graine + essai)
                res = reg.registration_ransac_based_on_feature_matching(
                    src_g, tgt_g, f_s, f_t, True, vg * 2.0,
                    reg.TransformationEstimationPointToPoint(False), 3,
                    [reg.CorrespondenceCheckerBasedOnEdgeLength(0.85),
                     reg.CorrespondenceCheckerBasedOnDistance(vg * 2.0),
                     reg.CorrespondenceCheckerBasedOnNormal(np.radians(30.0))],
                    reg.RANSACConvergenceCriteria(100000, 0.999),
                )
                candidats.append(np.array(res.transformation))
        except RuntimeError:
            pass

    if progress_cb:
        progress_cb(25, f"CAD : évaluation rapide de {len(candidats)} hypothèses...")
    scores = [_score_rapide(pts_q, nrm_q, tree_cad, nrm_cad, T) for T in candidats]
    ordre = np.argsort(scores)[:14]

    # --- Affinage multi-échelle des meilleures hypothèses ---
    seuil_fin = voxel * 1.6
    resultats = []
    for rang, k in enumerate(ordre):
        T = candidats[k]
        T = _icp_normales_filtrees(scan_c, cad_pcd, max(voxel * 10.0, 0.006), T, max_iter=30, cos_min=0.7)
        T = _icp_normales_filtrees(scan_c, cad_pcd, voxel * 4.0, T, max_iter=30, cos_min=0.8)
        T = _icp_normales_filtrees(scan_f, cad_pcd, voxel * 2.0, T, max_iter=40, cos_min=0.85)
        T = _icp_normales_filtrees(scan_f, cad_pcd, voxel * 1.2, T, max_iter=50, cos_min=0.9)
        fit, rmse = _evaluer_avec_normales(scan_f, cad_pcd, seuil_fin, T, cos_min=0.85)
        score = fit - (rmse / seuil_fin) * 0.25 if rmse < 1.0 else -1.0
        resultats.append((score, fit, rmse, T))
        if progress_cb:
            progress_cb(30 + int(65 * (rang + 1) / len(ordre)), f"CAD : affinage {rang + 1}/{len(ordre)}")

    resultats.sort(key=lambda r: r[0], reverse=True)
    score, fit, rmse, T = resultats[0]

    # Ambiguïté : une pose très différente avec un score quasi identique (objet symétrique,
    # surface vue trop générique)
    ambigu = False
    for sc2, _f2, _r2, T2 in resultats[1:]:
        dT = np.linalg.inv(T) @ T2
        if (_angle_deg(dT) > 8.0 or np.linalg.norm(dT[:3, 3]) > 0.003) and sc2 >= score - 0.03:
            ambigu = True
            break

    tree_cad_f = cKDTree(pts_cad)
    p = np.asarray(scan_f.points) @ T[:3, :3].T + T[:3, 3]
    dist, _ = tree_cad_f.query(p, k=1)
    diag = diagnostic_contraintes(scan_f, cad_pcd, T, seuil_fin, cos_min=0.85)
    if progress_cb:
        progress_cb(100, "CAD : terminé")

    return {
        "T_scan_vers_cad": T,
        "T_cad_dans_camera": np.linalg.inv(T),
        "fitness": float(fit),
        "rmse_mm": float(rmse * 1e3),
        "mediane_mm": float(np.median(dist) * 1e3),
        "p95_mm": float(np.percentile(dist, 95) * 1e3),
        "pct_sous_05mm": float(np.mean(dist < 0.0005) * 100.0),
        "contraintes": diag,
        "ambigu": ambigu,
    }


def colorier_par_distance_cad(scan, cad_pcd, T, plage_mm=1.0):
    """Copie du scan dans le repère CAD, coloré par distance au CAD (bleu 0 -> rouge plage_mm)."""
    out = o3d.geometry.PointCloud(scan)
    out.transform(T)
    d, _ = cKDTree(np.asarray(cad_pcd.points)).query(np.asarray(out.points), k=1)
    v = np.clip(d * 1e3 / plage_mm, 0.0, 1.0)
    cmap = cv2.applyColorMap((v * 255).astype(np.uint8).reshape(-1, 1), cv2.COLORMAP_JET)
    out.colors = o3d.utility.Vector3dVector(cmap.reshape(-1, 3)[:, ::-1].astype(np.float64) / 255.0)
    return out


# ==============================================================================
# INTERFACE GRAPHIQUE : CAMÉRA LIVE OU VIDÉO .BAG NAVIGABLE IMAGE PAR IMAGE
# ==============================================================================


class ScanL515App:
    def __init__(self, root):
        self.root = root
        self.root.title("Scanner 3D RealSense L515 — Fusion haute précision & recalage CAD")
        self.root.geometry("1280x900")
        self.root.minsize(1120, 780)
        self.root.configure(bg="#16181D")

        # --- flux caméra live ---
        self.pipeline = None
        self.align = None
        self.intrinsics = None
        self.depth_scale = 0.00025
        self.camera_running = False
        self.camera_generation = 0
        self.frame_lock = threading.Lock()
        self.latest_bgr = None
        self.latest_depth_m = None
        self.depth_buffer = deque(maxlen=6)
        self._photo_ref = None
        self.camera_status_text = ""
        self.camera_ready = False
        self.source_mode = "idle"  # idle | camera | loading | bag

        # --- vidéo .bag complète en cache disque, navigable image par image ---
        self.bag = None
        self.video_idx = 0
        self.video_playing = False
        self.video_roi = {}  # ROI « clés » posées à la main : {index_image: (x1,y1,x2,y2)}
        self._bag_cache = None
        self._bag_storage_lock = threading.RLock()
        self._play_job = None
        self.video_processing = False

        self.img_w = 640
        self.img_h = 480
        self.preview_w = 640
        self.preview_h = 480
        self.roi = self._default_roi()
        self.drag_start = None

        # captures : liste de dicts {"idx","t","pcd","bouge","n"}
        self.captures = []
        self.modele_fusionne = None
        self.resultat_cad = None
        self.is_fusing = False
        self.is_registering = False

        # Réglages calibrés pour petits objets détaillés à angles vifs
        self.var_view_mode = tk.StringVar(value="rgb")
        self.var_z_min = tk.DoubleVar(value=25.0)
        self.var_z_max = tk.DoubleVar(value=50.0)
        self.var_rm_table = tk.BooleanVar(value=True)
        self.var_table_cut = tk.DoubleVar(value=2.0)
        self.var_central_only = tk.BooleanVar(value=True)
        self.var_cluster_rad = tk.DoubleVar(value=6.0)
        self.var_edge_filter = tk.BooleanVar(value=True)
        self.var_temporal = tk.DoubleVar(value=0.0)
        self.var_auto_n = tk.IntVar(value=10)
        self.var_voxel = tk.DoubleVar(value=0.55)
        self.var_fitness = tk.DoubleVar(value=0.30)
        # Petites rotations (quelques degrés) : l'identité est le bon départ, FPFH/RANSAC inutile
        self.var_ransac = tk.BooleanVar(value=False)
        self.var_loop_closure = tk.BooleanVar(value=False)
        self.var_consensus = tk.BooleanVar(value=True)
        self.var_debug_colors = tk.BooleanVar(value=False)
        self.var_export_mesh = tk.BooleanVar(value=False)
        self.var_goto = tk.StringVar(value="")
        self.var_frame_info = tk.StringVar(value="—")
        self.var_status = tk.StringVar(value="Initialisation...")

        self._build_style()
        self._build_ui()

        self.root.bind("<space>", lambda _e: self._touche(self.capturer_vue))
        self.root.bind("<Left>", lambda _e: self._touche(lambda: self._pas(-1)))
        self.root.bind("<Right>", lambda _e: self._touche(lambda: self._pas(+1)))
        self.root.bind("<Shift-Left>", lambda _e: self._touche(lambda: self._pas(-10)))
        self.root.bind("<Shift-Right>", lambda _e: self._touche(lambda: self._pas(+10)))
        self.root.bind("<Home>", lambda _e: self._touche(lambda: self._aller_a(0)))
        self.root.bind("<End>", lambda _e: self._touche(lambda: self._aller_a(10**9)))
        self.root.bind("<Key-p>", lambda _e: self._touche(self.basculer_lecture))
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.demarrer_camera()
        self._loop_preview()

    # ------------------------------------------------------------------ style / UI

    def _build_style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        bg_main = "#16181D"
        bg_card = "#1F222A"
        fg_text = "#E5E7EB"
        fg_muted = "#9CA3AF"
        accent = "#2563EB"

        style.configure("TFrame", background=bg_main)
        style.configure("Card.TFrame", background=bg_card)
        style.configure("TLabel", background=bg_card, foreground=fg_text, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=bg_card, foreground="#FFFFFF", font=("Segoe UI", 10, "bold"))
        style.configure("Muted.TLabel", background=bg_card, foreground=fg_muted, font=("Segoe UI", 8))
        style.configure("Frame.TLabel", background=bg_card, foreground="#93C5FD", font=("Consolas", 9, "bold"))
        style.configure("Status.TLabel", background="#111317", foreground="#D1D5DB", font=("Segoe UI", 9))
        style.configure("TCheckbutton", background=bg_card, foreground=fg_text, font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", bg_card)])
        style.configure("TRadiobutton", background=bg_card, foreground=fg_text, font=("Segoe UI", 9))
        style.map("TRadiobutton", background=[("active", bg_card)])

        style.configure("TButton", background="#2B303B", foreground="#F3F4F6", borderwidth=0,
                        padding=(10, 6), font=("Segoe UI", 9))
        style.map("TButton", background=[("active", "#374151"), ("disabled", "#20242C")],
                  foreground=[("disabled", "#6B7280")])
        style.configure("Nav.TButton", padding=(8, 4), font=("Segoe UI", 9, "bold"))
        style.configure("Primary.TButton", background=accent, foreground="#FFFFFF", borderwidth=0,
                        padding=(12, 8), font=("Segoe UI", 9, "bold"))
        style.map("Primary.TButton", background=[("active", "#1D4ED8"), ("disabled", "#1E3A8A")])
        style.configure("Success.TButton", background="#059669", foreground="#FFFFFF", borderwidth=0,
                        padding=(12, 8), font=("Segoe UI", 9, "bold"))
        style.map("Success.TButton", background=[("active", "#047857")])

    def _btn(self, parent, **kw):
        # takefocus=False : sinon la barre d'espace déclenche le bouton ET le raccourci global
        kw.setdefault("takefocus", False)
        return ttk.Button(parent, **kw)

    def _touche(self, fonction):
        if isinstance(self.root.focus_get(), (tk.Entry, ttk.Entry, tk.Spinbox, ttk.Spinbox)):
            return
        fonction()

    def _build_ui(self):
        topbar = tk.Frame(self.root, bg="#111317", height=44)
        topbar.pack(side=tk.TOP, fill=tk.X)
        topbar.pack_propagate(False)
        tk.Label(topbar, text="SCANNER 3D — REALSENSE L515 (PRÉCISION ANGLES VIFS)", bg="#111317",
                 fg="#F9FAFB", font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT, padx=16)
        gpu_ok, gpu_msg = gpu_disponible()
        tk.Label(topbar, text=gpu_msg, bg="#111317", fg="#60A5FA" if gpu_ok else "#9CA3AF",
                 font=("Segoe UI", 9)).pack(side=tk.RIGHT, padx=16)

        statusbar = ttk.Label(self.root, textvariable=self.var_status, style="Status.TLabel",
                              anchor=tk.W, padding=(12, 4))
        statusbar.pack(side=tk.BOTTOM, fill=tk.X)

        main = ttk.Frame(self.root)
        main.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)

        # --- COLONNE GAUCHE ---
        left_col = ttk.Frame(main)
        left_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))

        cam_card = ttk.Frame(left_col, style="Card.TFrame", padding=10)
        cam_card.pack(fill=tk.BOTH, expand=True)

        cam_toolbar = ttk.Frame(cam_card, style="Card.TFrame")
        cam_toolbar.pack(fill=tk.X, pady=(0, 8))
        self._btn(cam_toolbar, text="Caméra L515 (live)", command=self.demarrer_camera).pack(side=tk.LEFT)
        self._btn(cam_toolbar, text="Réinitialiser ROI", command=self.reset_roi).pack(side=tk.LEFT, padx=6)
        self._btn(cam_toolbar, text="Auto-régler Z sur l'objet", style="Primary.TButton",
                  command=self.auto_regler_z).pack(side=tk.LEFT, padx=6)
        for label, mode in [("Guide Distance", "guide"), ("Couleur RGB", "rgb"), ("Profondeur", "depth")]:
            ttk.Radiobutton(cam_toolbar, text=label, value=mode, variable=self.var_view_mode,
                            takefocus=False).pack(side=tk.RIGHT, padx=5)

        self.canvas = tk.Canvas(cam_card, width=self.preview_w, height=self.preview_h, bg="#0D0E12",
                                highlightthickness=1, highlightbackground="#2E333D", cursor="crosshair")
        self.canvas.pack()
        self.canvas.bind("<ButtonPress-1>", self._on_mouse_down)
        self.canvas.bind("<B1-Motion>", self._on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_mouse_up)

        # Frise temporelle : courbe de mouvement, ROI clés (jaune), images capturées (vert)
        self.timeline = tk.Canvas(cam_card, width=self.preview_w, height=38, bg="#0D0E12",
                                  highlightthickness=1, highlightbackground="#2E333D", cursor="hand2")
        self.timeline.pack(pady=(6, 0))
        self.timeline.bind("<ButtonPress-1>", self._on_timeline)
        self.timeline.bind("<B1-Motion>", self._on_timeline)

        nav = ttk.Frame(cam_card, style="Card.TFrame")
        nav.pack(fill=tk.X, pady=(6, 0))
        self.nav_buttons = []
        for texte, cmd in [("⏮", lambda: self._aller_a(0)), ("−10", lambda: self._pas(-10)),
                           ("◀", lambda: self._pas(-1))]:
            b = self._btn(nav, text=texte, style="Nav.TButton", width=4, command=cmd)
            b.pack(side=tk.LEFT, padx=1)
            self.nav_buttons.append(b)
        self.play_button = self._btn(nav, text="▶ Lecture [P]", style="Nav.TButton", width=13,
                                     command=self.basculer_lecture)
        self.play_button.pack(side=tk.LEFT, padx=3)
        self.nav_buttons.append(self.play_button)
        for texte, cmd in [("▶", lambda: self._pas(+1)), ("+10", lambda: self._pas(+10)),
                           ("⏭", lambda: self._aller_a(10**9))]:
            b = self._btn(nav, text=texte, style="Nav.TButton", width=4, command=cmd)
            b.pack(side=tk.LEFT, padx=1)
            self.nav_buttons.append(b)
        ttk.Label(nav, text="Aller à :", style="Muted.TLabel").pack(side=tk.LEFT, padx=(12, 3))
        self.goto_entry = ttk.Entry(nav, textvariable=self.var_goto, width=8)
        self.goto_entry.pack(side=tk.LEFT)
        self.goto_entry.bind("<Return>", lambda _e: self.aller_a_saisie())
        self.goto_button = self._btn(nav, text="OK", style="Nav.TButton", width=4, command=self.aller_a_saisie)
        self.goto_button.pack(side=tk.LEFT, padx=2)
        self.nav_buttons.append(self.goto_button)
        ttk.Label(nav, textvariable=self.var_frame_info, style="Frame.TLabel").pack(side=tk.RIGHT)

        ttk.Label(
            cam_card,
            text=("Vert = distance idéale (27-38 cm) | Rouge = trop proche | Bleu = un peu loin.   "
                  "Clavier : ←/→ image, Maj+←/→ ±10, Début/Fin, P lecture, Espace = traiter l'image."),
            style="Muted.TLabel",
            wraplength=640,
        ).pack(anchor=tk.W, pady=(4, 0))

        log_card = ttk.Frame(left_col, style="Card.TFrame", padding=8)
        log_card.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(log_card, text="Journal de traitement", style="Title.TLabel").pack(anchor=tk.W)
        self.log_text = tk.Text(log_card, height=5, bg="#111317", fg="#D1D5DB", font=("Consolas", 9),
                                relief=tk.FLAT, state=tk.DISABLED)
        self.log_text.pack(fill=tk.X, pady=(4, 0))

        # --- COLONNE DROITE ---
        right_col = ttk.Frame(main, width=420)
        right_col.pack(side=tk.RIGHT, fill=tk.Y)
        right_col.pack_propagate(False)

        right_scrollbar = ttk.Scrollbar(right_col, orient=tk.VERTICAL)
        right_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        right_canvas = tk.Canvas(
            right_col,
            width=404,
            bg="#16181D",
            highlightthickness=0,
            yscrollcommand=right_scrollbar.set,
        )
        right_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        right_scrollbar.configure(command=right_canvas.yview)
        right_content = ttk.Frame(right_canvas)
        right_window = right_canvas.create_window((0, 0), window=right_content, anchor=tk.NW)

        def update_right_scrollregion(_event=None):
            right_canvas.configure(scrollregion=right_canvas.bbox("all"))

        def resize_right_content(event):
            right_canvas.itemconfigure(right_window, width=event.width)

        def scroll_right(event):
            widget = right_col.winfo_containing(event.x_root, event.y_root)
            if widget is None:
                return
            parent = widget
            while parent is not None and parent != right_col:
                parent = parent.master
            if parent == right_col:
                right_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        right_content.bind("<Configure>", update_right_scrollregion)
        right_canvas.bind("<Configure>", resize_right_content)
        self.root.bind_all("<MouseWheel>", scroll_right)

        # 1. Cadrage & Isolation
        iso_card = ttk.Frame(right_content, style="Card.TFrame", padding=10)
        iso_card.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(iso_card, text="1. Cadrage & Isolation de l'objet", style="Title.TLabel").pack(anchor=tk.W, pady=(0, 4))
        self.scale_z_min = self._add_slider(iso_card, "Profondeur Min (cm)", self.var_z_min, 22.0, 100.0, 1.0)
        self.scale_z_max = self._add_slider(iso_card, "Profondeur Max (cm)", self.var_z_max, 28.0, 150.0, 1.0)
        ttk.Checkbutton(iso_card, text="Supprimer la table (détection bordure ROI)",
                        variable=self.var_rm_table).pack(anchor=tk.W, pady=(2, 0))
        self._add_slider(iso_card, "Hauteur coupe au-dessus table (mm)", self.var_table_cut, 1.0, 6.0, 0.2)
        ttk.Checkbutton(iso_card, text="Garder uniquement l'objet central (DBSCAN)",
                        variable=self.var_central_only).pack(anchor=tk.W, pady=(2, 0))
        self._add_slider(iso_card, "Rayon regroupement DBSCAN (mm)", self.var_cluster_rad, 2.0, 20.0, 0.5)
        ttk.Checkbutton(iso_card, text="Rejeter les pixels fantômes sur arêtes vives",
                        variable=self.var_edge_filter).pack(anchor=tk.W, pady=(2, 4))
        self.isolation_preview_button = self._btn(
            iso_card, text="Aperçu 3D instantané (vérifier isolation)",
            command=self.apercu_isolation_courante, state=tk.DISABLED)
        self.isolation_preview_button.pack(fill=tk.X)

        # 2. Captures
        cap_card = ttk.Frame(right_content, style="Card.TFrame", padding=10)
        cap_card.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        ttk.Label(cap_card, text="2. Images à fusionner", style="Title.TLabel").pack(anchor=tk.W, pady=(0, 4))
        self.load_video_button = self._btn(cap_card, text="Charger une vidéo RealSense (.bag)",
                                           command=self.charger_video_bag)
        self.load_video_button.pack(fill=tk.X, pady=(0, 4))

        self._add_slider(cap_card, "Lissage temporel vidéo (± images)", self.var_temporal, 0, 4, 1)

        auto_row = ttk.Frame(cap_card, style="Card.TFrame")
        auto_row.pack(fill=tk.X, pady=(2, 4))
        ttk.Label(auto_row, text="Extraction auto : 1 image sur").pack(side=tk.LEFT)
        ttk.Spinbox(auto_row, from_=1, to=200, width=4, textvariable=self.var_auto_n).pack(side=tk.LEFT, padx=4)
        self.auto_button = self._btn(auto_row, text="Extraire", command=self.extraire_auto, state=tk.DISABLED)
        self.auto_button.pack(side=tk.LEFT)
        ttk.Label(cap_card, text="Parcourez chaque image avec ◀/▶ : la ROI dessinée est "
                  "mémorisée pour cette image. L'extraction auto couvre toute la vidéo "
                  "et interpole entre les ROI clés.",
                  style="Muted.TLabel", wraplength=380).pack(anchor=tk.W, pady=(0, 4))

        self.capture_button = self._btn(cap_card, text="+ Capturer cette vue  [Espace]",
                                        style="Primary.TButton", command=self.capturer_vue, state=tk.DISABLED)
        self.capture_button.pack(fill=tk.X, pady=(0, 6))

        list_frame = ttk.Frame(cap_card, style="Card.TFrame")
        list_frame.pack(fill=tk.BOTH, expand=True)
        self.listbox = tk.Listbox(list_frame, bg="#111317", fg="#F3F4F6", selectbackground="#2563EB",
                                  font=("Segoe UI", 9), relief=tk.FLAT, height=5, exportselection=False)
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.aller_a_capture_selectionnee())
        btn_list_col = ttk.Frame(list_frame, style="Card.TFrame")
        btn_list_col.pack(side=tk.RIGHT, fill=tk.Y, padx=(6, 0))
        self._btn(btn_list_col, text="Voir 3D", command=self.voir_capture_selectionnee).pack(fill=tk.X, pady=(0, 3))
        self._btn(btn_list_col, text="Aller à l'image", command=self.aller_a_capture_selectionnee).pack(fill=tk.X, pady=(0, 3))
        self._btn(btn_list_col, text="Supprimer", command=self.supprimer_capture_selectionnee).pack(fill=tk.X, pady=(0, 3))
        self._btn(btn_list_col, text="Tout vider", command=self.vider_captures).pack(fill=tk.X)

        # 3. Fusion, CAD & Export
        fus_card = ttk.Frame(right_content, style="Card.TFrame", padding=10)
        fus_card.pack(fill=tk.X)
        ttk.Label(fus_card, text="3. Fusion, recalage CAD & Export .PLY", style="Title.TLabel").pack(anchor=tk.W, pady=(0, 4))
        self._add_slider(fus_card, "Résolution voxel (mm)", self.var_voxel, 0.3, 2.5, 0.05)
        self._add_slider(fus_card, "Recouvrement min (symétrique)", self.var_fitness, 0.05, 0.90, 0.05)

        grid_opts = ttk.Frame(fus_card, style="Card.TFrame")
        grid_opts.pack(fill=tk.X, pady=(2, 4))
        ttk.Checkbutton(grid_opts, text="Init FPFH+RANSAC", variable=self.var_ransac).grid(row=0, column=0, sticky=tk.W)
        ttk.Checkbutton(grid_opts, text="Fermeture boucle 360°", variable=self.var_loop_closure).grid(row=0, column=1, sticky=tk.W, padx=(10, 0))
        ttk.Checkbutton(grid_opts, text="Consensus multi-vues", variable=self.var_consensus).grid(row=1, column=0, sticky=tk.W)
        ttk.Checkbutton(grid_opts, text="Colorer par vue", variable=self.var_debug_colors).grid(row=1, column=1, sticky=tk.W, padx=(10, 0))
        ttk.Checkbutton(grid_opts, text="Maillage Ball-Pivoting (.PLY)", variable=self.var_export_mesh).grid(row=2, column=0, columnspan=2, sticky=tk.W)

        self.progress = ttk.Progressbar(fus_card, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(4, 6))
        self._btn(fus_card, text="Fusionner les captures", style="Primary.TButton",
                  command=self.lancer_fusion).pack(fill=tk.X, pady=(0, 5))
        self._btn(fus_card, text="Recaler le résultat sur le modèle CAD (ICP)…",
                  command=self.recaler_sur_cad).pack(fill=tk.X, pady=(0, 5))
        bottom_btns = ttk.Frame(fus_card, style="Card.TFrame")
        bottom_btns.pack(fill=tk.X)
        self._btn(bottom_btns, text="Aperçu 3D fusionné", command=self.voir_modele_fusionne).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self._btn(bottom_btns, text="Exporter .PLY", style="Success.TButton", command=self.exporter_ply).pack(
            side=tk.RIGHT, fill=tk.X, expand=True, padx=(4, 0))

        self._maj_etat_navigation()
        self._desactiver_focus(self.root)

    def _desactiver_focus(self, widget):
        for enfant in widget.winfo_children():
            if enfant.winfo_class() in ("TCheckbutton", "TRadiobutton", "TScale", "TButton"):
                enfant.configure(takefocus=False)
            self._desactiver_focus(enfant)

    def _add_slider(self, parent, label_text, variable, from_, to_, step):
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack(fill=tk.X, pady=1)
        ttk.Label(row, text=label_text).pack(side=tk.LEFT)
        fmt = "{:.2f}" if step < 0.1 else ("{:.1f}" if step < 1.0 else "{:.0f}")
        val_lbl = ttk.Label(row, text=fmt.format(variable.get()), style="Muted.TLabel")
        val_lbl.pack(side=tk.RIGHT)

        def on_slide(val):
            v = round(float(val) / step) * step
            variable.set(v)
            val_lbl.config(text=fmt.format(v))

        scale = ttk.Scale(parent, from_=from_, to=to_, orient=tk.HORIZONTAL, command=on_slide)
        scale.set(variable.get())
        scale.pack(fill=tk.X, pady=(0, 2))
        return scale, val_lbl, fmt

    def log(self, message):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, f"[{time.strftime('%H:%M:%S')}] {message}\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _log_async(self, message):
        self.root.after(0, self.log, message)

    # ------------------------------------------------------------------ caméra live

    def _capture_settings_from_ui(self):
        """Réglages d'isolation (sans la ROI, qui dépend de l'image traitée)."""
        return {
            "z_min_m": self.var_z_min.get() * 1e-2,
            "z_max_m": self.var_z_max.get() * 1e-2,
            "rejeter_bords": self.var_edge_filter.get(),
            "supprimer_table": self.var_rm_table.get(),
            "hauteur_coupe_mm": self.var_table_cut.get(),
            "garder_objet_central": self.var_central_only.get(),
            "rayon_cluster_mm": self.var_cluster_rad.get(),
        }

    def demarrer_camera(self):
        self.arreter_camera()
        if rs is None:
            self.var_status.set("Erreur : pyrealsense2 n'est pas installé dans ce venv.")
            return
        try:
            ctx = rs.context()
            if len(ctx.query_devices()) == 0:
                self.var_status.set("Aucune caméra RealSense L515 détectée.")
                return

            profils_test = [
                ((640, 480, 30), (1024, 768, 30)),
                ((640, 480, 30), (640, 480, 30)),
                ((640, 480, 30), (320, 240, 30)),
            ]
            profile = None
            derniere_erreur = None
            for (cw, ch, cfps), (dw, dh, dfps) in profils_test:
                try:
                    self.pipeline = rs.pipeline()
                    config = rs.config()
                    config.enable_stream(rs.stream.color, cw, ch, rs.format.bgr8, cfps)
                    config.enable_stream(rs.stream.depth, dw, dh, rs.format.z16, dfps)
                    profile = self.pipeline.start(config)
                    break
                except RuntimeError as err:
                    derniere_erreur = err
                    self.pipeline = None
            if profile is None:
                raise RuntimeError(f"Aucun profil vidéo compatible : {derniere_erreur}")

            device = profile.get_device()
            nom_cam = device.get_info(rs.camera_info.name)
            usb_version = ""
            if device.supports(rs.camera_info.usb_type_descriptor):
                usb_version = device.get_info(rs.camera_info.usb_type_descriptor)

            depth_sensor = device.first_depth_sensor()
            self.depth_scale = depth_sensor.get_depth_scale()
            for opt, val in [(rs.option.visual_preset, 3), (rs.option.confidence_threshold, 2),
                             (rs.option.min_distance, 0.22)]:
                try:
                    if depth_sensor.supports(opt):
                        depth_sensor.set_option(opt, val)
                except RuntimeError:
                    pass

            intr = profile.get_stream(rs.stream.depth).as_video_stream_profile().get_intrinsics()
            self.img_w, self.img_h = intr.width, intr.height
            self.roi = self._default_roi()
            self.intrinsics = {"fx": intr.fx, "fy": intr.fy, "ppx": intr.ppx, "ppy": intr.ppy}
            self.align = rs.align(rs.stream.depth)

            with self.frame_lock:
                self.depth_buffer.clear()
                self.latest_bgr = None
                self.latest_depth_m = None
                self.camera_ready = False

            self._liberer_bag()
            self.source_mode = "camera"
            self.capture_button.configure(text="+ Capturer cette vue  [Espace]", command=self.capturer_vue)
            usb_warning = (f", USB {usb_version} — port USB 3.x requis pour la meilleure résolution"
                           if usb_version.startswith("2.") else "")
            self.camera_status_text = f"Connecté : {nom_cam} (profondeur {self.img_w}x{self.img_h}{usb_warning})"
            if usb_warning:
                self.log("Alerte : la L515 est en USB 2.x. Branchez-la sur un port USB 3.x pour la haute résolution.")
            self.var_status.set(f"{self.camera_status_text} — attente des images")
            self.log(f"Source prête : {nom_cam}, profondeur {self.img_w}x{self.img_h}.")
            self.camera_running = True
            self._maj_etat_navigation()
            threading.Thread(target=self._camera_worker, args=(self.camera_generation,), daemon=True).start()
        except Exception as exc:
            self.arreter_camera()
            self.var_status.set(f"Erreur caméra : {exc}")
            self.log(f"Échec connexion caméra : {exc}")

    def arreter_camera(self):
        self.camera_running = False
        self.video_processing = False
        self._arreter_lecture()
        with self.frame_lock:
            self.camera_generation += 1
            self.camera_ready = False
        self._mettre_boutons_capture(False)
        if self.pipeline is not None:
            try:
                self.pipeline.stop()
            except Exception:
                pass
            self.pipeline = None
        if self.source_mode == "camera":
            self.source_mode = "idle"

    def _camera_worker(self, generation):
        timeouts = 0
        while self.camera_running and generation == self.camera_generation and self.pipeline is not None:
            try:
                try:
                    frames = self.pipeline.wait_for_frames(timeout_ms=3000)
                except RuntimeError as exc:
                    if generation != self.camera_generation:
                        return
                    timeouts += 1
                    if timeouts == 1:
                        self.root.after(0, self._signaler_attente_flux, generation)
                    if timeouts < 4:
                        continue
                    raise RuntimeError(f"Aucune image reçue après environ {timeouts * 3} secondes : {exc}") from exc

                if generation != self.camera_generation:
                    return
                if timeouts:
                    self.root.after(0, self._signaler_flux_retabli, generation)
                    timeouts = 0

                aligned = self.align.process(frames)
                depth_frame = aligned.get_depth_frame()
                color_frame = aligned.get_color_frame()
                if not depth_frame:
                    raise RuntimeError("Le flux de profondeur est absent.")
                if not color_frame:
                    raise RuntimeError("Le flux couleur est absent; vérifiez le profil caméra sélectionné.")

                bgr = convertir_couleur_bgr(color_frame)
                depth_m = np.asanyarray(depth_frame.get_data(), dtype=np.float32) * self.depth_scale
                if bgr.shape[:2] != depth_m.shape:
                    raise RuntimeError("L'alignement couleur/profondeur a produit des dimensions différentes.")

                with self.frame_lock:
                    if generation != self.camera_generation:
                        return
                    self.latest_bgr = bgr
                    self.latest_depth_m = depth_m
                    self.depth_buffer.append(depth_m)
                    camera_pret = len(self.depth_buffer) >= self.depth_buffer.maxlen and not self.camera_ready
                    if camera_pret:
                        self.camera_ready = True
                if camera_pret:
                    self.root.after(0, self._signaler_camera_prete, generation)
            except Exception as exc:
                if not self.camera_running or generation != self.camera_generation:
                    return
                self.camera_running = False
                self.root.after(0, self._signaler_erreur_flux, f"Erreur du flux caméra : {exc}", generation)
                return

    def _signaler_attente_flux(self, generation):
        if generation == self.camera_generation:
            self.var_status.set("En attente des premières images de la L515...")
            self.log("Aucune image reçue après 3 secondes; nouvelle tentative.")

    def _signaler_camera_prete(self, generation):
        if generation != self.camera_generation or not self.camera_running or not self.camera_ready:
            return
        self._mettre_boutons_capture(True)
        self.var_status.set(f"{self.camera_status_text} — prêt")
        self.log("Tampon de profondeur rempli : capture et aperçu 3D disponibles.")

    def _signaler_flux_retabli(self, generation):
        if generation == self.camera_generation:
            self.var_status.set(self.camera_status_text)
            self.log("Flux caméra rétabli.")

    def _signaler_erreur_flux(self, message, generation):
        if generation != self.camera_generation:
            return
        self.arreter_camera()
        self.var_status.set(message)
        self.log(message)

    def _mettre_boutons_capture(self, actifs):
        state = tk.NORMAL if actifs else tk.DISABLED
        for button in (self.capture_button, self.isolation_preview_button):
            if button is not None:
                button.configure(state=state)

    # ------------------------------------------------------------------ vidéo .bag en cache disque

    def _liberer_bag(self):
        self._arreter_lecture()
        with self._bag_storage_lock:
            bag = self.bag
            self.bag = None
            self._bag_cache = None
            if bag is not None:
                bag["storage"].cleanup()
        self.video_idx = 0
        self.video_roi.clear()
        self.var_frame_info.set("—")
        self._dessiner_timeline()

    def charger_video_bag(self):
        if rs is None:
            messagebox.showerror("Lecture vidéo indisponible",
                                 "Installez pyrealsense2 pour lire un enregistrement RealSense .bag.")
            return
        chemin = filedialog.askopenfilename(
            title="Choisir un enregistrement RealSense",
            filetypes=[("Enregistrement RealSense", "*.bag"), ("Tous les fichiers", "*.*")])
        if not chemin:
            return

        effacer = False
        if self.captures:
            choix = messagebox.askyesnocancel(
                "Captures existantes",
                "Effacer les captures actuelles avant de charger la vidéo ?\n\n"
                "Oui : effacer. Non : conserver. Annuler : revenir.")
            if choix is None:
                return
            effacer = choix

        self.arreter_camera()
        self._liberer_bag()
        if effacer:
            self.vider_captures()
        self.source_mode = "loading"
        self._maj_etat_navigation()
        gen = self.camera_generation
        self.var_status.set("Chargement de toutes les images du .bag dans un cache temporaire...")
        self.log(f"Chargement complet de {os.path.basename(chemin)}; toutes les images seront navigables.")
        self.load_video_button.configure(state=tk.DISABLED)
        threading.Thread(target=self._charger_bag_worker, args=(chemin, gen), daemon=True).start()

    def _charger_bag_worker(self, chemin, gen):
        pipeline = None
        storage = None
        depth_store = None
        color_store = None
        try:
            pipeline = rs.pipeline()
            config = rs.config()
            config.enable_device_from_file(chemin, repeat_playback=False)
            profile = pipeline.start(config)
            device = profile.get_device()
            playback = device.as_playback()
            # Mode non temps réel : le fichier est lu image par image, sans en sauter aucune
            playback.set_real_time(False)
            scale = device.first_depth_sensor().get_depth_scale()
            depth_profile = profile.get_stream(
                rs.stream.depth
            ).as_video_stream_profile()
            intr = depth_profile.get_intrinsics()
            align = rs.align(rs.stream.depth)

            storage = tempfile.TemporaryDirectory(prefix="scan_l515_bag_")
            depth_path = os.path.join(storage.name, "depth.bin")
            color_path = os.path.join(storage.name, "color.bin")
            depth_store = open(depth_path, "wb")
            color_store = open(color_path, "wb")
            ts, depth_index, color_index, mouv = [], [], [], []
            stats = {"framesets": 0, "timeouts": 0, "sans_profondeur": 0, "sans_couleur": 0, "erreur": ""}
            flux = [str(s.stream_type()) for s in profile.get_streams()]
            self._log_async(f"Flux présents dans le .bag : {', '.join(flux) or 'aucun'}")
            prev_small = None
            last_ts = None
            timeouts_consecutifs = 0
            while True:
                if gen != self.camera_generation:
                    return
                try:
                    ok, frames = pipeline.try_wait_for_frames(3000)
                except RuntimeError as exc_lecture:
                    if ts and playback.current_status() == rs.playback_status.stopped:
                        break
                    stats["erreur"] = str(exc_lecture)
                    break
                if not ok:
                    stats["timeouts"] += 1
                    if ts and playback.current_status() == rs.playback_status.stopped:
                        break
                    timeouts_consecutifs += 1
                    if timeouts_consecutifs >= 4:
                        raise RuntimeError(
                            "La lecture du fichier .bag s'est interrompue avant sa fin "
                            f"({len(ts)} images reçues, {stats['timeouts']} délais dépassés)."
                        )
                    continue
                timeouts_consecutifs = 0
                stats["framesets"] += 1
                t_frames = frames.get_timestamp()
                if last_ts is not None and t_frames < last_ts:
                    raise RuntimeError(
                        "Les horodatages du fichier .bag reculent; "
                        "la vidéo n'a pas été chargée intégralement."
                    )
                last_ts = t_frames
                aligned = align.process(frames)
                d = aligned.get_depth_frame()
                c = aligned.get_color_frame()
                if not d:
                    stats["sans_profondeur"] += 1
                    continue
                depth_u16 = np.asanyarray(d.get_data()).copy()
                if c:
                    bgr = convertir_couleur_bgr(c)
                else:
                    # Pas de flux couleur dans l'enregistrement : on affiche la profondeur en niveaux de gris
                    stats["sans_couleur"] += 1
                    gris = np.clip(depth_u16.astype(np.float32) * scale / 0.6 * 255.0, 0, 255).astype(np.uint8)
                    bgr = cv2.cvtColor(gris, cv2.COLOR_GRAY2BGR)
                ok_j, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
                if not ok_j:
                    raise RuntimeError("Impossible d'encoder une image couleur du fichier .bag.")
                ok_depth, depth_buf = cv2.imencode(
                    ".png",
                    depth_u16,
                    [cv2.IMWRITE_PNG_COMPRESSION, 1],
                )
                if not ok_depth:
                    raise RuntimeError("Impossible d'encoder une image de profondeur du fichier .bag.")
                depth_data = depth_buf.tobytes()
                color_data = buf.tobytes()
                depth_index.append((depth_store.tell(), len(depth_data)))
                color_index.append((color_store.tell(), len(color_data)))
                depth_store.write(depth_data)
                color_store.write(color_data)
                small = depth_u16[::4, ::4].astype(np.float32) * scale
                m = 0.0
                if prev_small is not None:
                    v = (small > 0) & (prev_small > 0)
                    if int(v.sum()) > 50:
                        m = float(np.median(np.abs(small[v] - prev_small[v])) * 1e3)
                prev_small = small
                ts.append(float(d.get_timestamp()))
                mouv.append(m)
                if len(ts) % 30 == 0:
                    self.root.after(0, self.var_status.set, f"Chargement de la vidéo : {len(ts)} images...")
                if playback.current_status() == rs.playback_status.stopped:
                    break

            if stats["erreur"]:
                raise RuntimeError(
                    "Lecture du fichier .bag interrompue avant sa fin après "
                    f"{len(ts)} images : {stats['erreur']}"
                )
            if not ts:
                raise RuntimeError(
                    "Aucune image lisible dans ce fichier .bag. "
                    f"Reçus : {stats['framesets']} ensembles d'images, {stats['timeouts']} délais dépassés, "
                    f"{stats['sans_profondeur']} sans profondeur. "
                    + (f"Erreur RealSense : {stats['erreur']}" if stats["erreur"] else "")
                )
            if stats["sans_couleur"]:
                self._log_async(f"Attention : {stats['sans_couleur']} images sans couleur (profondeur en gris).")
            if stats["sans_profondeur"]:
                self._log_async(
                    f"Attention : {stats['sans_profondeur']} ensembles sans profondeur ignorés."
                )
            depth_store.close()
            depth_store = None
            color_store.close()
            color_store = None
            bag = {
                "ts": ts,
                "depth_path": depth_path,
                "depth_index": depth_index,
                "color_path": color_path,
                "color_index": color_index,
                "mouv": mouv,
                "mouv_ref": max(float(np.percentile(mouv, 95)), 1e-6),
                "scale": scale,
                "storage": storage,
                "nom": os.path.basename(chemin),
                "w": intr.width,
                "h": intr.height,
                "intr": {
                    "fx": intr.fx,
                    "fy": intr.fy,
                    "ppx": intr.ppx,
                    "ppy": intr.ppy,
                },
            }
            self.root.after(0, self._bag_charge, gen, bag)
            storage = None
        except Exception as exc:
            if gen == self.camera_generation:
                self.root.after(0, self._bag_echec, gen, str(exc))
        finally:
            if depth_store is not None:
                depth_store.close()
            if color_store is not None:
                color_store.close()
            if storage is not None:
                storage.cleanup()
            if pipeline is not None:
                try:
                    pipeline.stop()
                except Exception:
                    pass

    def _bag_echec(self, gen, message):
        if gen != self.camera_generation:
            return
        self.source_mode = "idle"
        self.var_status.set(f"Erreur lecture .bag : {message}")
        self.log(f"Échec lecture .bag : {message}")
        self._maj_etat_navigation()
        messagebox.showerror("Lecture vidéo impossible", message)

    def _bag_charge(self, gen, bag):
        if gen != self.camera_generation:
            bag["storage"].cleanup()
            return
        self.bag = bag
        self.source_mode = "bag"
        self.img_w, self.img_h = bag["w"], bag["h"]
        self.intrinsics = bag["intr"]
        self.depth_scale = bag["scale"]
        self.roi = self._default_roi()
        self.video_idx = 0
        self._bag_cache = None
        n = len(bag["ts"])
        duree = (bag["ts"][-1] - bag["ts"][0]) / 1000.0
        self.camera_status_text = f"Vidéo : {bag['nom']} — {n} images, {duree:.1f} s ({bag['w']}x{bag['h']})"
        self.capture_button.configure(text="+ Traiter cette image  [Espace]", command=self.capturer_vue)
        self._mettre_boutons_capture(True)
        self._maj_etat_navigation()
        self._aller_a(0)
        self.var_status.set(self.camera_status_text)
        self.log(
            self.camera_status_text
            + ". Les images couvrent toute la vidéo; naviguez, posez la ROI, "
            "puis traitez les images voulues."
        )

    def _lire_blob_bag(self, type_image, i):
        with self._bag_storage_lock:
            bag = self.bag
            if bag is None:
                raise RuntimeError("La vidéo .bag n'est plus chargée.")
            offset, taille = bag[f"{type_image}_index"][i]
            with open(bag[f"{type_image}_path"], "rb") as fichier:
                fichier.seek(offset)
                donnees = fichier.read(taille)
            if len(donnees) != taille:
                raise RuntimeError(f"Image {i + 1} illisible dans le cache vidéo temporaire.")
            return donnees

    def _depth_m_bag(self, i):
        with self._bag_storage_lock:
            bag = self.bag
            if bag is None:
                raise RuntimeError("La vidéo .bag n'est plus chargée.")
            donnees = self._lire_blob_bag("depth", i)
            depth_u16 = cv2.imdecode(
                np.frombuffer(donnees, np.uint8),
                cv2.IMREAD_UNCHANGED,
            )
            if depth_u16 is None:
                raise RuntimeError(
                    f"Image de profondeur {i + 1} illisible dans le cache vidéo."
                )
            return depth_u16.astype(np.float32) * bag["scale"]

    def _decoder_frame_bag(self, i):
        with self._bag_storage_lock:
            if self._bag_cache is not None and self._bag_cache[0] == i:
                return self._bag_cache[1:]
            bag = self.bag
            if bag is None:
                raise RuntimeError("La vidéo .bag n'est plus chargée.")
            bgr_data = self._lire_blob_bag("color", i)
            bgr = cv2.imdecode(np.frombuffer(bgr_data, np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                raise RuntimeError(f"Image couleur {i + 1} illisible dans le cache vidéo.")
            depth_m = self._depth_m_bag(i)
            prev = self._depth_m_bag(i - 1) if i > 0 else None
            self._bag_cache = (i, bgr, depth_m, prev)
            return bgr, depth_m, prev

    # --- navigation ---

    def _maj_etat_navigation(self):
        bag_ok = self.source_mode == "bag" and self.bag is not None
        etat = tk.NORMAL if bag_ok else tk.DISABLED
        for b in self.nav_buttons:
            b.configure(state=etat)
        self.goto_entry.configure(state=tk.NORMAL if bag_ok else tk.DISABLED)
        self.auto_button.configure(state=etat)
        self.load_video_button.configure(
            state=tk.DISABLED
            if self.source_mode == "loading" or self.video_processing
            else tk.NORMAL
        )
        if not bag_ok:
            self.play_button.configure(text="▶ Lecture [P]")

    def _aller_a(self, i):
        if self.source_mode != "bag" or self.bag is None:
            return
        n = len(self.bag["ts"])
        i = max(0, min(n - 1, int(i)))
        self.video_idx = i
        self.roi = list(self._roi_pour(i))
        self._maj_info_frame()
        self._dessiner_timeline()

    def _pas(self, delta):
        if self.source_mode == "bag":
            self._arreter_lecture()
            self._aller_a(self.video_idx + delta)

    def _maj_info_frame(self):
        if self.bag is None:
            self.var_frame_info.set("—")
            return
        n = len(self.bag["ts"])
        t = (self.bag["ts"][self.video_idx] - self.bag["ts"][0]) / 1000.0
        marques = ""
        if self.video_idx in self.video_roi:
            marques += " ROI✓"
        if any(c["idx"] == self.video_idx for c in self.captures):
            marques += " ●capturée"
        self.var_frame_info.set(f"Image {self.video_idx + 1}/{n}  t={t:.2f}s{marques}")

    def basculer_lecture(self):
        if self.source_mode != "bag" or self.bag is None:
            return
        if self.video_playing:
            self._arreter_lecture()
        else:
            if self.video_idx >= len(self.bag["ts"]) - 1:
                self._aller_a(0)
            self.video_playing = True
            self.play_button.configure(text="⏸ Pause [P]")
            self._tick_lecture()

    def _arreter_lecture(self):
        self.video_playing = False
        if self._play_job is not None:
            try:
                self.root.after_cancel(self._play_job)
            except Exception:
                pass
            self._play_job = None
        try:
            self.play_button.configure(text="▶ Lecture [P]")
        except Exception:
            pass

    def _tick_lecture(self):
        if not self.video_playing or self.bag is None:
            return
        if self.video_idx >= len(self.bag["ts"]) - 1:
            self._arreter_lecture()
            return
        self._aller_a(self.video_idx + 1)
        self._play_job = self.root.after(40, self._tick_lecture)

    def aller_a_saisie(self):
        """Accepte un numéro d'image (ex. 120) ou un temps (ex. 4.2s)."""
        if self.source_mode != "bag" or self.bag is None:
            return
        texte = self.var_goto.get().strip().lower().replace(",", ".")
        try:
            if texte.endswith("s"):
                cible_ms = self.bag["ts"][0] + float(texte[:-1]) * 1000.0
                i = bisect.bisect_left(self.bag["ts"], cible_ms)
                if i > 0 and (i == len(self.bag["ts"]) or
                              abs(self.bag["ts"][i - 1] - cible_ms) < abs(self.bag["ts"][i] - cible_ms)):
                    i -= 1
            else:
                i = int(float(texte)) - 1
        except ValueError:
            self.var_status.set("Saisie invalide : tapez un numéro d'image (120) ou un temps (4.2s).")
            return
        self._arreter_lecture()
        self._aller_a(i)
        self.root.focus_set()

    def _on_timeline(self, event):
        if self.source_mode != "bag" or self.bag is None:
            return
        n = len(self.bag["ts"])
        w = int(self.timeline.cget("width"))
        self._arreter_lecture()
        self._aller_a(round(max(0, min(w - 1, event.x)) / max(w - 1, 1) * (n - 1)))

    def _dessiner_timeline(self):
        c = self.timeline
        c.delete("all")
        w, h = int(c.cget("width")), int(c.cget("height"))
        if self.bag is None:
            c.create_text(w // 2, h // 2, text="Charger une vidéo .bag pour naviguer image par image",
                          fill="#6B7280", font=("Segoe UI", 8))
            return
        n = len(self.bag["ts"])

        def X(i):
            return 0 if n <= 1 else int(i * (w - 1) / (n - 1))

        m = np.asarray(self.bag["mouv"], dtype=np.float64)
        ref = self.bag["mouv_ref"]
        sample_count = min(len(m), max(w, 1))
        sample_indices = np.linspace(0, len(m) - 1, sample_count, dtype=np.int64)
        pts = []
        for i in sample_indices:
            v = m[i]
            pts += [X(i), h - 4 - min(v / ref, 1.0) * (h - 16)]
        if len(pts) >= 4:
            c.create_line(*pts, fill="#4B5563")  # courbe de mouvement entre images successives
        for x in {X(i) for i in self.video_roi}:
            c.create_line(x, 0, x, 7, fill="#FACC15", width=2)
        captures_x = {
            X(cap["idx"]) for cap in self.captures if cap["idx"] is not None
        }
        for x in captures_x:
            c.create_line(x, h - 9, x, h, fill="#22C55E", width=2)
        xc = X(self.video_idx)
        c.create_line(xc, 0, xc, h, fill="#60A5FA", width=2)

    # --- ROI clés et interpolation ---

    def _roi_pour(self, i):
        """ROI d'une image : clé exacte, sinon interpolation entre clés voisines, sinon héritage."""
        if i in self.video_roi:
            return self.video_roi[i]
        if not self.video_roi:
            return tuple(self.roi)
        cles = sorted(self.video_roi)
        k = bisect.bisect_left(cles, i)
        if k == 0:
            return self.video_roi[cles[0]]
        if k == len(cles):
            return self.video_roi[cles[-1]]
        a, b = cles[k - 1], cles[k]
        f = (i - a) / max(b - a, 1)
        ra, rb = self.video_roi[a], self.video_roi[b]
        return tuple(round(ra[j] + f * (rb[j] - ra[j])) for j in range(4))

    # ------------------------------------------------------------------ ROI & APERÇU

    def _default_roi(self):
        return [round(self.img_w * 0.30), round(self.img_h * 0.25),
                round(self.img_w * 0.70), round(self.img_h * 0.75)]

    def _on_mouse_down(self, event):
        preview_x = max(0, min(self.preview_w, event.x))
        preview_y = max(0, min(self.preview_h, event.y))
        self.drag_start = (round(preview_x * self.img_w / self.preview_w),
                           round(preview_y * self.img_h / self.preview_h))

    def _on_mouse_drag(self, event):
        if self.drag_start is None:
            return
        x0, y0 = self.drag_start
        preview_x = max(0, min(self.preview_w, event.x))
        preview_y = max(0, min(self.preview_h, event.y))
        x1 = round(preview_x * self.img_w / self.preview_w)
        y1 = round(preview_y * self.img_h / self.preview_h)
        self.roi = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]

    def _on_mouse_up(self, event):
        if self.drag_start is None:
            return
        self._on_mouse_drag(event)
        self.drag_start = None
        if self.source_mode == "bag" and self.bag is not None:
            # Dessiner la ROI = poser une ROI « clé » sur cette image
            self.video_roi[self.video_idx] = tuple(self.roi)
            self._maj_info_frame()
            self._dessiner_timeline()

    def reset_roi(self):
        self.roi = self._default_roi()
        if self.source_mode == "bag" and self.bag is not None:
            self.video_roi.pop(self.video_idx, None)
            self.roi = list(self._roi_pour(self.video_idx)) if self.video_roi else self._default_roi()
            self._maj_info_frame()
            self._dessiner_timeline()

    def _etat_courant(self):
        """(bgr, depth_m, image_précédente_ou_None, buffer_pour_stabilité) de la source active."""
        if self.source_mode == "bag" and self.bag is not None:
            bgr, depth_m, prev = self._decoder_frame_bag(self.video_idx)
            return bgr, depth_m, [prev, depth_m] if prev is not None else [depth_m]
        with self.frame_lock:
            if self.latest_bgr is None or self.latest_depth_m is None:
                return None, None, []
            return self.latest_bgr.copy(), self.latest_depth_m.copy(), list(self.depth_buffer)

    def auto_regler_z(self):
        """Mesure la profondeur au centre de la ROI et cale Z min / Z max autour de l'objet."""
        _bgr, depth_m, _h = self._etat_courant()
        if depth_m is None:
            return
        x1, y1, x2, y2 = self.roi
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        radius_x = max(1, round(20 * self.img_w / self.preview_w))
        radius_y = max(1, round(20 * self.img_h / self.preview_h))
        patch = depth_m[max(0, cy - radius_y): min(self.img_h, cy + radius_y),
                        max(0, cx - radius_x): min(self.img_w, cx + radius_x)]
        valides = patch[(patch > 0.18) & (patch < 1.50)]
        if len(valides) < 10:
            messagebox.showinfo("Auto-réglage Z", "Placez l'objet au centre du cadre bleu avant de calibrer.")
            return

        dist_cm = float(np.median(valides) * 100.0)
        z_min_new = max(22.0, round(dist_cm - 5.0))
        z_max_new = min(150.0, round(dist_cm + 7.0))
        for var, sc, val in ((self.var_z_min, self.scale_z_min, z_min_new), (self.var_z_max, self.scale_z_max, z_max_new)):
            var.set(val)
            sc[0].set(val)
            sc[1].config(text=sc[2].format(val))
        self.log(f"Auto-Z : objet détecté à {dist_cm:.1f} cm -> plage réglée à [{z_min_new:.0f} ; {z_max_new:.0f}] cm.")

    def _loop_preview(self):
        bgr, depth_m, frames_hist = self._etat_courant() if self.source_mode in ("camera", "bag") else (None, None, [])

        if bgr is not None and depth_m is not None:
            mode = self.var_view_mode.get()
            z_min = self.var_z_min.get() * 1e-2
            z_max = self.var_z_max.get() * 1e-2
            x1, y1, x2, y2 = self.roi

            sub_d = depth_m[y1:y2, x1:x2]
            in_range = (sub_d >= z_min) & (sub_d <= z_max) & (sub_d > 0)
            nb_pts_roi = int(np.sum(in_range))

            dist_cm = 0.0
            if nb_pts_roi > 10:
                # Le 20e percentile correspond à la surface supérieure de l'objet (plus proche que la table)
                dist_cm = float(np.percentile(sub_d[in_range], 20) * 100.0)

            bouge_mm = 0.0
            if len(frames_hist) >= 2:
                a = frames_hist[-1][y1:y2, x1:x2]
                b = frames_hist[-2][y1:y2, x1:x2]
                v_diff = np.abs(a - b)[(a > 0) & (b > 0)]
                if len(v_diff) > 20:
                    bouge_mm = float(np.median(v_diff) * 1e3)

            if mode == "depth":
                clipped = np.clip((depth_m - z_min) / max(z_max - z_min, 1e-3), 0.0, 1.0)
                vis = cv2.applyColorMap((clipped * 255).astype(np.uint8), cv2.COLORMAP_TURBO)
                vis[depth_m <= 0] = (15, 18, 24)
            elif mode == "guide":
                vis = (bgr * 0.40).astype(np.uint8)
                roi_vis = bgr[y1:y2, x1:x2].copy()
                opt_mask = in_range & (sub_d >= 0.27) & (sub_d <= 0.38)
                roi_vis[opt_mask, 1] = np.clip(roi_vis[opt_mask, 1].astype(int) + 85, 0, 255)
                close_mask = in_range & (sub_d < 0.27)
                roi_vis[close_mask, 2] = np.clip(roi_vis[close_mask, 2].astype(int) + 95, 0, 255)
                far_mask = in_range & (sub_d > 0.38)
                roi_vis[far_mask, 0] = np.clip(roi_vis[far_mask, 0].astype(int) + 85, 0, 255)
                vis[y1:y2, x1:x2] = roi_vis
            else:
                vis = bgr.copy()

            interpolation = (cv2.INTER_AREA if self.img_w >= self.preview_w and self.img_h >= self.preview_h
                             else cv2.INTER_LINEAR)
            vis = cv2.resize(vis, (self.preview_w, self.preview_h), interpolation=interpolation)

            en_bag = self.source_mode == "bag"
            if en_bag and self.video_idx in self.video_roi:
                roi_color = (21, 204, 250)  # jaune (BGR) : ROI clé posée à la main
            else:
                roi_color = (34, 197, 94) if (27.0 <= dist_cm <= 38.0) else (59, 130, 246)
            dx1, dy1 = round(x1 * self.preview_w / self.img_w), round(y1 * self.preview_h / self.img_h)
            dx2, dy2 = round(x2 * self.preview_w / self.img_w), round(y2 * self.preview_h / self.img_h)
            cv2.rectangle(vis, (dx1, dy1), (dx2, dy2), roi_color, 2)
            cx, cy = (dx1 + dx2) // 2, (dy1 + dy2) // 2
            cv2.drawMarker(vis, (cx, cy), (255, 255, 255), cv2.MARKER_CROSS, 12, 1)

            cv2.rectangle(vis, (0, 0), (self.preview_w, 28), (15, 18, 24), -1)
            if dist_cm == 0.0:
                etat_dist, col_txt = "AUCUN OBJET DANS Z", (156, 163, 175)
            elif dist_cm < 27.0:
                etat_dist, col_txt = f"Dist: {dist_cm:.1f} cm [TROP PROCHE < 27 cm]", (80, 100, 255)
            elif dist_cm <= 38.0:
                etat_dist, col_txt = f"Dist: {dist_cm:.1f} cm [OPTIMAL]", (80, 230, 110)
            else:
                etat_dist, col_txt = f"Dist: {dist_cm:.1f} cm [UN PEU LOIN]", (250, 180, 70)
            stab_txt = f"STABLE ({bouge_mm:.1f}mm)" if bouge_mm <= 2.0 else f"BOUGE ({bouge_mm:.1f}mm)"
            cv2.putText(vis, f"{etat_dist} | {stab_txt} | {nb_pts_roi} pts", (10, 19),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.48, col_txt, 1, cv2.LINE_AA)
            if en_bag:
                cv2.putText(vis, self.var_frame_info.get(), (10, self.preview_h - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)

            ok, buf = cv2.imencode(".png", vis)
            if ok:
                photo = tk.PhotoImage(data=base64.b64encode(buf.tobytes()).decode("ascii"))
                self._photo_ref = photo
                self.canvas.create_image(0, 0, anchor=tk.NW, image=photo)

        self.root.after(40, self._loop_preview)

    # ------------------------------------------------------------------ isolation, capture

    def _extraire_objet_courant(self):
        """Isolation sur l'image affichée (live : médiane du tampon ; vidéo : image + voisines)."""
        reglages = self._capture_settings_from_ui()
        roi = tuple(self.roi)
        if self.source_mode == "bag" and self.bag is not None:
            objet, bouge = self._extraire_image_bag(self.video_idx, roi, reglages, int(round(self.var_temporal.get())))
            return objet, bouge
        with self.frame_lock:
            if not self.camera_ready:
                raise RuntimeError("La caméra démarre encore. Attendez l'état « prêt » avant de capturer.")
            if self.latest_bgr is None or not self.depth_buffer or self.intrinsics is None:
                raise RuntimeError("Le flux caméra est indisponible; consultez le journal de traitement.")
            bgr = self.latest_bgr.copy()
            frames = list(self.depth_buffer)
            intr = dict(self.intrinsics)
        return extraire_objet_depuis_frames(frames, bgr, intr, roi_xyxy=roi, **reglages)

    def _extraire_image_bag(self, idx, roi, reglages, k):
        """Extrait l'objet de l'image idx. k>0 : médiane temporelle sur ±k images, uniquement si
        la scène est quasi immobile (sinon une seule image, pour ne pas flouter pendant le mouvement)."""
        bag = self.bag
        if bag is None:
            raise RuntimeError("La vidéo .bag n'est plus chargée.")
        n = len(bag["ts"])
        bgr, centre, _ = self._decoder_frame_bag(idx)
        frames = [centre]
        mouvement = 0.0
        if idx > 0:
            mouvement = mesurer_mouvement_frames([self._depth_m_bag(idx - 1), centre], roi)
        if k > 0:
            fenetre = [self._depth_m_bag(j) for j in range(max(0, idx - k), min(n - 1, idx + k) + 1)]
            mouvement = mesurer_mouvement_frames(fenetre, roi)
            if len(fenetre) >= 3 and mouvement <= 2.2:
                frames = fenetre
        objet, _ = extraire_objet_depuis_frames(frames, bgr, bag["intr"], roi_xyxy=roi, **reglages)
        return objet, mouvement

    def apercu_isolation_courante(self):
        try:
            objet, bouge_mm = self._extraire_objet_courant()
            self.log(f"Test isolation : {len(objet.points)} pts sur l'objet (bougé={bouge_mm:.1f} mm).")
            self._ouvrir_fenetre_o3d(objet, "Aperçu 3D — Objet isolé")
        except Exception as exc:
            messagebox.showwarning("Isolation impossible", str(exc))

    def capturer_vue(self):
        if self.source_mode == "bag":
            self.traiter_images_video([self.video_idx], [tuple(self.roi)])
            return
        if self.source_mode != "camera" or not self.camera_ready:
            self.var_status.set("Attendez que la caméra indique « prête » avant de capturer.")
            return
        try:
            objet, bouge_mm = self._extraire_objet_courant()
            self._ajouter_capture({"idx": None, "t": None, "pcd": objet, "bouge": bouge_mm, "n": len(objet.points)})
        except Exception as exc:
            self.log(f"Échec capture : {exc}")
            messagebox.showwarning("Capture impossible", str(exc))

    def traiter_images_video(self, indices, rois):
        if self.source_mode != "bag" or self.bag is None:
            return
        if self.video_processing:
            self.var_status.set("Un traitement est déjà en cours.")
            return
        self.video_processing = True
        self.capture_button.configure(state=tk.DISABLED)
        self.auto_button.configure(state=tk.DISABLED)
        self.load_video_button.configure(state=tk.DISABLED)
        reglages = self._capture_settings_from_ui()
        k = int(round(self.var_temporal.get()))
        gen = self.camera_generation
        taches = list(zip(indices, rois))
        threading.Thread(target=self._traiter_taches_worker, args=(gen, taches, reglages, k), daemon=True).start()

    def _traiter_taches_worker(self, gen, taches, reglages, k):
        total = len(taches)
        for rang, (idx, roi) in enumerate(taches, 1):
            if gen != self.camera_generation:
                return
            try:
                objet, bouge = self._extraire_image_bag(idx, roi, reglages, k)
                t = (self.bag["ts"][idx] - self.bag["ts"][0]) / 1000.0
                cap = {"idx": idx, "t": t, "pcd": objet, "bouge": bouge, "n": len(objet.points)}
                self.root.after(0, self._capture_video_ok, gen, cap, rang, total)
            except Exception as exc:
                self.root.after(0, self._capture_video_echec, gen, idx, str(exc), rang, total)
        self.root.after(0, self._fin_traitement_video, gen)

    def _capture_video_ok(self, gen, cap, rang, total):
        if gen != self.camera_generation:
            return
        self._ajouter_capture(cap)
        self.var_status.set(f"Traitement vidéo : {rang}/{total}")

    def _capture_video_echec(self, gen, idx, message, rang, total):
        if gen != self.camera_generation:
            return
        self.log(f"Échec image {idx + 1} : {message}")
        self.var_status.set(f"Échec image {idx + 1} : {message}")

    def _fin_traitement_video(self, gen):
        if gen != self.camera_generation:
            return
        self.video_processing = False
        if self.source_mode == "bag":
            self.capture_button.configure(state=tk.NORMAL)
            self.auto_button.configure(state=tk.NORMAL)
            self.load_video_button.configure(state=tk.NORMAL)
        self.var_status.set(f"{len(self.captures)} image(s) retenue(s).")

    def extraire_auto(self):
        if self.source_mode != "bag" or self.bag is None:
            return
        n = len(self.bag["ts"])
        try:
            pas = max(1, int(self.var_auto_n.get()))
        except tk.TclError:
            pas = 10
        debut, fin = 0, n - 1
        indices = list(range(debut, fin + 1, pas))
        if indices[-1] != fin:
            indices.append(fin)
        rois = [self._roi_pour(i) if self.video_roi else tuple(self.roi) for i in indices]
        self.log(
            f"Extraction auto sur toute la vidéo : {len(indices)} images "
            f"(1 sur {pas} parmi les images chargées)."
        )
        self.traiter_images_video(indices, rois)

    # ------------------------------------------------------------------ liste des captures

    def _nom_capture(self, c, rang):
        alerte = " [BOUGÉ]" if c["bouge"] > 2.2 else ""
        if c["idx"] is None:
            return f"Vue #{rang:02d} — {c['n']} pts{alerte}"
        return f"#{rang:02d} img {c['idx'] + 1} (t={c['t']:.2f}s) — {c['n']} pts{alerte}"

    def _reconstruire_liste(self, selection=None):
        self.listbox.delete(0, tk.END)
        for rang, c in enumerate(self.captures, 1):
            self.listbox.insert(tk.END, self._nom_capture(c, rang))
        if selection is not None and 0 <= selection < len(self.captures):
            self.listbox.selection_set(selection)
            self.listbox.see(selection)
        self._maj_info_frame()
        self._dessiner_timeline()

    def _ajouter_capture(self, cap):
        if cap["idx"] is not None:
            # une image déjà retenue est remplacée ; l'ordre reste chronologique (essentiel pour la fusion)
            self.captures = [c for c in self.captures if c["idx"] != cap["idx"]]
            self.captures.append(cap)
            self.captures.sort(key=lambda c: (c["idx"] is None, c["idx"] if c["idx"] is not None else 0))
        else:
            self.captures.append(cap)
        sel = self.captures.index(cap)
        self._reconstruire_liste(sel)
        self.modele_fusionne = None
        self.log(f"Capture enregistrée : {self._nom_capture(cap, sel + 1)}")

    def voir_capture_selectionnee(self):
        sel = self.listbox.curselection()
        if sel:
            c = self.captures[sel[0]]
            self._ouvrir_fenetre_o3d(c["pcd"], f"Capture isolée — {self._nom_capture(c, sel[0] + 1)}")

    def aller_a_capture_selectionnee(self):
        sel = self.listbox.curselection()
        if sel and self.source_mode == "bag":
            idx = self.captures[sel[0]]["idx"]
            if idx is not None:
                self._arreter_lecture()
                self._aller_a(idx)

    def supprimer_capture_selectionnee(self):
        sel = self.listbox.curselection()
        if not sel:
            return
        c = self.captures.pop(sel[0])
        self._reconstruire_liste(min(sel[0], len(self.captures) - 1))
        self.log(f"Supprimé : {self._nom_capture(c, sel[0] + 1)}")

    def vider_captures(self):
        self.captures.clear()
        self.modele_fusionne = None
        self.resultat_cad = None
        self.progress["value"] = 0
        self._reconstruire_liste()
        self.log("Captures vidées.")

    # ------------------------------------------------------------------ fusion, CAD, export

    def lancer_fusion(self):
        if self.is_fusing:
            return
        if len(self.captures) < 2:
            messagebox.showinfo("Fusion", "Prenez au moins 2 captures de l'objet.")
            return

        self.is_fusing = True
        self.progress["value"] = 0
        nuages = [c["pcd"] for c in self.captures]  # déjà dans l'ordre chronologique
        params = {
            "voxel_mm": self.var_voxel.get(),
            "fitness_min": self.var_fitness.get(),
            "use_global_ransac": self.var_ransac.get(),
            "fermeture_boucle": self.var_loop_closure.get(),
            "consensus_global": self.var_consensus.get(),
            "colorer_par_vue": self.var_debug_colors.get(),
        }
        self.log(f"Démarrage fusion GICP de {len(nuages)} vues (voxel={params['voxel_mm']:.2f} mm)...")

        def on_progress(pct, msg):
            self.root.after(0, lambda: self.progress.configure(value=pct))
            self.root.after(0, lambda: self.var_status.set(msg))

        def worker():
            try:
                modele, rapports = fusionner_captures(nuages, progress_cb=on_progress, **params)

                def done():
                    self.modele_fusionne = modele
                    self.resultat_cad = None
                    self.is_fusing = False
                    self.progress["value"] = 100
                    for r in rapports:
                        self.log(r)
                    self.var_status.set(f"Fusion terminée : {len(modele.points)} points.")
                    self._ouvrir_fenetre_o3d(modele, "Objet 3D Fusionné")

                self.root.after(0, done)
            except Exception as exc:
                message = str(exc)  # `exc` est supprimée à la sortie du except : on garde une copie

                def fail(message=message):
                    self.is_fusing = False
                    self.log(f"Erreur fusion : {message}")
                    messagebox.showerror("Erreur de fusion", message)
                self.root.after(0, fail)

        threading.Thread(target=worker, daemon=True).start()

    def recaler_sur_cad(self):
        if self.is_registering:
            return
        if self.modele_fusionne is None:
            messagebox.showinfo("Recalage CAD", "Lancez d'abord la fusion des captures.")
            return
        chemin = filedialog.askopenfilename(
            title="Modèle 3D (CAD) de l'objet",
            filetypes=[("Maillage 3D", "*.stl *.obj *.ply *.off"), ("Tous les fichiers", "*.*")])
        if not chemin:
            return
        unite = "mm" if messagebox.askyesno(
            "Unité du modèle CAD", "Le modèle CAD est-il en millimètres ?\n\nOui : millimètres. Non : mètres.") else "m"

        self.is_registering = True
        self.progress["value"] = 0
        scan = self.modele_fusionne
        voxel_mm = float(np.clip(self.var_voxel.get() * 1.5, 0.5, 2.0))
        self.log(f"Recalage CAD : {os.path.basename(chemin)} ({unite}), voxel {voxel_mm:.2f} mm...")

        def on_progress(pct, msg):
            self.root.after(0, lambda: self.progress.configure(value=pct))
            self.root.after(0, lambda: self.var_status.set(msg))

        def worker():
            try:
                mesh, cad_pcd = charger_modele_cad(chemin, unite=unite, voxel_mm=voxel_mm)
                res = recaler_scan_sur_cad(scan, cad_pcd, voxel_mm=voxel_mm, progress_cb=on_progress)
                self.root.after(0, self._fin_recalage_cad, mesh, cad_pcd, scan, res, chemin)
            except Exception as exc:
                message = str(exc)

                def fail(message=message):
                    self.is_registering = False
                    self.log(f"Erreur recalage CAD : {message}")
                    messagebox.showerror("Recalage CAD impossible", message)
                self.root.after(0, fail)

        threading.Thread(target=worker, daemon=True).start()

    def _fin_recalage_cad(self, mesh, cad_pcd, scan, res, chemin_cad):
        self.is_registering = False
        self.resultat_cad = res
        diag = res["contraintes"]
        self.log(
            f"CAD : recouvrement {res['fitness'] * 100:.0f} %, RMSE {res['rmse_mm']:.2f} mm, "
            f"médiane {res['mediane_mm']:.2f} mm, P95 {res['p95_mm']:.2f} mm, "
            f"{res['pct_sous_05mm']:.0f} % des points < 0,5 mm."
        )
        avertissements = []
        if diag["ratio"] < 0.1:
            avertissements.append(
                f"Pose mal contrainte (indice {diag['ratio']:.2f}) : la surface vue est trop plane/lisse, "
                f"glissement possible surtout en {diag['mode_faible']}. Filmez une zone avec plus de relief."
            )
        if res["ambigu"]:
            avertissements.append(
                "Une pose très différente donne un score quasi identique (symétrie ou surface trop "
                "générique) : le résultat peut être faux. Vérifiez visuellement, ou fournissez une pose "
                "initiale (position approximative de l'objet)."
            )
        if res["fitness"] < 0.4:
            avertissements.append("Faible recouvrement scan↔CAD : le modèle CAD ne correspond peut-être pas à l'objet.")
        for a in avertissements:
            self.log("⚠ " + a)
        self.var_status.set(f"Recalage CAD terminé : RMSE {res['rmse_mm']:.2f} mm.")
        self.progress["value"] = 100

        mesh_vis = o3d.geometry.TriangleMesh(mesh)
        mesh_vis.paint_uniform_color([0.72, 0.72, 0.75])
        scan_vis = colorier_par_distance_cad(scan, cad_pcd, res["T_scan_vers_cad"], plage_mm=1.0)
        self._ouvrir_fenetre_o3d([mesh_vis, scan_vis], "Scan (bleu→rouge = 0→1 mm d'écart) sur le CAD")

        if avertissements:
            messagebox.showwarning("Recalage CAD — à vérifier", "\n\n".join(avertissements))
        if messagebox.askyesno("Exporter la pose ?", "Enregistrer la pose estimée (matrices 4x4) ?"):
            self._exporter_pose_cad(res, scan, chemin_cad)

    def _exporter_pose_cad(self, res, scan, chemin_cad):
        base = os.path.splitext(os.path.basename(chemin_cad))[0]
        chemin = filedialog.asksaveasfilename(
            title="Enregistrer la pose", defaultextension=".txt",
            filetypes=[("Pose (texte)", "*.txt")], initialfile=f"pose_{base}.txt")
        if not chemin:
            return
        T_sc = res["T_scan_vers_cad"].copy()
        T_cc = res["T_cad_dans_camera"].copy()
        T_sc[:3, 3] *= 1000.0
        T_cc[:3, 3] *= 1000.0
        with open(chemin, "w", encoding="utf-8") as f:
            f.write("# Repère caméra = repère caméra de la 1re image retenue (Z devant, X droite, Y bas). Translations en mm.\n")
            f.write("# T_cad_dans_camera : pose de l'objet (repère CAD) vue par la caméra\n")
            np.savetxt(f, T_cc, fmt="%.6f")
            f.write("# T_scan_vers_cad : transforme les points du scan (repère caméra) dans le repère CAD\n")
            np.savetxt(f, T_sc, fmt="%.6f")
            f.write(f"# rmse_mm={res['rmse_mm']:.3f} recouvrement={res['fitness']:.3f} "
                    f"contraintes={res['contraintes']['ratio']:.3f} ambigu={res['ambigu']}\n")
        aligne = o3d.geometry.PointCloud(scan)
        aligne.transform(res["T_scan_vers_cad"])
        aligne.scale(1000.0, center=(0.0, 0.0, 0.0))
        o3d.io.write_point_cloud(os.path.splitext(chemin)[0] + "_scan_aligne_mm.ply", aligne, write_ascii=False)
        self.log(f"Pose exportée : {chemin} (+ scan aligné en mm)")

    def voir_modele_fusionne(self):
        if self.modele_fusionne is None:
            messagebox.showinfo("Aperçu 3D", "Lancez d'abord la fusion des captures.")
            return
        if self.var_export_mesh.get():
            mesh = reconstruire_maillage_ball_pivoting(self.modele_fusionne, self.var_voxel.get())
            self._ouvrir_fenetre_o3d(mesh, "Maillage Ball-Pivoting Fusionné")
        else:
            self._ouvrir_fenetre_o3d(self.modele_fusionne, "Nuage 3D Fusionné")

    def exporter_ply(self):
        pcd = self.modele_fusionne
        if pcd is None or len(pcd.points) == 0:
            messagebox.showinfo("Export .PLY", "Aucun modèle fusionné disponible à exporter.")
            return
        chemin = filedialog.asksaveasfilename(
            title="Enregistrer le modèle 3D fusionné", defaultextension=".ply",
            filetypes=[("Fichier PLY (millimètres)", "*.ply")], initialfile="objet_fusionne.ply")
        if not chemin:
            return
        if self.var_export_mesh.get():
            mesh = reconstruire_maillage_ball_pivoting(pcd, self.var_voxel.get())
            mesh.scale(1000.0, center=(0.0, 0.0, 0.0))
            ok = o3d.io.write_triangle_mesh(chemin, mesh, write_ascii=False)
            nb_elem = f"{len(mesh.triangles)} triangles"
        else:
            pcd_mm = o3d.geometry.PointCloud(pcd)
            pcd_mm.scale(1000.0, center=(0.0, 0.0, 0.0))
            ok = o3d.io.write_point_cloud(chemin, pcd_mm, write_ascii=False)
            nb_elem = f"{len(pcd_mm.points)} points"
        if ok:
            self.log(f"Exporté en mm : {chemin} ({nb_elem})")
            self.var_status.set(f"Enregistré : {os.path.basename(chemin)}")
        else:
            messagebox.showerror("Export .PLY", "Impossible d'écrire le fichier .ply.")

    def _ouvrir_fenetre_o3d(self, geoms, titre):
        if not isinstance(geoms, (list, tuple)):
            geoms = [geoms]
        vis = o3d.visualization.Visualizer()
        fenetre_creee = False
        try:
            fenetre_creee = vis.create_window(window_name=titre, width=960, height=720)
            if not fenetre_creee:
                raise RuntimeError("Open3D n'a pas pu créer le contexte graphique Windows.")
            opt = vis.get_render_option()
            if opt is None:
                raise RuntimeError("Open3D n'a pas pu initialiser le rendu 3D.")
            opt.background_color = np.asarray([0.08, 0.09, 0.11])
            opt.point_size = 3.0
            for g in geoms:
                vis.add_geometry(g)
            vis.add_geometry(o3d.geometry.TriangleMesh.create_coordinate_frame(size=0.02))
            vis.run()
        except Exception as exc:
            message = f"Fenêtre 3D indisponible : {exc}"
            self.log(message)
            self.var_status.set(message)
            messagebox.showwarning("Aperçu 3D indisponible",
                                   f"{message}\n\nLa fusion et l'export PLY restent disponibles.")
        finally:
            if fenetre_creee:
                try:
                    vis.destroy_window()
                except Exception as exc:
                    self.log(f"Fermeture de la fenêtre Open3D impossible : {exc}")

    def _on_close(self):
        self.arreter_camera()
        self._liberer_bag()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = ScanL515App(root)
    root.mainloop()