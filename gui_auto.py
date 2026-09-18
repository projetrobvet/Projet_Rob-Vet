import os
import shutil
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import numpy as np

try:
    import SimpleITK as sitk
    from skimage.measure import marching_cubes
    import trimesh
except ImportError as exc:
    raise SystemExit(
        "Installe les dépendances : pip install -r requirements.txt"
    ) from exc

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DICOM_DIR = BASE_DIR / "DICOM"
DEFAULT_OUTPUT_DIR = BASE_DIR / "sortie"
DEFAULT_OUTPUT_STL = DEFAULT_OUTPUT_DIR / "os_patient.stl"


def choose_directory(entry_widget):
    folder = filedialog.askdirectory(initialdir=str(DEFAULT_DICOM_DIR), title="Choisir le dossier DICOM")
    if folder:
        entry_widget.delete(0, tk.END)
        entry_widget.insert(0, folder)


def choose_output_file(entry_widget):
    file_path = filedialog.asksaveasfilename(
        defaultextension=".stl",
        initialdir=str(DEFAULT_OUTPUT_DIR),
        initialfile="os_patient.stl",
        filetypes=[("Fichier STL", "*.stl")],
        title="Enregistrer le fichier STL",
    )
    if file_path:
        entry_widget.delete(0, tk.END)
        entry_widget.insert(0, file_path)


def detect_total_segmentator():
    candidates = [
        "TotalSegmentator",
        "totalsegmentator",
        "TotalSegmentator.exe",
        "totalsegmentator.exe",
    ]

    for candidate in candidates:
        exe = shutil.which(candidate)
        if exe:
            return exe

    local_app_data = os.environ.get("LOCALAPPDATA")
    python_dirs = []
    if local_app_data:
        python_root = Path(local_app_data) / "Python"
        if python_root.exists():
            for item in python_root.iterdir():
                if item.is_dir():
                    scripts_dir = item / "Scripts"
                    if scripts_dir.exists():
                        python_dirs.append(scripts_dir)

    for scripts_dir in python_dirs:
        for candidate in candidates:
            exe_path = scripts_dir / candidate
            if exe_path.exists():
                return str(exe_path)

    python_cmd = shutil.which("python") or shutil.which("py")
    if python_cmd:
        try:
            result = subprocess.run([python_cmd, "-m", "totalsegmentator", "--help"], capture_output=True, text=True)
            if result.returncode == 0:
                return [python_cmd, "-m", "totalsegmentator"]
        except Exception:
            pass

    return None


def run_ai_segmentation(dicom_dir: str, output_dir: str, roi_subset=None):
    total_seg = detect_total_segmentator()
    if total_seg is None:
        return None

    env = os.environ.copy()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        python_root = Path(local_app_data) / "Python"
        if python_root.exists():
            for item in python_root.iterdir():
                if item.is_dir():
                    scripts_dir = item / "Scripts"
                    if scripts_dir.exists():
                        path_value = env.get("PATH", "")
                        if str(scripts_dir) not in path_value.split(os.pathsep):
                            env["PATH"] = str(scripts_dir) + os.pathsep + path_value

    try:
        cmd = []
        if isinstance(total_seg, list):
            cmd = total_seg + ["-i", dicom_dir, "-o", output_dir, "--fast"]
        else:
            cmd = [total_seg, "-i", dicom_dir, "-o", output_dir, "--fast"]

        # La version installée de TotalSegmentator ne reconnait pas les noms de groupe tels que
        # "vertebrae". Pour un usage stable, le plus sûr est de laisser le modèle tourner en mode
        # standard complet avec --fast et sans ROI subset, puis on traite ensuite les fichiers NIfTI
        # produits par organe.
        subprocess.run(cmd, check=True, env=env)

        generated = []
        for pattern in ("*.nii.gz", "*.nii"):
            generated.extend(Path(output_dir).rglob(pattern))

        if generated:
            return str(Path(output_dir))
    except Exception as exc:
        print(f"IA indisponible ou non configurée : {exc}")
    return None


def threshold_segmentation(dicom_dir: str, min_hu: float, max_hu: float):
    reader = sitk.ImageSeriesReader()
    series_ids = reader.GetGDCMSeriesIDs(dicom_dir)
    if not series_ids:
        raise ValueError("Aucun DICOM valide trouvé.")
    filenames = reader.GetGDCMSeriesFileNames(dicom_dir, series_ids[0])
    reader.SetFileNames(filenames)
    image = reader.Execute()
    arr = sitk.GetArrayFromImage(image)
    mask = (arr >= min_hu) & (arr <= max_hu)
    return mask.astype(np.uint8)


