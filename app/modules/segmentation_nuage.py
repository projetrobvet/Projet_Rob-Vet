"""Extraction d'un objet posé sur un fond plan à partir d'un nuage RGB-D."""

import numpy as np


def isoler_objet(
    points, tolerance_plan_m=0.003, distance_amas_m=0.008, exiger_plan=True
):
    """Retire le plan de support et conserve le plus grand amas restant.

    Les points et les distances sont exprimés en mètres. L'objet doit être
    séparé du fond plan et former l'amas 3D connecté le plus important.
    """
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise ValueError("Le nuage de points doit avoir la forme N × 3.")
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 100:
        raise ValueError("Pas assez de points pour isoler l'objet du fond.")
    if tolerance_plan_m <= 0 or distance_amas_m <= 0:
        raise ValueError("Les tolérances de segmentation doivent être positives.")

    try:
        import open3d as o3d
    except ImportError as error:
        raise RuntimeError(
            "L'extraction de l'objet nécessite Open3D. Installez-le avec "
            "`python -m pip install open3d`."
        ) from error

    cloud = o3d.geometry.PointCloud()
    cloud.points = o3d.utility.Vector3dVector(points)
    cloud = cloud.voxel_down_sample(voxel_size=0.0015)
    cloud, _ = cloud.remove_statistical_outlier(nb_neighbors=20, std_ratio=3.0)
    if len(cloud.points) < 100:
        raise ValueError("Le filtrage du bruit a supprimé trop de points.")

    _, indices_plan = cloud.segment_plane(
        distance_threshold=tolerance_plan_m,
        ransac_n=3,
        num_iterations=1000,
    )
    plan_detecte = len(indices_plan) >= max(30, int(len(cloud.points) * 0.05))
    if not plan_detecte and exiger_plan:
        raise ValueError(
            "Le fond plan n'a pas été détecté. Placez l'objet sur un support "
            "plan visible autour de l'objet."
        )

    sans_plan = (
        cloud.select_by_index(indices_plan, invert=True)
        if plan_detecte else cloud
    )
    if len(sans_plan.points) < 30:
        raise ValueError(
            "Le fond occupe presque tout le scan. Rapprochez ou recadrez l'objet."
        )

    labels = np.asarray(sans_plan.cluster_dbscan(
        eps=distance_amas_m,
        min_points=10,
        print_progress=False,
    ))
    ids, counts = np.unique(labels[labels >= 0], return_counts=True)
    if not len(ids):
        raise ValueError(
            "Aucun objet isolé détecté après retrait du fond. Vérifiez la distance "
            "à l'objet et la qualité de profondeur."
        )

    points_objet = np.asarray(
        sans_plan.select_by_index(np.flatnonzero(labels == ids[np.argmax(counts)]))
        .points
    )
    if len(points_objet) < 30:
        raise ValueError("L'objet extrait contient moins de 30 points valides.")
    return points_objet
