"""Recalage et fusion de vues partielles d'un même objet."""

import numpy as np


def fusionner_vues(nuages, progression=None, voxel_m=0.004):
    """Aligne des nuages partiels avec FPFH/RANSAC puis raffine avec ICP."""
    nuages = [np.asarray(points, dtype=np.float64) for points in nuages]
    if not nuages:
        raise ValueError("Ajoutez au moins une vue avant de fusionner le scan.")
    if voxel_m <= 0:
        raise ValueError("La taille de voxel doit être positive.")
    for index, points in enumerate(nuages, start=1):
        if points.ndim != 2 or points.shape[1] != 3:
            raise ValueError(f"La vue {index} doit contenir des points N × 3.")
        points = points[np.isfinite(points).all(axis=1)]
        if len(points) < 30:
            raise ValueError(f"La vue {index} contient moins de 30 points valides.")
        nuages[index - 1] = points

    try:
        import open3d as o3d
    except ImportError as error:
        raise RuntimeError(
            "La fusion multi-vue nécessite Open3D. Installez-le avec "
            "`python -m pip install open3d`."
        ) from error

    registration = o3d.pipelines.registration

    def creer_nuage(points):
        cloud = o3d.geometry.PointCloud()
        cloud.points = o3d.utility.Vector3dVector(points)
        return cloud

    def preparer(cloud):
        sampled = cloud.voxel_down_sample(voxel_m)
        if len(sampled.points) < 30:
            raise ValueError(
                "Une vue contient trop peu de points après réduction. "
                "Rapprochez la caméra ou réduisez la ROI."
            )
        sampled.estimate_normals(
            o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_m * 2.5, max_nn=40)
        )
        features = registration.compute_fpfh_feature(
            sampled,
            o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_m * 5, max_nn=100),
        )
        return sampled, features

    fusion = creer_nuage(nuages[0])
    for index, points in enumerate(nuages[1:], start=2):
        source = creer_nuage(points)
        target = fusion
        source_down, source_features = preparer(source)
        target_down, target_features = preparer(target)
        seuil = voxel_m * 2
        global_result = registration.registration_ransac_based_on_feature_matching(
            source_down,
            target_down,
            source_features,
            target_features,
            True,
            seuil,
            registration.TransformationEstimationPointToPoint(False),
            3,
            [
                registration.CorrespondenceCheckerBasedOnEdgeLength(0.9),
                registration.CorrespondenceCheckerBasedOnDistance(seuil),
            ],
            registration.RANSACConvergenceCriteria(50000, 0.999),
        )
        if global_result.fitness < 0.10:
            raise ValueError(
                f"La vue {index} ne se recale pas sur les vues précédentes. "
                "Reprenez-la avec un angle plus proche et un recouvrement plus grand."
            )

        source_down.estimate_normals(
            o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_m * 2.5, max_nn=40)
        )
        target_down.estimate_normals(
            o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_m * 2.5, max_nn=40)
        )
        refined = registration.registration_icp(
            source_down,
            target_down,
            voxel_m * 2.5,
            global_result.transformation,
            registration.TransformationEstimationPointToPlane(
                registration.TukeyLoss(k=voxel_m * 2.5)
            ),
            registration.ICPConvergenceCriteria(max_iteration=80),
        )
        if refined.fitness < 0.10 or refined.inlier_rmse > voxel_m * 2.5:
            raise ValueError(
                f"Le recalage de la vue {index} est trop incertain. "
                "Reprenez-la en gardant davantage de surface commune."
            )

        source.transform(refined.transformation)
        fusion += source
        fusion = fusion.voxel_down_sample(voxel_m / 2)
        if progression:
            progression(index, len(nuages))

    return np.asarray(fusion.points)
