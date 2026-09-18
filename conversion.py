import os
import sys
import slicer
from DICOMLib import DICOMUtils

# 1. Configuration des chemins et paramètres
base_dir = os.path.dirname(os.path.abspath(__file__))
default_dicom_dir = os.path.join(base_dir, "DICOM")
default_output_path = os.path.join(base_dir, "sortie", "os_patient.stl")

# Sélection du dossier DICOM par l'utilisateur
try:
    from slicer import qt
except ImportError:
    import qt

# Choisir le dossier contenant les images DICOM
selected_dicom_dir = qt.QFileDialog.getExistingDirectory(
    None,
    "Choisir le dossier DICOM",
    default_dicom_dir,
)

if not selected_dicom_dir:
    print("Aucun dossier DICOM sélectionné. Arrêt du script.")
    sys.exit(0)

dicom_dir = selected_dicom_dir

# Choisir le fichier STL de sortie
selected_output_path, _ = qt.QFileDialog.getSaveFileName(
    None,
    "Enregistrer le fichier STL",
    default_output_path,
    "STL Files (*.stl)",
)

if not selected_output_path:
    print("Aucune destination de sortie sélectionnée. Arrêt du script.")
    sys.exit(0)

if not selected_output_path.lower().endswith(".stl"):
    selected_output_path += ".stl"

output_stl_path = selected_output_path

# Crée le dossier de sortie s'il n'existe pas
output_dir = os.path.dirname(output_stl_path)
if output_dir and not os.path.exists(output_dir):
    os.makedirs(output_dir, exist_ok=True)

threshold_min = 200.0  # Seuil minimal pour isoler l'os (Unités Hounsfield)
threshold_max = 3000.0 # Seuil maximal

print("--- Début de la conversion automatique ---")

# 2. Importation et chargement automatique du DICOM
with DICOMUtils.TemporaryDICOMDatabase() as db:
    DICOMUtils.importDicom(dicom_dir, db)
    patient_uids = db.patients()
    if not patient_uids:
        print("Erreur : Aucun fichier DICOM valide trouvé.")
        sys.exit(1)
        
    # Charge la série d'images principale dans la scène Slicer
    loaded_node_ids = DICOMUtils.loadPatientByUID(patient_uids[0])
    volume_node = slicer.mrmlScene.GetNodeByID(loaded_node_ids[0])

# 3. Création du nœud de segmentation
segmentation_node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode")
segmentation_node.CreateDefaultDisplayNodes()
segmentation_node.SetReferenceImageGeometryParameterFromVolumeNode(volume_node)

# 4. Application du filtre de seuillage (Threshold) pour l'extraction
segment_editor_widget = slicer.qMRMLSegmentEditorWidget()
segment_editor_widget.setMRMLScene(slicer.mrmlScene)
segment_editor_node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentEditorNode")
segment_editor_widget.setMRMLSegmentEditorNode(segment_editor_node)
segment_editor_widget.setSegmentationNode(segmentation_node)
segment_editor_widget.setSourceVolumeNode(volume_node)

# Ajouter un segment nommé "Os"
os_segment_id = segmentation_node.GetSegmentation().AddEmptySegment("Os")
segment_editor_widget.setCurrentSegmentID(os_segment_id)

# Appliquer l'effet de seuil
segment_editor_widget.setActiveEffectByName("Threshold")
effect = segment_editor_widget.activeEffect()
effect.setParameter("MinimumThreshold", str(threshold_min))
effect.setParameter("MaximumThreshold", str(threshold_max))
effect.self().onApply()

# Nettoyer l'éditeur de segment temporaire
segment_editor_widget.setSegmentationNode(None)
slicer.mrmlScene.RemoveNode(segment_editor_node)

# 5. Conversion et Exportation finale en fichier STL
segmentation_node.CreateClosedSurfaceRepresentation()
slicer.modules.segmentations.logic().ExportSegmentsToFiles(
    output_stl_path, 
    segmentation_node, 
    None, 
    "STL"
)

print(f"Succès ! Fichier STL enregistré sous : {output_stl_path}")
slicer.app.exit()
