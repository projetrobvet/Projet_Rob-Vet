"""Recalage ICP et orchestration d'un essai complet de simulation caméra."""
import os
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


def gpu_icp_status():
    try:
        import torch
    except (ImportError, OSError) as error:
        return False, (
            f"PyTorch CUDA indisponible ({error}). Installez ou réparez les "
            "dépendances avec `pip install -r requirements-gpu.txt`."
        )
    try:
        available = torch.cuda.is_available()
    except RuntimeError as error:
        return False, f"Initialisation CUDA impossible : {error}"
    if not available:
        return False, "PyTorch ne détecte aucun GPU CUDA avec le pilote actuel."
    return True, ""


def _require_torch_cuda():
    try:
        import torch
    except ImportError as error:
        raise RuntimeError(
            "Le recalage GPU nécessite PyTorch CUDA. Installez-le avec "
            "`pip install -r requirements-gpu.txt`."
        ) from error
    if not torch.cuda.is_available():
        raise RuntimeError(
            "Aucun GPU CUDA disponible pour le recalage. "
            "Choisissez le processeur ou vérifiez le pilote NVIDIA."
        )
    return torch



def _gpu_voxel_and_normals(torch, points_np, voxel_size, k=30, orient_towards_origin=False):
    """Sous-échantillonnage voxel et estimation des normales par PCA sur GPU CUDA."""
    device = torch.device("cuda")
    pts = torch.as_tensor(points_np, dtype=torch.float32, device=device)

    voxel_coords = torch.floor(pts / voxel_size).to(torch.int64)
    _, inverse_indices = torch.unique(voxel_coords, dim=0, return_inverse=True)
    n_voxels = int(inverse_indices.max().item()) + 1

    down_pts = torch.zeros((n_voxels, 3), dtype=torch.float32, device=device)
    counts = torch.zeros((n_voxels, 1), dtype=torch.float32, device=device)
    down_pts.index_add_(0, inverse_indices, pts)
    counts.index_add_(0, inverse_indices, torch.ones((len(pts), 1), dtype=torch.float32, device=device))
    down_pts = down_pts / counts.clamp_min(1.0)

    k_eff = min(k, len(down_pts))
    dists = torch.cdist(down_pts, down_pts)
    _, knn_idx = torch.topk(dists, k=k_eff, largest=False, dim=1)
    neighbors = down_pts[knn_idx]
    centered = neighbors - neighbors.mean(dim=1, keepdim=True)
    cov = centered.transpose(1, 2) @ centered
    _, eigvecs = torch.linalg.eigh(cov)
    normals = eigvecs[:, :, 0]

    if orient_towards_origin:
        flip = (normals * (-down_pts)).sum(dim=1, keepdim=True) < 0
        normals = torch.where(flip, -normals, normals)

    return down_pts, normals


def _gpu_surface_distances_mm(torch, query_points_m, mesh, transform_model_to_scan, n_samples=120000):
    """Calcule la distance point-à-surface en mm sur GPU (remplace RaycastingScene CPU)."""
    device = torch.device("cuda")
    sampled_surf = mesh.sample_points_uniformly(number_of_points=n_samples)
    surf_pts = torch.as_tensor(np.asarray(sampled_surf.points), dtype=torch.float32, device=device)
    T = torch.as_tensor(transform_model_to_scan, dtype=torch.float32, device=device)
    surf_pts = surf_pts @ T[:3, :3].T + T[:3, 3]

    q_pts = torch.as_tensor(query_points_m, dtype=torch.float32, device=device)
    dists_m, _ = _gpu_nearest(torch, q_pts, surf_pts, batch_size=4096)
    return (dists_m * 1e3).cpu().numpy()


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


def _gpu_nearest(torch, points, targets, batch_size=2048):
    distances = []
    indices = []
    for start in range(0, len(points), batch_size):
        batch_distances = torch.cdist(points[start:start + batch_size], targets)
        batch_minimum, batch_indices = batch_distances.min(dim=1)
        distances.append(batch_minimum)
        indices.append(batch_indices)
    return torch.cat(distances), torch.cat(indices)


