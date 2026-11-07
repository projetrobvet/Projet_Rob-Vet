"""Recalage ICP et orchestration d'un essai complet de simulation caméra."""
import time

import numpy as np

from app.modules.simu_cam import (
    CameraConfig,
    CameraROI,
    _require_open3d,
    points_dans_roi,
    simuler_scan,
    valider_configuration,
)


def maillage_open3d(points, triangles):
    """Construit un maillage Open3D en mètres à partir de sommets en millimètres."""
    o3d = _require_open3d()
    points = np.asarray(points, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int32)
    if points.ndim != 2 or points.shape[1] != 3 or len(points) < 3:
        raise ValueError("Le modèle chargé ne contient pas assez de sommets 3D.")
    if triangles.ndim != 2 or triangles.shape[1] != 3 or len(triangles) < 1:
        raise ValueError("Le modèle chargé ne contient aucun triangle exploitable.")
    mesh = o3d.geometry.TriangleMesh(
        o3d.utility.Vector3dVector(points * 1e-3),
        o3d.utility.Vector3iVector(triangles),
    )
    if mesh.is_empty():
        raise ValueError("Le maillage chargé est vide ou invalide.")
    mesh.compute_vertex_normals()
    return mesh


def _random_rotation(rng, max_degrees):
    o3d = _require_open3d()
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    angle = np.radians(rng.uniform(0, max_degrees))
    return o3d.geometry.get_rotation_matrix_from_axis_angle(axis * angle)


def _multistart(scan, model, voxel, n_starts, seed, progression=None):
    o3d = _require_open3d()
    registration = o3d.pipelines.registration
    rng, coarse_voxel = np.random.default_rng(seed), voxel * 1.5

    def prepare(point_cloud):
        downsampled = point_cloud.voxel_down_sample(coarse_voxel)
        downsampled.estimate_normals(
            o3d.geometry.KDTreeSearchParamHybrid(radius=coarse_voxel * 3, max_nn=30)
        )
        return downsampled

    sampled_scan, sampled_model = prepare(scan), prepare(model)
    if len(sampled_scan.points) < 30 or len(sampled_model.points) < 30:
        raise ValueError(
            "La taille des voxels est trop élevée pour ce modèle ou ce scan. "
            "Réduisez la taille des voxels dans les réglages ICP."
        )
    scan_center = np.asarray(sampled_scan.points).mean(axis=0)
    model_center = np.asarray(sampled_model.points).mean(axis=0)
    candidates = []
    for index in range(n_starts):
        rotation = np.eye(3) if index == 0 else _random_rotation(rng, 180.0)
        transform = np.eye(4)
        transform[:3, :3] = rotation
        transform[:3, 3] = model_center - rotation @ scan_center
        result = registration.registration_icp(
            sampled_scan,
            sampled_model,
            voxel * 4,
            transform,
            registration.TransformationEstimationPointToPlane(),
            registration.ICPConvergenceCriteria(max_iteration=30),
        )
        evaluation = registration.evaluate_registration(
            sampled_scan, sampled_model, voxel * 1.5, result.transformation
        )
        candidates.append((
            evaluation.fitness,
            -evaluation.inlier_rmse,
            result.transformation,
        ))
        if progression:
            progression(index + 1)
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1]), reverse=True)
    return [candidate[2] for candidate in candidates[:5]]


def _refine(scan, model, voxel, initial_transform):
    o3d = _require_open3d()
    registration = o3d.pipelines.registration
    fine_voxel = voxel / 2
    sampled_scan = scan.voxel_down_sample(fine_voxel)
    sampled_scan.estimate_normals(
        o3d.geometry.KDTreeSearchParamHybrid(radius=fine_voxel * 4, max_nn=30)
    )
    sampled_model = model.voxel_down_sample(fine_voxel)
    sampled_model.estimate_normals(
        o3d.geometry.KDTreeSearchParamHybrid(radius=fine_voxel * 4, max_nn=30)
    )
    transform = initial_transform
    for threshold, iterations in (
        (voxel * 3, 50),
        (voxel * 1.5, 50),
        (voxel * 0.75, 100),
    ):
        result = registration.registration_icp(
            sampled_scan,
            sampled_model,
            threshold,
            transform,
            registration.TransformationEstimationPointToPlane(
                registration.TukeyLoss(k=threshold)
            ),
            registration.ICPConvergenceCriteria(max_iteration=iterations),
        )
        transform = result.transformation
    evaluation = registration.evaluate_registration(
        sampled_scan, sampled_model, voxel * 1.5, transform
    )
    distances = np.asarray(
        sampled_scan.transform(transform.copy()).compute_point_cloud_distance(sampled_model)
    )
    metrics = {
        "fitness": evaluation.fitness,
        "rmse_mm": evaluation.inlier_rmse * 1e3,
        "p95_mm": float(np.percentile(distances, 95)) * 1e3,
        "match_threshold_mm": voxel * 1.5 * 1e3,
    }
    return np.linalg.inv(transform), metrics


