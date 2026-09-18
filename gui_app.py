import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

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


def browse_dicom():
    folder = filedialog.askdirectory(initialdir=str(DEFAULT_DICOM_DIR), title="Choisir le dossier DICOM")
    if folder:
        entry_dicom.delete(0, tk.END)
        entry_dicom.insert(0, folder)


def browse_output():
    filepath = filedialog.asksaveasfilename(
        defaultextension=".stl",
        initialfile="os_patient.stl",
        initialdir=str(DEFAULT_OUTPUT_DIR),
        title="Enregistrer le STL",
        filetypes=[("Fichier STL", "*.stl")],
    )
    if filepath:
        entry_output.delete(0, tk.END)
        entry_output.insert(0, filepath)


def load_volume(dicom_dir):
    reader = sitk.ImageSeriesReader()
    series_ids = reader.GetGDCMSeriesIDs(dicom_dir)
    if not series_ids:
        raise ValueError("Aucun ensemble DICOM valide trouvé.")
    filenames = reader.GetGDCMSeriesFileNames(dicom_dir, series_ids[0])
    reader.SetFileNames(filenames)
    img = reader.Execute()
    if img is None:
        raise ValueError("Échec de lecture du volume DICOM.")
    return img


def create_mask(volume, min_hu, max_hu):
    arr = sitk.GetArrayFromImage(volume)
    mask = (arr >= min_hu) & (arr <= max_hu)
    return mask.astype(np.uint8)


def mask_to_stl(mask, output_path):
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    verts, faces, _, _ = marching_cubes(mask.astype(np.float32), level=0.5)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.export(str(out))
    return str(out)


def open_with_slicer(stl_path):
    slicer_paths = [
        r"C:\Program Files\Slicer 5.6.2\slicer.exe",
        r"C:\Program Files\Slicer 5.6.1\slicer.exe",
        r"C:\Program Files\Slicer 5.6.0\slicer.exe",
        r"C:\Program Files\Slicer 5.5.0\slicer.exe",
        r"C:\Program Files\Slicer 5.4.0\slicer.exe",
    ]
    for exe in slicer_paths:
        if os.path.exists(exe):
            subprocess.Popen([exe, str(stl_path)])
            return True
    return False


def run_conversion():
    dicom_dir = entry_dicom.get().strip()
    output_path = entry_output.get().strip()
    try:
        min_hu = float(entry_min.get())
        max_hu = float(entry_max.get())
    except ValueError:
        messagebox.showerror("Erreur", "Les seuils doivent être numériques.")
        return

    if not dicom_dir or not os.path.isdir(dicom_dir):
        messagebox.showerror("Erreur", "Choisir un dossier DICOM valide.")
        return

    if not output_path:
        output_path = str(DEFAULT_OUTPUT_STL)

    try:
        status_var.set("Chargement du volume DICOM...")
        root.update_idletasks()
        volume = load_volume(dicom_dir)

        status_var.set("Segmentation osseuse en cours...")
        root.update_idletasks()
        mask = create_mask(volume, min_hu, max_hu)

        status_var.set("Export STL en cours...")
        root.update_idletasks()
        stl_file = mask_to_stl(mask, output_path)

        status_var.set("Ouverture du résultat...")
        root.update_idletasks()
        opened = open_with_slicer(stl_file)

        if opened:
            messagebox.showinfo("Succès", f"Fichier STL exporté :\n{stl_file}\n\nOuvert dans 3D Slicer.")
        else:
            messagebox.showinfo("Succès", f"Fichier STL exporté :\n{stl_file}\n\n3D Slicer non détecté. Ouvre-le manuellement.")
    except Exception as e:
        messagebox.showerror("Erreur", f"Impossible de traiter le dossier :\n{e}")
    finally:
        status_var.set("Prêt")


root = tk.Tk()
root.title("Convertisseur DICOM -> STL (Os)")
root.geometry("600x300")
root.resizable(False, False)

frm = ttk.Frame(root, padding=12)
frm.pack(fill="both", expand=True)

lbl = ttk.Label(frm, text="Segmentation osseuse", font=("Segoe UI", 12, "bold"))
lbl.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))

ttk.Label(frm, text="Dossier DICOM :").grid(row=1, column=0, sticky="w")
entry_dicom = ttk.Entry(frm, width=60)
entry_dicom.grid(row=1, column=1, padx=(8, 8), pady=4)
entry_dicom.insert(0, str(DEFAULT_DICOM_DIR))
btn_dicom = ttk.Button(frm, text="Parcourir", command=browse_dicom)
btn_dicom.grid(row=1, column=2)

ttk.Label(frm, text="Fichier STL :").grid(row=2, column=0, sticky="w")
entry_output = ttk.Entry(frm, width=60)
entry_output.grid(row=2, column=1, padx=(8, 8), pady=4)
entry_output.insert(0, str(DEFAULT_OUTPUT_STL))
btn_output = ttk.Button(frm, text="Enregistrer", command=browse_output)
btn_output.grid(row=2, column=2)

ttk.Label(frm, text="Min HU :").grid(row=3, column=0, sticky="w")
entry_min = ttk.Entry(frm, width=20)
entry_min.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=4)
entry_min.insert(0, "200")

ttk.Label(frm, text="Max HU :").grid(row=3, column=2, sticky="w", padx=(20, 0))
entry_max = ttk.Entry(frm, width=20)
entry_max.grid(row=3, column=3, sticky="w", padx=(8, 0), pady=4)
entry_max.insert(0, "3000")

run_btn = ttk.Button(frm, text="Convertir en STL", command=run_conversion)
run_btn.grid(row=4, column=0, columnspan=4, pady=(18, 8), sticky="ew")

status_var = tk.StringVar(value="Prêt")
status_label = ttk.Label(frm, textvariable=status_var, foreground="#1f5f8b")
status_label.grid(row=5, column=0, columnspan=4, sticky="w", pady=(6, 0))

root.mainloop()