def _gpu_icp(
    torch,
    source,
    target,
    target_normals,
    max_correspondence_distance,
    initial_transform,
    max_iteration,
    robust_kernel=None,
    evaluation_distance=None,
):
    transform = torch.as_tensor(
        initial_transform, dtype=source.dtype, device=source.device
    )
    identity = torch.eye(3, dtype=source.dtype, device=source.device)
    diagonal = torch.diag(
        torch.tensor(
            [1e-8, 1e-8, 1e-8, 1e-6, 1e-6, 1e-6],
            dtype=source.dtype,
            device=source.device,
        )
    )

    for _ in range(max_iteration):
        aligned = source @ transform[:3, :3].T + transform[:3, 3]
        distances, indices = _gpu_nearest(torch, aligned, target)
        inliers = distances <= max_correspondence_distance
        if int(inliers.sum().item()) < 6:
            break
        points = aligned[inliers]
        matched = target[indices[inliers]]
        normals = target_normals[indices[inliers]]
        residual = ((points - matched) * normals).sum(dim=1)
        jacobian = torch.cat(
            (torch.linalg.cross(points, normals, dim=1), normals), dim=1
        )
        weights = torch.ones_like(residual)
        if robust_kernel is not None:
            normalized = residual / robust_kernel
            weights = (1 - normalized.square()).clamp_min(0).square()
        active = weights > 1e-8
        if int(active.sum().item()) < 6:
            break
        jacobian = jacobian[active]
        residual = residual[active]
        weights = weights[active]
        weighted_jacobian = jacobian * weights.sqrt()[:, None]
        normal_matrix = weighted_jacobian.T @ weighted_jacobian + diagonal
        right_hand_side = -(jacobian.T @ (weights * residual))
        update = torch.linalg.solve(normal_matrix, right_hand_side)

        omega = update[:3]
        angle = torch.linalg.vector_norm(omega)
        x, y, z = omega.unbind()
        skew = torch.stack((
            torch.stack((x * 0, -z, y)),
            torch.stack((z, y * 0, -x)),
            torch.stack((-y, x, z * 0)),
        ))
        safe_angle = angle.clamp_min(1e-8)
        sine_scale = torch.where(
            angle < 1e-4, 1 - angle.square() / 6, torch.sin(angle) / safe_angle
        )
        cosine_scale = torch.where(
            angle < 1e-4,
            0.5 - angle.square() / 24,
            (1 - torch.cos(angle)) / safe_angle.square(),
        )
        rotation = identity + sine_scale * skew + cosine_scale * (skew @ skew)
        delta = torch.eye(4, dtype=source.dtype, device=source.device)
        delta[:3, :3] = rotation
        delta[:3, 3] = update[3:]
        transform = delta @ transform
        if float(torch.linalg.vector_norm(update).item()) < 1e-7:
            break

    aligned = source @ transform[:3, :3].T + transform[:3, 3]
    distances, _ = _gpu_nearest(torch, aligned, target)
    inliers = distances <= (
        max_correspondence_distance
        if evaluation_distance is None
        else evaluation_distance
    )
    fitness = float(inliers.float().mean().item())
    rmse = (
        float(distances[inliers].square().mean().sqrt().item())
        if bool(inliers.any().item())
        else float("inf")
    )
    return transform.cpu().numpy(), fitness, rmse


def _gpu_multistart(scan, model, voxel, n_starts, seed, progression=None):
    torch = _require_torch_cuda()
    coarse_voxel = voxel * 1.5
    source, _ = _gpu_voxel_and_normals(torch, np.asarray(scan.points), coarse_voxel)
    target, target_normals = _gpu_voxel_and_normals(torch, np.asarray(model.points), coarse_voxel)
    if len(source) < 30 or len(target) < 30:
        raise ValueError(
            "La taille des voxels est trop élevée pour ce modèle ou ce scan. "
            "Réduisez la taille des voxels dans les réglages ICP."
        )
    scan_center = source.mean(dim=0).cpu().numpy()
    model_center = target.mean(dim=0).cpu().numpy()
    rng = np.random.default_rng(seed)
    candidates = []
    for index in range(n_starts):
        rotation = np.eye(3) if index == 0 else _random_rotation(rng, 180.0)
        initial = np.eye(4)
        initial[:3, :3] = rotation
        initial[:3, 3] = model_center - rotation @ scan_center
        transform, fitness, rmse = _gpu_icp(
            torch,
            source,
            target,
            target_normals,
            voxel * 4,
            initial,
            max_iteration=30,
            evaluation_distance=voxel * 1.5,
        )
        candidates.append((fitness, -rmse, transform))
        if progression:
            progression(index + 1)
    candidates.sort(key=lambda candidate: (candidate[0], candidate[1]), reverse=True)
    return [candidate[2] for candidate in candidates[:5]]


