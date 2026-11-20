"""Conversion des images de profondeur OpenNI en nuage de points."""
import os
import posixpath
import sys
import sysconfig

import numpy as np


def nom_bibliotheque_openni(platform=None):
    """Nom de la bibliothèque native OpenNI2 pour la plateforme courante."""
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        return "OpenNI2.dll"
    if platform == "darwin":
        return "libOpenNI2.dylib"
    return "libOpenNI2.so"


def repertoires_runtime_openni(platform=None, multiarch=None):
    """Répertoires système usuels contenant le runtime OpenNI2."""
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux"):
        return None
    if multiarch is None:
        multiarch = sysconfig.get_config_var("MULTIARCH")

    directories = [
        os.environ.get("OPENNI2_REDIST64"),
        os.environ.get("OPENNI2_REDIST"),
    ]
    if multiarch:
        directories.extend((
            posixpath.join("/usr/lib", multiarch),
            posixpath.join("/lib", multiarch),
        ))
    directories.extend(("/lib", "/usr/lib", "/usr/local/lib", "/lib64", "."))
    return list(dict.fromkeys(directory for directory in directories if directory))


def profondeur_vers_points(depth_mm, calibration):
    """Projette une image de profondeur millimétrique en points caméra, en mètres."""
    depth = np.asarray(depth_mm, dtype=np.float32)
    if depth.ndim != 2 or not depth.size:
        raise ValueError("L'image de profondeur doit être une matrice 2D non vide.")

    height, width = depth.shape
    expected = (calibration.get("height"), calibration.get("width"))
    if expected != depth.shape:
        raise ValueError("La calibration ne correspond pas à la résolution de profondeur.")
    if all(key in calibration for key in ("fx", "fy", "cx", "cy")):
        fx, fy = float(calibration["fx"]), float(calibration["fy"])
        cx, cy = float(calibration["cx"]), float(calibration["cy"])
        if fx <= 0 or fy <= 0:
            raise ValueError("Les paramètres intrinsèques de la caméra sont invalides.")
    else:
        hfov = float(calibration["hfov_rad"])
        vfov = float(calibration["vfov_rad"])
        if not (0 < hfov < np.pi and 0 < vfov < np.pi):
            raise ValueError("Le pilote OpenNI n'a pas fourni un champ de vision valide.")
        fx = width / (2 * np.tan(hfov / 2))
        fy = height / (2 * np.tan(vfov / 2))
        cx, cy = (width - 1) / 2, (height - 1) / 2
    rows, columns = np.indices(depth.shape, dtype=np.float32)
    valid = np.isfinite(depth) & (depth > 0)
    z = depth[valid] * 1e-3
    x = (columns[valid] - cx) * z / fx
    y = (rows[valid] - cy) * z / fy
    return np.column_stack((x, y, z)).astype(np.float64, copy=False)


def mediane_profondeur(images_mm):
    """Réduit une séquence de profondeurs en rejetant les mesures temporelles atypiques."""
    images = np.asarray(images_mm, dtype=np.float32)
    if images.ndim != 3 or images.shape[0] < 1:
        raise ValueError("Les profondeurs doivent former une séquence d'images 2D.")

    valide = np.isfinite(images) & (images > 0)
    comptes = valide.sum(axis=0)
    triees = np.sort(np.where(valide, images, np.inf), axis=0)
    indices = np.minimum(comptes // 2, images.shape[0] - 1)
    mediane = np.take_along_axis(triees, indices[None, :, :], axis=0)[0]
    mediane[comptes < max(1, (images.shape[0] + 1) // 2)] = 0
    mediane[~np.isfinite(mediane)] = 0
    return mediane


def decouper_roi_profondeur(depth_mm, calibration, roi):
    """Découpe une ROI normalisée et ajuste les intrinsèques caméra."""
    depth = np.asarray(depth_mm, dtype=np.float32)
    if depth.ndim != 2 or not depth.size:
        raise ValueError("L'image de profondeur doit être une matrice 2D non vide.")
    if not all(key in calibration for key in ("fx", "fy", "cx", "cy")):
        raise ValueError("La ROI nécessite les intrinsèques de la caméra.")
    try:
        coordinates = np.asarray(roi, dtype=np.float64)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "Le rectangle ROI doit contenir quatre coordonnées finies."
        ) from error
    if coordinates.shape != (4,) or not np.isfinite(coordinates).all():
        raise ValueError("Le rectangle ROI doit contenir quatre coordonnées finies.")
    x0, y0, x1, y1 = coordinates
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("Le rectangle ROI doit se trouver dans l'image.")

    height, width = depth.shape
    left = max(0, min(width - 1, int(np.floor(x0 * width))))
    top = max(0, min(height - 1, int(np.floor(y0 * height))))
    right = max(left + 1, min(width, int(np.ceil(x1 * width))))
    bottom = max(top + 1, min(height, int(np.ceil(y1 * height))))
    if right - left < 16 or bottom - top < 16:
        raise ValueError("La ROI est trop petite; sélectionnez au moins 16 × 16 pixels.")

    cropped_calibration = dict(calibration)
    cropped_calibration.update({
        "width": right - left,
        "height": bottom - top,
        "cx": float(calibration["cx"]) - left,
        "cy": float(calibration["cy"]) - top,
    })
    return depth[top:bottom, left:right].copy(), cropped_calibration


def sauvegarder_nuage(points, chemin):
    """Enregistre le nuage en PLY dans le repère caméra et en mètres."""
    if os.path.splitext(chemin)[1].lower() != ".ply":
        raise ValueError("Le nuage issu de la Xtion doit être enregistré en .ply.")
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("Le nuage de points doit avoir la forme N × 3.")
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 30:
        raise ValueError("La profondeur capturée contient moins de 30 points valides.")

    try:
        import open3d as o3d
    except ImportError as error:
        raise RuntimeError(
            "La conversion en PLY nécessite Open3D. Installez-le avec "
            "`python -m pip install open3d`."
        ) from error

    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points)
    if not o3d.io.write_point_cloud(chemin, cloud):
        raise OSError(f"Impossible d'enregistrer le nuage de points : {chemin}")
    return chemin