def register(scan, model, voxel, n_starts=30, seed=0, progression=None):
    """Aligne le scan caméra sur le modèle et retourne la pose modèle-vers-caméra."""
    o3d = _require_open3d()
    if len(scan.points) < 30 or len(model.points) < 30:
        raise ValueError("Le recalage ICP nécessite au moins 30 points dans chaque nuage.")
    scan = o3d.geometry.PointCloud(scan)
    scan.estimate_normals(
        o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2.5, max_nn=30)
    )
    scan.orient_normals_towards_camera_location(np.zeros(3))
    best = None
    for initial_transform in _multistart(
        scan, model, voxel, n_starts, seed, progression
    ):
        transform, metrics = _refine(scan, model, voxel, initial_transform)
        score = metrics["fitness"] - metrics["rmse_mm"] / 3
        if best is None or score > best[0]:
            best = (score, transform, metrics)
    if best is None:
        raise RuntimeError("L'ICP n'a pas produit de pose exploitable.")
    return best[1], best[2]


def _pose_error(estimated, ground_truth, points):
    estimated_points = (estimated[:3, :3] @ points.T).T + estimated[:3, 3]
    true_points = (ground_truth[:3, :3] @ points.T).T + ground_truth[:3, 3]
    distances = np.linalg.norm(estimated_points - true_points, axis=1)
    center = points.mean(axis=0)
    center_error = np.linalg.norm(
        estimated[:3, :3] @ center + estimated[:3, 3]
        - (ground_truth[:3, :3] @ center + ground_truth[:3, 3])
    )
    relative_rotation = ground_truth[:3, :3].T @ estimated[:3, :3]
    rotation_error = np.degrees(np.arccos(np.clip(
        (np.trace(relative_rotation) - 1) / 2, -1, 1
    )))
    return {
        "mean_mm": float(distances.mean() * 1e3),
        "centroid_mm": float(center_error * 1e3),
        "max_mm": float(distances.max() * 1e3),
        "rotation_deg": float(rotation_error),
    }