def _gpu_refine(scan, model, voxel, initial_transform):
    torch = _require_torch_cuda()
    device = torch.device("cuda")
    fine_voxel = voxel / 2
    source, _ = _gpu_voxel_and_normals(torch, np.asarray(scan.points), fine_voxel)
    target, target_normals = _gpu_voxel_and_normals(torch, np.asarray(model.points), fine_voxel)
    transform = initial_transform
    for threshold, iterations in (
        (voxel * 3, 50),
        (voxel * 1.5, 50),
        (voxel * 0.75, 100),
    ):
        transform, _, _ = _gpu_icp(
            torch,
            source,
            target,
            target_normals,
            threshold,
            transform,
            max_iteration=iterations,
            robust_kernel=threshold,
        )

    aligned = source @ torch.as_tensor(
        transform[:3, :3], dtype=source.dtype, device=device
    ).T + torch.as_tensor(transform[:3, 3], dtype=source.dtype, device=device)
    distances, _ = _gpu_nearest(torch, aligned, target)
    match_threshold = voxel * 1.5
    inliers = distances <= match_threshold
    metrics = {
        "fitness": float(inliers.float().mean().item()),
        "rmse_mm": (
            float(distances[inliers].square().mean().sqrt().item()) * 1e3
            if bool(inliers.any().item())
            else float("inf")
        ),
        "p95_mm": float(torch.quantile(distances, 0.95).item()) * 1e3,
        "match_threshold_mm": match_threshold * 1e3,
    }
    return np.linalg.inv(transform), metrics


def _register_gpu(scan, model, voxel, n_starts, seed, progression=None):
    _require_torch_cuda()
    if len(scan.points) < 30 or len(model.points) < 30:
        raise ValueError("Le recalage ICP nécessite au moins 30 points dans chaque nuage.")
    candidates = _gpu_multistart(
        scan, model, voxel, n_starts, seed, progression
    )
    best = None
    for initial_transform in candidates:
        transform, metrics = _gpu_refine(scan, model, voxel, initial_transform)
        score = metrics["fitness"] - metrics["rmse_mm"] / 3
        if best is None or score > best[0]:
            best = (score, transform, metrics)
    if best is None:
        raise RuntimeError("Le recalage ICP GPU n'a pas produit de pose exploitable.")
    return best[1], best[2]


def register(
    scan,
    model,
    voxel,
    n_starts=30,
    seed=0,
    progression=None,
    compute_backend="gpu",
):
    """Aligne le scan caméra sur le modèle et retourne la pose modèle-vers-caméra."""
    o3d = _require_open3d()
    if len(scan.points) < 30 or len(model.points) < 30:
        raise ValueError("Le recalage ICP nécessite au moins 30 points dans chaque nuage.")
    if compute_backend == "gpu":
        return _register_gpu(scan, model, voxel, n_starts, seed, progression)
    if compute_backend != "cpu":
        raise ValueError("Le backend ICP doit être « cpu » ou « gpu ».")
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