def mask_to_stl(mask, output_path: str):
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    verts, faces, _, _ = marching_cubes(mask.astype(np.float32), level=0.5)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.export(str(out))
    return str(out)


def open_in_slicer(stl_path: str):
    slicer_candidates = [
        r"C:\Program Files\Slicer 5.6.2\slicer.exe",
        r"C:\Program Files\Slicer 5.6.1\slicer.exe",
        r"C:\Program Files\Slicer 5.6.0\slicer.exe",
        r"C:\Program Files\Slicer 5.5.0\slicer.exe",
        r"C:\Program Files\Slicer 5.4.0\slicer.exe",
        r"C:\Program Files\Slicer 5.3.0\slicer.exe",
    ]
    for exe in slicer_candidates:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, str(stl_path)])
                return True
            except Exception:
                pass

    meshlab_candidates = [
        r"C:\Program Files\MeshLab\meshlab.exe",
        r"C:\Program Files (x86)\MeshLab\meshlab.exe",
        r"C:\Program Files\VCG\MeshLab\meshlab.exe",
        r"C:\Program Files (x86)\VCG\MeshLab\meshlab.exe",
    ]
    for exe in meshlab_candidates:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, str(stl_path)])
                return True
            except Exception:
                pass

    try:
        os.startfile(str(stl_path))
        return True
    except Exception:
        return False


def nifti_to_stl_from_ai(nifti_path: str, output_path: str):
    source = Path(nifti_path)
    candidates = []
    if source.is_dir():
        for pattern in ("*.nii.gz", "*.nii"):
            candidates.extend(sorted(source.rglob(pattern), key=lambda p: str(p).lower()))
    else:
        candidates = [source]
        base = source.parent
        if base.exists():
            for pattern in ("*.nii.gz", "*.nii"):
                for file in sorted(base.rglob(pattern), key=lambda p: str(p).lower()):
                    if file != source:
                        candidates.append(file)

    bone_keywords = (
        "vertebrae_",
        "rib_",
        "sternum",
        "skull",
        "sacrum",
        "scapula_",
        "clavicula_",
        "humerus_",
        "femur_",
        "hip_",
        "pelvis",
        "mandible",
        "maxilla",
        "tibia_",
        "fibula_",
        "ulna_",
        "radius_",
        "patella_",
        "os_",
    )

    bone_candidates = []
    for candidate in candidates:
        name = candidate.name.lower()
        if any(keyword in name for keyword in bone_keywords):
            bone_candidates.append(candidate)

    if not bone_candidates:
        bone_candidates = candidates

    last_error = None
    combined_mask = None
    valid_count = 0
    print(f"NIfTI debug -> dossier/selection: {nifti_path}")
    print(f"  fichiers candidats trouvés: {len(candidates)}")
    print(f"  fichiers osseux retenus: {len(bone_candidates)}")

    for candidate in bone_candidates:
        try:
            image = sitk.ReadImage(str(candidate))
            arr = sitk.GetArrayFromImage(image)
            if arr.size == 0:
                print(f"  {candidate.name}: fichier vide")
                last_error = f"{candidate}: fichier vide"
                continue

            unique_values = np.unique(arr)
            non_zero = unique_values[unique_values > 0]
            nonzero_count = int(np.count_nonzero(arr))
            print(f"  {candidate.name}: unique={unique_values[:15].tolist()}, count={unique_values.size}, nonzero={nonzero_count}")
            if non_zero.size == 0:
                print(f"  {candidate.name}: aucun label non nul trouvé")
                last_error = f"{candidate}: aucun label non nul trouvé"
                continue

            mask = arr > 0
            if not np.any(mask):
                last_error = f"{candidate}: aucun voxel segmenté"
                continue

            valid_count += 1
            if combined_mask is None:
                combined_mask = mask.astype(np.uint8)
            else:
                combined_mask |= mask.astype(np.uint8)
        except Exception as exc:
            last_error = f"{candidate}: {exc}"
            print(f"  {candidate.name}: erreur de lecture -> {exc}")
            continue

    if valid_count == 0 or combined_mask is None or not np.any(combined_mask):
        raise ValueError(
            "Le fichier NIfTI généré ne contient pas de structure segmentée exploitable. "
            f"Dernier diagnostic: {last_error or 'aucune sortie osseuse valide trouvée'}"
        )

    stl_file = mask_to_stl(combined_mask, output_path)
    return stl_file


