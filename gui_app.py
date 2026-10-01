"""Interface utilisateur du pipeline final DICOM -> STL.

Ce module contient le GUI principal et la logique finale de traitement.
Il affiche de façon explicite à l’utilisateur :
- l’étape actuelle,
- le pourcentage de progression,
- le temps estimé restant,
- l’état global du traitement.
"""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ai_tools import debug_ai_outputs, find_valid_ai_mask, run_total_segmentator
from dicom_tools import debug_dicom_summary, load_volume, validate_dicom_input
from diagnostic_visual import create_diagnostic_views, open_diagnostic_folder
from stl_tools import mask_to_stl, nifti_to_mask, nifti_to_stl, open_visualizer, threshold_segmentation

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DICOM_DIR = BASE_DIR / "DICOM"
DEFAULT_OUTPUT_DIR = BASE_DIR / "sortie"
DEFAULT_OUTPUT_STL = DEFAULT_OUTPUT_DIR / "os_patient.stl"


class App(tk.Tk):
    """Fenêtre principale du pipeline.

    Elle regroupe l’interface utilisateur, les étapes de traitement et le suivi
    d’avancement en temps réel.
    """

    def __init__(self) -> None:
        super().__init__()
        self.title("Segmentation osseuse automatisée")
        self.geometry("820x620")
        self.minsize(820, 620)
        self.resizable(False, False)

        self.status_var = tk.StringVar(value="Prêt")
        self.eta_var = tk.StringVar(value="ETA : --")
        self.step_status = []
        self.log_lines = []
        self._worker = None
        self._running = False

        self._build_ui()
        self._reset_steps()

    def _build_ui(self) -> None:
        """Construit la partie interface du programme."""
        frame = ttk.Frame(self, padding=18)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="Segmentation osseuse automatisée", font=("Segoe UI", 12, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 12)
        )

        ttk.Label(frame, text="Dossier DICOM :").grid(row=1, column=0, sticky="w")
        self.entry_dicom = ttk.Entry(frame, width=62)
        self.entry_dicom.grid(row=1, column=1, padx=(8, 8), pady=6)
        self.entry_dicom.insert(0, str(DEFAULT_DICOM_DIR))
        ttk.Button(frame, text="Choisir", command=self._browse_dicom).grid(row=1, column=2)

        ttk.Label(frame, text="Sortie STL :").grid(row=2, column=0, sticky="w")
        self.entry_output = ttk.Entry(frame, width=62)
        self.entry_output.grid(row=2, column=1, padx=(8, 8), pady=6)
        self.entry_output.insert(0, str(DEFAULT_OUTPUT_STL))
        ttk.Button(frame, text="Enregistrer", command=self._browse_output).grid(row=2, column=2)

        ttk.Label(frame, text="Seuil min HU :").grid(row=3, column=0, sticky="w")
        self.entry_min = ttk.Entry(frame, width=18)
        self.entry_min.grid(row=3, column=1, sticky="w", padx=(8, 0), pady=6)
        self.entry_min.insert(0, "200")

        ttk.Label(frame, text="Seuil max HU :").grid(row=3, column=2, sticky="w", padx=(18, 0))
        self.entry_max = ttk.Entry(frame, width=18)
        self.entry_max.grid(row=3, column=3, sticky="w", padx=(8, 0), pady=6)
        self.entry_max.insert(0, "3000")

        self.steps_frame = ttk.LabelFrame(frame, text="Étapes du traitement")
        self.steps_frame.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(14, 10))

        self.step_vars = []
        for i in range(5):
            label = ttk.Label(self.steps_frame, text="")
            label.pack(fill="x", padx=12, pady=4)
            self.step_vars.append(label)

        self.log_frame = ttk.LabelFrame(frame, text="Journal détaillé")
        self.log_frame.grid(row=5, column=0, columnspan=4, sticky="nsew", pady=(0, 10))
        self.log_text = tk.Text(self.log_frame, height=8, wrap="word", state="disabled", bg="#f7f7f7")
        self.log_text.pack(fill="both", expand=True, padx=8, pady=8)

        self.progress = ttk.Progressbar(frame, orient="horizontal", length=620, mode="determinate")
        self.progress.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(4, 8))

        ttk.Label(frame, textvariable=self.status_var, foreground="#1a5f99").grid(
            row=7, column=0, columnspan=3, sticky="w"
        )
        ttk.Label(frame, textvariable=self.eta_var, foreground="#2d7d32").grid(
            row=7, column=3, sticky="e"
        )

        self.launch_button = ttk.Button(frame, text="Lancer la conversion", command=self._run_pipeline)
        self.launch_button.grid(row=8, column=0, columnspan=4, pady=(20, 8), sticky="ew")

    def _reset_steps(self) -> None:
        """Réinitialise l’état visuel des étapes."""
        steps = [
            "1. Vérification du dossier DICOM",
            "2. Chargement de la série CT",
            "3. Analyse IA / segmentation",
            "4. Conversion du masque vers STL",
            "5. Ouverture du résultat",
        ]
        for index, label in enumerate(self.step_vars):
            label.config(text=f"[{index + 1}/5] {steps[index]}  → en attente")
            label.config(foreground="#555555")

    def _append_log(self, message: str) -> None:
        """Ajoute un message au journal visible dans la fenêtre GUI."""
        self.log_lines.append(message)
        self.log_text.configure(state="normal")
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state="disabled")
        self.update_idletasks()

    def _set_step(self, step_index: int, state: str, detail: str) -> None:
        """Met à jour une étape spécifique avec son état."""
        if step_index < 0 or step_index >= len(self.step_vars):
            return
        step_text = f"[{step_index + 1}/5] {state}  → {detail}"
        self.step_vars[step_index].config(text=step_text)
        self.step_vars[step_index].config(foreground="#0b5fa5")
        self._append_log(step_text)
        self.update_idletasks()

    def _browse_dicom(self) -> None:
        """Ouvre la boîte de dialogue pour choisir un dossier DICOM."""
        folder = filedialog.askdirectory(initialdir=str(DEFAULT_DICOM_DIR), title="Choisir le dossier DICOM")
        if folder:
            self.entry_dicom.delete(0, tk.END)
            self.entry_dicom.insert(0, folder)

    def _browse_output(self) -> None:
        """Ouvre la fenêtre pour choisir le chemin de sortie STL."""
        file_path = filedialog.asksaveasfilename(
            defaultextension=".stl",
            initialdir=str(DEFAULT_OUTPUT_DIR),
            initialfile="os_patient.stl",
            filetypes=[("Fichier STL", "*.stl")],
            title="Enregistrer le fichier STL",
        )
        if file_path:
            self.entry_output.delete(0, tk.END)
            self.entry_output.insert(0, file_path)

    def _set_progress(self, percent: float, message: str, eta_seconds: float | None = None) -> None:
        """Met à jour la barre de progression et le message principal."""
        self.progress["value"] = max(0.0, min(100.0, percent))
        self.status_var.set(message)
        self.eta_var.set(f"ETA : {max(0, int(eta_seconds))} s" if eta_seconds is not None else "ETA : --")
        self.update_idletasks()

    def _estimate_runtime(self, step_index: int, total_steps: int, elapsed: float) -> int:
        """Estime le temps restant pour une étape donnée."""
        if step_index <= 0 or elapsed <= 0:
            return 0
        remaining_steps = total_steps - step_index
        mean_step = elapsed / step_index
        return int(max(0.0, remaining_steps * mean_step))

    def _run_pipeline(self) -> None:
        """Lance la chaîne complète DICOM -> STL dans un thread séparé."""
        if self._running:
            return

        dicom_dir = self.entry_dicom.get().strip()
        output_path = self.entry_output.get().strip()

        if not dicom_dir or not os.path.isdir(dicom_dir):
            messagebox.showerror("Erreur", "Choisissez un dossier DICOM valide.")
            return

        try:
            min_hu = float(self.entry_min.get())
            max_hu = float(self.entry_max.get())
        except ValueError:
            messagebox.showerror("Erreur", "Les seuils HU doivent être des nombres valides.")
            return

        if not output_path:
            output_path = str(DEFAULT_OUTPUT_STL)

        self._running = True
        self.launch_button.config(state="disabled")
        self._reset_steps()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state="disabled")
        self.log_lines = []

        self._worker = threading.Thread(
            target=self._pipeline_worker,
            args=(dicom_dir, output_path, min_hu, max_hu),
            daemon=True,
        )
        self._worker.start()

    def _pipeline_worker(self, dicom_dir: str, output_path: str, min_hu: float, max_hu: float) -> None:
        """Travail réel du pipeline, hors du thread principal Tkinter."""
        start = time.time()
        total_steps = 5

        try:
            self.after(0, self._set_step, 0, "Vérification DICOM", "en cours")
            self.after(0, self._append_log, "[INFO] Début du traitement: vérification du dossier DICOM.")
            self.after(0, self._set_progress, 5, "Vérification du dossier DICOM...", 5)
            if not validate_dicom_input(dicom_dir):
                raise ValueError("Le dossier ne contient pas de fichiers DICOM exploitables.")
            summary = debug_dicom_summary(dicom_dir)
            print("DICOM SUMMARY:", summary)
            self.after(0, self._append_log, f"[INFO] DICOM validé: {summary.get('dcm_count')} fichiers, série={summary.get('series_description')}")
            self.after(0, self._set_step, 0, "Vérification DICOM", "ok")

            elapsed = time.time() - start
            self.after(0, self._set_step, 1, "Chargement CT", "en cours")
            self.after(0, self._append_log, "[INFO] Chargement du volume DICOM en cours.")
            self.after(0, self._set_progress, 20, "Chargement du volume DICOM...", self._estimate_runtime(1, total_steps, elapsed))
            volume = load_volume(dicom_dir)
            self.after(0, self._append_log, "[INFO] Volume CT chargé avec succès.")
            self.after(0, self._set_step, 1, "Chargement CT", "terminé")

            elapsed = time.time() - start
            self.after(0, self._set_step, 2, "Segmentation IA", "en cours")
            self.after(0, self._append_log, "[INFO] Tentative de segmentation IA via TotalSegmentator.")
            self.after(0, self._set_progress, 40, "Analyse IA avec TotalSegmentator...", self._estimate_runtime(2, total_steps, elapsed))
            ai_output_dir = DEFAULT_OUTPUT_DIR / "ai_segmentation"
            ai_output_dir.mkdir(parents=True, exist_ok=True)
            ai_output = run_total_segmentator(dicom_dir, ai_output_dir, fast=True, verbose=True)
            print("AI OUTPUT DIR:", ai_output)
            self.after(0, self._append_log, f"[INFO] Sortie IA détectée: {ai_output}")

            if ai_output:
                debug_info = debug_ai_outputs(ai_output)
                print("AI DEBUG:", debug_info)
                self.after(0, self._append_log, f"[INFO] Diagnostic IA: {debug_info}")
                candidate = find_valid_ai_mask(ai_output)
                if candidate is not None:
                    self.after(0, self._set_step, 2, "Segmentation IA", "masque valide")
                    self.after(0, self._set_step, 3, "Conversion STL", "en cours")
                    self.after(0, self._append_log, f"[INFO] Masque IA valide trouvé: {candidate}")
                    self.after(0, self._set_progress, 70, "Conversion du masque IA vers STL...", 12)
                    diagnostic_mask = nifti_to_mask(candidate)
                    stl_file = nifti_to_stl(candidate, output_path)
                    self.after(0, self._append_log, f"[INFO] STL IA exporté: {stl_file}")
                    self.after(0, self._set_step, 3, "Conversion STL", "terminée")
                else:
                    raise ValueError("Le masque IA est vide ou invalide.")
            else:
                self.after(0, self._set_step, 2, "Segmentation IA", "fallback HU")
                self.after(0, self._set_step, 3, "Conversion STL", "en cours")
                self.after(0, self._append_log, "[WARN] Aucun masque IA valide, bascule sur la segmentation HU.")
                self.after(0, self._set_progress, 55, "Fallback sur segmentation HU...", 10)
                diagnostic_mask = threshold_segmentation(volume, min_hu=min_hu, max_hu=max_hu)
                stl_file = mask_to_stl(diagnostic_mask, output_path)
                self.after(0, self._append_log, f"[INFO] STL HU exporté: {stl_file}")
                self.after(0, self._set_step, 3, "Conversion STL", "terminée")

            diagnostic_dir = DEFAULT_OUTPUT_DIR / "diagnostic_visual"
            diagnostic_paths = create_diagnostic_views(
                volume,
                diagnostic_mask,
                stl_file,
                diagnostic_dir,
                source_label=Path(dicom_dir).name,
            )
            for diagnostic_path in diagnostic_paths:
                self.after(0, self._append_log, f"[INFO] Vue diagnostic: {diagnostic_path}")
            open_diagnostic_folder(diagnostic_dir)

            self.after(0, self._set_step, 4, "Ouverture", "en cours")
            self.after(0, self._append_log, "[INFO] Ouverture du résultat dans le visualiseur.")
            self.after(0, self._set_progress, 100, "Export terminé.", 0)
            opened = open_visualizer(stl_file)
            if opened:
                self.after(0, self._set_step, 4, "Ouverture", "terminée")
                self.after(0, self._append_log, "[INFO] Le STL a bien été ouvert dans un visualiseur.")
                self.after(0, messagebox.showinfo, "Succès", f"Fichier STL créé :\n{stl_file}\n\nOuvert dans un visualiseur disponible.")
            else:
                self.after(0, self._set_step, 4, "Ouverture", "visualiseur absent")
                self.after(0, self._append_log, "[WARN] Aucun visualiseur détecté. L’utilisateur doit ouvrir le STL manuellement.")
                self.after(0, messagebox.showinfo, "Succès", f"Fichier STL créé :\n{stl_file}\n\nAucun visualiseur détecté. Ouvrez-le manuellement.")
        except Exception as exc:
            self.after(0, self._set_progress, 0, "Erreur pendant le traitement.", 0)
            self.after(0, self._append_log, f"[ERROR] {exc}")
            self.after(0, self._finalize_error_state)
            self.after(0, messagebox.showerror, "Erreur", f"Le traitement a échoué :\n{exc}\n\nLe dépôt contient des fonctions de debug explicites pour isoler le problème.")
        finally:
            self.after(0, self._finalize_run)

    def _finalize_error_state(self) -> None:
        """Met l’interface en état d’erreur sans bloquer la fenêtre."""
        for index, label in enumerate(self.step_vars):
            text = label.cget("text")
            if "en cours" in text:
                label.config(text=text.replace("en cours", "erreur"), foreground="#b00020")

    def _finalize_run(self) -> None:
        """Restaure le bouton et l’état final après le traitement."""
        self._running = False
        self.launch_button.config(state="normal")
        self.status_var.set("Prêt")
        self.eta_var.set("ETA : --")


def main() -> None:
    """Point d’entrée principal du code GUI."""
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