def recaler_scan_fichier(
    mesh,
    chemin_scan,
    unite,
    voxel_mm,
    n_starts,
    compute_backend="gpu",
    progression=None,
):
    """Recale un nuage PLY/PCD sur le maillage, dont les coordonnées sont en mm."""
    o3d = _require_open3d()
    facteurs = {"m": 1.0, "cm": 1e-2, "mm": 1e-3}
    if unite not in facteurs:
        raise ValueError("L'unité du nuage doit être m, cm ou mm.")
    if not os.path.isfile(chemin_scan):
        raise ValueError(f"Fichier de scan introuvable : {chemin_scan}")
    if os.path.splitext(chemin_scan)[1].lower() not in (".ply", ".pcd"):
        raise ValueError("Format de scan non géré : choisissez un fichier .ply ou .pcd.")
    if voxel_mm <= 0 or n_starts < 1:
        raise ValueError("La taille des voxels et le nombre de départs ICP doivent être positifs.")

    scan_lu = o3d.io.read_point_cloud(chemin_scan)
    if scan_lu.is_empty():
        raise ValueError(f"Le fichier ne contient aucun nuage lisible : {chemin_scan}")
    points = np.asarray(scan_lu.points)
    points = points[np.isfinite(points).all(axis=1)] * facteurs[unite]
    if len(points) < 30:
        raise ValueError(
            "Le scan doit contenir au moins 30 points 3D valides après filtrage."
        )
    scan = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
    model = mesh.sample_points_poisson_disk(60000)
    if len(model.points) < 30:
        raise ValueError("Le modèle contient trop peu de points pour le recalage ICP.")

    started = time.perf_counter()
    voxel = voxel_mm * 1e-3

    def update_search(completed_starts):
        if progression:
            percentage = int(85 * completed_starts / n_starts)
            progression(
                percentage,
                f"Recherche ICP — départ {completed_starts}/{n_starts}",
            )

    model_to_scan, metrics = register(
        scan,
        model,
        voxel,
        n_starts=n_starts,
        progression=update_search,
        compute_backend=compute_backend,
    )
    aligned_scan = o3d.geometry.PointCloud(scan)
    aligned_scan.transform(np.linalg.inv(model_to_scan))

    if compute_backend == "gpu":
        distances_mm = _gpu_surface_distances_mm(_require_torch_cuda(), points, mesh, model_to_scan)
    else:
        transformed_mesh = o3d.geometry.TriangleMesh(mesh)
        transformed_mesh.transform(model_to_scan)
        scene = o3d.t.geometry.RaycastingScene()
        scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(transformed_mesh))
        distances_mm = scene.compute_distance(o3d.core.Tensor(points.astype(np.float32))).numpy() * 1e3
    matched = distances_mm <= metrics["match_threshold_mm"]

    if progression:
        progression(100, "Recalage du scan terminé")
    return {
        "source": "fichier",
        "file_name": os.path.basename(chemin_scan),
        "compute_backend": compute_backend,
        "fitness": metrics["fitness"],
        "rmse_mm": metrics["rmse_mm"],
        "p95_mm": metrics["p95_mm"],
        "match_threshold_mm": metrics["match_threshold_mm"],
        "surface_match_rate": float(np.mean(matched)),
        "surface_mean_mm": float(np.mean(distances_mm)),
        "surface_p95_mm": float(np.percentile(distances_mm, 95)),
        "n_scan": len(points),
        "elapsed_seconds": time.perf_counter() - started,
        "scan_points_mm": np.asarray(aligned_scan.points) * 1e3,
        "camera_scan_points_mm": points * 1e3,
        "matched_mask": matched,
        "model_points_mm": np.asarray(mesh.vertices) * 1e3,
        "model_triangles": np.asarray(mesh.triangles),
    }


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
        if roi.selected_triangles is None:
            triangle_centers = vertices[triangles].mean(axis=1)
            selected_triangles = np.flatnonzero(
                points_dans_roi(triangle_centers, roi)
            )
        else:
            selected_triangles = np.asarray(
                roi.selected_triangles, dtype=np.int64
            )
            if selected_triangles.ndim != 1:
                raise ValueError(
                    "La sélection caméra contient des triangles invalides. "
                    "Refaites le cadrage sur le modèle."
                )
            selected_triangles = np.unique(selected_triangles)
            if (len(selected_triangles) == 0
                    or np.any(selected_triangles < 0)
                    or np.any(selected_triangles >= len(triangles))):
                raise ValueError(
                    "La sélection caméra contient des triangles invalides. "
                    "Refaites le cadrage sur le modèle."
                )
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
            roi_mesh if roi is not None and roi.selected_triangles is not None else mesh,
            center,
            config,
            rng,
            roi=roi,
        )
        if roi is not None and roi.selected_triangles is None:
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
            compute_backend=config.compute_backend,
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

        if config.compute_backend == "gpu":
            surface_distances = _gpu_surface_distances_mm(
                _require_torch_cuda(), np.asarray(scan.points), roi_mesh, estimated
            )
        else:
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
            "compute_backend": config.compute_backend,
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