def run_process():
    dicom_dir = entry_dicom.get().strip()
    output_path = entry_output.get().strip()

    if not dicom_dir or not os.path.isdir(dicom_dir):
        messagebox.showerror("Erreur", "Choisissez un dossier DICOM valide.")
        return

    if not output_path:
        output_path = str(DEFAULT_OUTPUT_STL)

    try:
        min_hu = float(entry_min.get())
        max_hu = float(entry_max.get())
    except ValueError:
        messagebox.showerror("Erreur", "Les seuils doivent être des nombres.")
        return

    try:
        status_var.set("Analyse IA ou segmentation en cours...")
        root.update_idletasks()

        ai_output_dir = DEFAULT_OUTPUT_DIR / "ai_segmentation"
        ai_output_dir.mkdir(parents=True, exist_ok=True)
        ai_output = run_ai_segmentation(dicom_dir, str(ai_output_dir))

        if ai_output:
            status_var.set("Conversion IA vers STL...")
            root.update_idletasks()
            try:
                stl_file = nifti_to_stl_from_ai(ai_output, output_path)
                status_var.set("Résultat IA généré")
            except Exception as exc:
                print(f"Conversion IA impossible, fallback sur seuil HU: {exc}")
                status_var.set("Fallback sur le seuil osseux")
                root.update_idletasks()
                mask = threshold_segmentation(dicom_dir, min_hu, max_hu)
                stl_file = mask_to_stl(mask, output_path)
                status_var.set("Segmentation finale exportée")
        else:
            status_var.set("Fallback sur le seuil osseux")
            root.update_idletasks()
            mask = threshold_segmentation(dicom_dir, min_hu, max_hu)
            stl_file = mask_to_stl(mask, output_path)
            status_var.set("Segmentation finale exportée")

        root.update_idletasks()
        opened = open_in_slicer(stl_file)
        if opened:
            messagebox.showinfo("Succès", f"STL créé :\n{stl_file}\n\nOuvert dans 3D Slicer / MeshLab.")
        else:
            messagebox.showinfo("Succès", f"STL créé :\n{stl_file}\n\nAucun visualiseur détecté. Ouvre-le manuellement.")
    except Exception as exc:
        messagebox.showerror(
            "Erreur",
            f"Le traitement a échoué :\n{exc}\n\n"
            "Diagnostic utile: vérifie si le fichier NIfTI contient bien des labels non nuls.\n"
            "Le log console affiche les labels uniques pour aider à localiser le problème."
        )
    finally:
        status_var.set("Prêt")


root = tk.Tk()
root.title("Segmentation ossseuse automatisée")
root.geometry("700x310")
root.resizable(False, False)

frame = ttk.Frame(root, padding=16)
frame.pack(fill="both", expand=True)

header = ttk.Label(frame, text="Segmentation osseuse automatisée", font=("Segoe UI", 12, "bold"))
header.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))

lbl_dicom = ttk.Label(frame, text="Dossier DICOM :")
lbl_dicom.grid(row=1, column=0, sticky="w")
entry_dicom = ttk.Entry(frame, width=60)
entry_dicom.grid(row=1, column=1, padx=(8, 8), pady=4)
entry_dicom.insert(0, str(DEFAULT_DICOM_DIR))
btn_dicom = ttk.Button(frame, text="Choisir", command=lambda: choose_directory(entry_dicom))
btn_dicom.grid(row=1, column=2)

lbl_output = ttk.Label(frame, text="Sortie STL :")
lbl_output.grid(row=2, column=0, sticky="w")
entry_output = ttk.Entry(frame, width=60)
entry_output.grid(row=2, column=1, padx=(8, 8), pady=4)
entry_output.insert(0, str(DEFAULT_OUTPUT_STL))
btn_output = ttk.Button(frame, text="Enregistrer", command=lambda: choose_output_file(entry_output))
btn_output.grid(row=2, column=2)

lbl_min = ttk.Label(frame, text="Seuil min HU :")
lbl_min.grid(row=3, column=0, sticky="w")
entry_min = ttk.Entry(frame, width=12)
entry_min.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=4)
entry_min.insert(0, "200")

lbl_max = ttk.Label(frame, text="Seuil max HU :")
lbl_max.grid(row=3, column=2, sticky="w", padx=(18, 0))
entry_max = ttk.Entry(frame, width=12)
entry_max.grid(row=3, column=3, sticky="w", padx=(8, 0), pady=4)
entry_max.insert(0, "3000")

run_btn = ttk.Button(frame, text="Convertir et visualiser", command=run_process)
run_btn.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(18, 8))

status_var = tk.StringVar(value="Prêt")
status_label = ttk.Label(frame, textvariable=status_var, foreground="#0b5fa5")
status_label.grid(row=5, column=0, columnspan=4, sticky="w")

root.mainloop()