def simuler_et_recaler(mesh, config: CameraConfig, roi=None, progression=None):
    """Simule les acquisitions, exécute l'ICP et retourne le dernier scan recalé."""
    o3d = _require_open3d()
    valider_configuration(config)
    if roi is not None and not isinstance(roi, CameraROI):
        raise TypeError("La zone caméra doit être un objet CameraROI valide.")
    if roi is None:
        roi_mesh = mesh
    else:
        vertices = np.asarray(mesh.vertices)
        triangles = np.asarray(mesh.triangles)
        triangle_centers = vertices[triangles].mean(axis=1)
        selected_triangles = np.flatnonzero(points_dans_roi(triangle_centers, roi))
        if len(selected_triangles) < 10:
            raise ValueError(
                "La boîte caméra ne recouvre pas assez de triangles. "
                "Agrandissez-la ou repositionnez-la autour du modèle."
            )
        roi_mesh = o3d.geometry.TriangleMesh(
            o3d.utility.Vector3dVector(vertices),
            o3d.utility.Vector3iVector(triangles[selected_triangles]),
        )
        roi_mesh.compute_vertex_normals()
    model = roi_mesh.sample_points_poisson_disk(60000)
    if len(model.points) < 30:
        if roi is None:
            raise ValueError("Le modèle est trop petit pour préparer un nuage ICP.")
        raise ValueError(
            "La zone sélectionnée contient moins de 30 points du modèle. "
            "Élargissez le rectangle ou augmentez la marge."
        )
    center = np.asarray(model.points).mean(axis=0)
    model_points = np.asarray(model.points)
    rng = np.random.default_rng(config.seed)
    voxel = config.voxel_mm * 1e-3
    errors = []
    result = None

    for trial in range(config.trials):
        scan, ground_truth, n_hits, n_valid = simuler_scan(
            mesh, center, config, rng, roi=roi
        )
        if roi is not None:
            camera_to_model = np.linalg.inv(ground_truth)
            scan_points_model = (
                camera_to_model[:3, :3] @ np.asarray(scan.points).T
                + camera_to_model[:3, 3:4]
            ).T
            scan = scan.select_by_index(
                np.flatnonzero(points_dans_roi(scan_points_model, roi))
            )
            if len(scan.points) < 30:
                raise ValueError(
                    f"La caméra n'a produit que {len(scan.points)} points dans la zone. "
                    "Élargissez la sélection ou augmentez la résolution."
                )
        if progression:
            progression(
                int((trial + 0.1) * 100 / config.trials),
                f"Caméra simulée — essai {trial + 1}/{config.trials}",
            )
        started = time.perf_counter()

        def update_search(completed_starts):
            if progression:
                fraction = 0.1 + 0.75 * completed_starts / config.multistart_count
                percentage = int((trial + fraction) * 100 / config.trials)
                progression(
                    percentage,
                    f"Recherche ICP — essai {trial + 1}/{config.trials}, "
                    f"départ {completed_starts}/{config.multistart_count}",
                )

        estimated, metrics = register(
            scan,
            model,
            voxel,
            n_starts=config.multistart_count,
            seed=config.seed + trial,
            progression=update_search,
        )
        elapsed = time.perf_counter() - started
        pose = _pose_error(estimated, ground_truth, model_points)
        if progression:
            progression(
                int((trial + 0.9) * 100 / config.trials),
                f"Évaluation du recalage — essai {trial + 1}/{config.trials}",
            )

        aligned_model = o3d.geometry.PointCloud(model)
        aligned_model.transform(estimated)
        aligned_scan = o3d.geometry.PointCloud(scan)
        aligned_scan.transform(np.linalg.inv(estimated))

        transformed_mesh = o3d.geometry.TriangleMesh(roi_mesh)
        transformed_mesh.transform(estimated)
        scene = o3d.t.geometry.RaycastingScene()
        scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(transformed_mesh))
        surface_distances = scene.compute_distance(
            o3d.core.Tensor(np.asarray(scan.points, dtype=np.float32))
        ).numpy() * 1e3
        matched = surface_distances <= config.surface_tolerance_mm
        camera_to_model = np.linalg.inv(ground_truth)
        camera_points_in_model = (
            camera_to_model[:3, :3] @ np.asarray(scan.points).T
            + camera_to_model[:3, 3:4]
        ).T
        result = {
            "fitness": metrics["fitness"],
            "rmse_mm": metrics["rmse_mm"],
            "p95_mm": metrics["p95_mm"],
            "match_threshold_mm": metrics["match_threshold_mm"],
            "pose_mean_mm": pose["mean_mm"],
            "pose_centroid_mm": pose["centroid_mm"],
            "pose_max_mm": pose["max_mm"],
            "pose_rotation_deg": pose["rotation_deg"],
            "surface_match_rate": float(np.mean(matched)),
            "surface_mean_mm": float(np.mean(surface_distances)),
            "surface_p95_mm": float(np.percentile(surface_distances, 95)),
            "n_hits": n_hits,
            "n_valid": n_valid,
            "n_scan": len(scan.points),
            "elapsed_seconds": elapsed,
            "scan_points_mm": np.asarray(aligned_scan.points) * 1e3,
            "camera_scan_points_mm": camera_points_in_model * 1e3,
            "matched_mask": matched,
            "model_points_mm": np.asarray(roi_mesh.vertices) * 1e3,
            "model_triangles": np.asarray(roi_mesh.triangles),
            "trial": trial + 1,
        }
        errors.append(pose)
        if progression:
            percentage = int((trial + 1) * 100 / config.trials)
            progression(percentage, f"Essai ICP {trial + 1}/{config.trials} terminé")

    result["mean_pose_error_mm"] = float(np.mean([error["mean_mm"] for error in errors]))
    result["mean_rotation_error_deg"] = float(
        np.mean([error["rotation_deg"] for error in errors])
    )
    result["successful_trials"] = sum(error["mean_mm"] < 1.0 for error in errors)
    result["trials"] = config.trials
    return result
