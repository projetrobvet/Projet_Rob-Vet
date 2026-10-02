"""Rob-Vet DICOM threshold-to-STL application running inside 3D Slicer."""

import logging
import os

import qt
import slicer


class RobVetSlicerApplication(qt.QWidget):
    def __init__(self, parent=None):
        qt.QWidget.__init__(self, parent)
        self.volumeNode = None
        self.segmentationNode = None
        self.segmentID = None
        self.loadedModelNode = None
        self.updatingThreshold = False

        self.outputDirectory = os.path.join(os.path.dirname(__file__), "sortie")
        os.makedirs(self.outputDirectory, exist_ok=True)

        self._buildUi()
        self.thresholdTimer = qt.QTimer(self)
        self.thresholdTimer.setSingleShot(True)
        self.thresholdTimer.setInterval(350)
        self.thresholdTimer.connect("timeout()", self.applyThreshold)
        self._setStep(0, "En attente", "Choisis un dossier DICOM.")

    def _buildUi(self):
        root = qt.QVBoxLayout(self)

        title = qt.QLabel("ROB-VET  /  SEGMENTATION CT")
        title.setStyleSheet("font-size: 18px; font-weight: bold; padding: 4px 0;")
        root.addWidget(title)

        dicomRow = qt.QHBoxLayout()
        self.dicomPath = qt.QLineEdit()
        self.dicomPath.setPlaceholderText("Dossier contenant les fichiers DICOM")
        self.dicomBrowseButton = qt.QPushButton("Choisir")
        self.dicomLoadButton = qt.QPushButton("Charger la série CT")
        dicomRow.addWidget(self.dicomPath, 1)
        dicomRow.addWidget(self.dicomBrowseButton)
        dicomRow.addWidget(self.dicomLoadButton)
        root.addLayout(dicomRow)

        volumeRow = qt.QHBoxLayout()
        volumeRow.addWidget(qt.QLabel("Volume CT :"))
        self.volumeSelector = slicer.qMRMLNodeComboBox()
        self.volumeSelector.nodeTypes = ["vtkMRMLScalarVolumeNode"]
        self.volumeSelector.noneEnabled = True
        self.volumeSelector.addEnabled = False
        self.volumeSelector.removeEnabled = False
        self.volumeSelector.setMRMLScene(slicer.mrmlScene)
        volumeRow.addWidget(self.volumeSelector, 1)
        root.addLayout(volumeRow)

        thresholdGroup = qt.QGroupBox("Seuil HU interactif")
        thresholdLayout = qt.QGridLayout(thresholdGroup)
        self.minimumHU = self._makeHUControl(200)
        self.maximumHU = self._makeHUControl(3000)
        thresholdLayout.addWidget(qt.QLabel("Minimum (HU)"), 0, 0)
        thresholdLayout.addWidget(self.minimumHU, 0, 1)
        thresholdLayout.addWidget(qt.QLabel("Maximum (HU)"), 1, 0)
        thresholdLayout.addWidget(self.maximumHU, 1, 1)
        thresholdLayout.addWidget(qt.QLabel("Lissage de surface"), 2, 0)
        self.smoothingFactor = qt.QDoubleSpinBox()
        self.smoothingFactor.setRange(0.0, 1.0)
        self.smoothingFactor.setSingleStep(0.1)
        self.smoothingFactor.setValue(0.5)
        self.smoothingFactor.setSuffix("  (0 = désactivé)")
        thresholdLayout.addWidget(self.smoothingFactor, 2, 1)
        root.addWidget(thresholdGroup)

        outputRow = qt.QHBoxLayout()
        outputRow.addWidget(qt.QLabel("STL de sortie :"))
        self.outputPath = qt.QLineEdit(os.path.join(self.outputDirectory, "os_patient.stl"))
        self.outputBrowseButton = qt.QPushButton("Enregistrer sous")
        outputRow.addWidget(self.outputPath, 1)
        outputRow.addWidget(self.outputBrowseButton)
        root.addLayout(outputRow)

        self.stepsGroup = qt.QGroupBox("Étapes du traitement")
        stepsLayout = qt.QVBoxLayout(self.stepsGroup)
        self.stepLabels = []
        for labelText in (
            "1. Vérification et import DICOM",
            "2. Sélection du volume CT",
            "3. Seuillage HU et aperçu 3D",
            "4. Export et ouverture du STL",
        ):
            label = qt.QLabel(labelText + "  - en attente")
            stepsLayout.addWidget(label)
            self.stepLabels.append(label)
        root.addWidget(self.stepsGroup)

        self.progress = qt.QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)

        self.statusLabel = qt.QLabel("Prêt")
        self.statusLabel.setWordWrap(True)
        root.addWidget(self.statusLabel)

        self.logText = qt.QTextEdit()
        self.logText.setReadOnly(True)
        self.logText.setMinimumHeight(105)
        root.addWidget(self.logText, 1)

        actionRow = qt.QHBoxLayout()
        self.applyButton = qt.QPushButton("Appliquer le seuil / actualiser l'aperçu")
        self.saveSegmentationButton = qt.QPushButton("Enregistrer le masque")
        self.exportButton = qt.QPushButton("Créer le STL et l'ouvrir")
        actionRow.addWidget(self.applyButton, 2)
        actionRow.addWidget(self.saveSegmentationButton, 1)
        actionRow.addWidget(self.exportButton, 1)
        root.addLayout(actionRow)

        self.dicomBrowseButton.connect("clicked()", self.chooseDicomFolder)
        self.dicomLoadButton.connect("clicked()", self.loadDicomFolder)
        self.outputBrowseButton.connect("clicked()", self.chooseOutputFile)
        self.volumeSelector.connect("currentNodeChanged(vtkMRMLNode*)", self.onVolumeChanged)
        self.minimumHU.connect("valueChanged(double)", self.scheduleThresholdUpdate)
        self.maximumHU.connect("valueChanged(double)", self.scheduleThresholdUpdate)
        self.smoothingFactor.connect("valueChanged(double)", self.onSmoothingChanged)
        self.applyButton.connect("clicked()", self.applyThreshold)
        self.saveSegmentationButton.connect("clicked()", self.saveSegmentation)
        self.exportButton.connect("clicked()", self.exportAndOpenStl)
        self._setActionsEnabled(False)

    @staticmethod
    def _makeHUControl(value):
        control = qt.QSpinBox()
        control.setRange(-2000, 20000)
        control.setSingleStep(25)
        control.setValue(value)
        control.setSuffix(" HU")
        return control

    def chooseDicomFolder(self):
        directory = qt.QFileDialog.getExistingDirectory(
            slicer.util.mainWindow(), "Choisir le dossier de la série DICOM"
        )
        if directory:
            self.dicomPath.setText(directory)

    def chooseOutputFile(self):
        filePath, _ = qt.QFileDialog.getSaveFileName(
            slicer.util.mainWindow(),
            "Enregistrer le STL",
            self.outputPath.text,
            "Fichier STL (*.stl)",
        )
        if filePath:
            self.outputPath.setText(filePath)

    def loadDicomFolder(self):
        directory = self.dicomPath.text.strip()
        if not directory or not os.path.isdir(directory):
            slicer.util.errorDisplay("Choisis un dossier DICOM valide.")
            return

        self._setStep(0, "En cours", "Indexation des fichiers DICOM...")
        self.progress.setValue(5)
        slicer.app.processEvents()
        try:
            from DICOMLib import DICOMUtils

            loadedNodeIDs = []
            with DICOMUtils.TemporaryDICOMDatabase() as database:
                DICOMUtils.importDicom(directory, database)
                for patientUID in database.patients():
                    loadedNodeIDs.extend(DICOMUtils.loadPatientByUID(patientUID))

            volumeNodes = []
            for nodeID in loadedNodeIDs:
                node = slicer.mrmlScene.GetNodeByID(nodeID)
                if node and node.IsA("vtkMRMLScalarVolumeNode") and node.GetImageData():
                    volumeNodes.append(node)
            if not volumeNodes:
                raise ValueError("Aucun volume CT exploitable n'a été trouvé dans ce dossier.")

            self.volumeSelector.setCurrentNode(None)
            largestVolume = max(
                volumeNodes,
                key=lambda node: node.GetImageData().GetNumberOfPoints(),
            )
            self.volumeSelector.setCurrentNode(largestVolume)
            self._log(f"Volume chargé : {largestVolume.GetName()} ({len(volumeNodes)} volume(s)).")
            self._setStep(0, "Terminé", f"{len(volumeNodes)} volume(s) chargé(s).")
            self.progress.setValue(25)
        except Exception as exc:
            logging.exception("Échec de l'import DICOM")
            self._setStep(0, "Échec", str(exc))
            slicer.util.errorDisplay(f"Impossible de charger ce dossier DICOM :\n{exc}")

    def onVolumeChanged(self, volumeNode):
        self.volumeNode = volumeNode
        if self.segmentationNode and slicer.mrmlScene.IsNodePresent(self.segmentationNode):
            slicer.mrmlScene.RemoveNode(self.segmentationNode)
        self.segmentationNode = None
        self.segmentID = None

        if not volumeNode:
            self._setActionsEnabled(False)
            return

        self._setStep(1, "Terminé", volumeNode.GetName())
        self._log(f"Volume CT sélectionné : {volumeNode.GetName()}")
        self.progress.setValue(35)
        slicer.app.layoutManager().setLayout(slicer.vtkMRMLLayoutNode.SlicerLayoutFourUpView)
        slicer.util.setSliceViewerLayers(background=volumeNode)
        slicer.util.resetSliceViews()

        self.segmentationNode = slicer.mrmlScene.AddNewNodeByClass(
            "vtkMRMLSegmentationNode", f"{volumeNode.GetName()}_Threshold"
        )
        self.segmentationNode.CreateDefaultDisplayNodes()
        self.segmentationNode.SetReferenceImageGeometryParameterFromVolumeNode(volumeNode)
        segmentation = self.segmentationNode.GetSegmentation()
        self.segmentID = segmentation.AddEmptySegment("Bone", "Os", [0.42, 0.72, 0.50])
        segmentation.SetConversionParameter("Smoothing factor", str(self.smoothingFactor.value))
        self.segmentationNode.GetDisplayNode().SetVisibility2D(True)
        self.segmentationNode.GetDisplayNode().SetVisibility3D(True)
        self._setActionsEnabled(True)
        self.applyThreshold()

    def scheduleThresholdUpdate(self, _value=None):
        if self.volumeNode and self.segmentationNode:
            self.thresholdTimer.start()

    def onSmoothingChanged(self, _value=None):
        if not self.segmentationNode:
            return
        self.segmentationNode.GetSegmentation().SetConversionParameter(
            "Smoothing factor", str(self.smoothingFactor.value)
        )
        self.scheduleThresholdUpdate()

    def applyThreshold(self):
        if not self.volumeNode or not self.segmentationNode or not self.segmentID:
            return
        minimum = self.minimumHU.value
        maximum = self.maximumHU.value
        if minimum > maximum:
            self.statusLabel.setText("Le seuil minimum doit être inférieur ou égal au maximum.")
            return

        self.thresholdTimer.stop()
        self.updatingThreshold = True
        try:
            self.statusLabel.setText("Calcul du masque et de la surface 3D...")
            self.progress.setValue(55)
            slicer.app.processEvents()

            volumeArray = slicer.util.arrayFromVolume(self.volumeNode)
            mask = ((volumeArray >= minimum) & (volumeArray <= maximum)).astype("uint8")
            voxelCount = int(mask.sum())
            slicer.util.updateSegmentBinaryLabelmapFromArray(
                mask, self.segmentationNode, self.segmentID, self.volumeNode
            )

            displayNode = self.segmentationNode.GetDisplayNode()
            if voxelCount:
                self.segmentationNode.CreateClosedSurfaceRepresentation()
                displayNode.SetVisibility(True)
                displayNode.SetSegmentVisibility(self.segmentID, True)
                displayNode.SetVisibility3D(True)
                self.statusLabel.setText(
                    f"Masque actualisé : {voxelCount:,} voxels entre {minimum} et {maximum} HU."
                )
                self._setStep(2, "Terminé", f"{voxelCount:,} voxels; surface 3D actualisée.")
                self._log(f"Seuil appliqué : {minimum} à {maximum} HU, {voxelCount:,} voxels.")
            else:
                displayNode.SetVisibility3D(False)
                self.statusLabel.setText("Aucun voxel dans cette plage HU. Élargis le seuil.")
                self._setStep(2, "À vérifier", "Masque vide pour cette plage HU.")

            slicer.util.resetThreeDViews()
            self.progress.setValue(70)
        except Exception as exc:
            logging.exception("Échec du seuillage HU")
            self.statusLabel.setText(f"Échec du seuillage : {exc}")
            slicer.util.errorDisplay(f"Impossible de créer l'aperçu :\n{exc}")
        finally:
            self.updatingThreshold = False

    def saveSegmentation(self):
        if not self.segmentationNode:
            return
        suggested = os.path.join(self.outputDirectory, "os_patient.seg.nrrd")
        filePath, _ = qt.QFileDialog.getSaveFileName(
            slicer.util.mainWindow(), "Enregistrer le masque", suggested, "Segmentation (*.seg.nrrd)"
        )
        if not filePath:
            return
        if not filePath.lower().endswith(".seg.nrrd"):
            filePath += ".seg.nrrd"
        if not slicer.util.saveNode(self.segmentationNode, filePath):
            slicer.util.errorDisplay("L'enregistrement du masque a échoué.")
            return
        self._log(f"Masque enregistré : {filePath}")

    def exportAndOpenStl(self):
        if not self.segmentationNode or not self.segmentID:
            return
        if not self.segmentationNode.CreateClosedSurfaceRepresentation():
            slicer.util.errorDisplay("La surface 3D du segment n'a pas pu être créée.")
            return

        filePath = self.outputPath.text.strip()
        if not filePath:
            slicer.util.errorDisplay("Indique un chemin de sortie STL.")
            return
        if not filePath.lower().endswith(".stl"):
            filePath += ".stl"
            self.outputPath.setText(filePath)
        os.makedirs(os.path.dirname(filePath) or ".", exist_ok=True)

        try:
            self._setStep(3, "En cours", "Export du segment en STL...")
            self.progress.setValue(85)
            slicer.app.processEvents()

            modelNode = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLModelNode", "STL_export")
            segment = self.segmentationNode.GetSegmentation().GetSegment(self.segmentID)
            success = slicer.vtkSlicerSegmentationsModuleLogic.ExportSegmentToRepresentationNode(
                segment, modelNode
            )
            if not success or not modelNode.GetPolyData() or modelNode.GetPolyData().GetNumberOfPoints() == 0:
                slicer.mrmlScene.RemoveNode(modelNode)
                raise ValueError("Le masque est vide. Ajuste le seuil avant l'export.")
            if not slicer.util.saveNode(modelNode, filePath):
                slicer.mrmlScene.RemoveNode(modelNode)
                raise IOError("Slicer n'a pas pu écrire le STL.")

            slicer.mrmlScene.RemoveNode(modelNode)
            if self.loadedModelNode and slicer.mrmlScene.IsNodePresent(self.loadedModelNode):
                slicer.mrmlScene.RemoveNode(self.loadedModelNode)
            self.loadedModelNode = slicer.util.loadModel(filePath)
            self.loadedModelNode.SetName(os.path.basename(filePath))
            self.loadedModelNode.GetDisplayNode().SetColor(0.42, 0.72, 0.50)
            self.loadedModelNode.GetDisplayNode().SetVisibility(True)
            self.segmentationNode.GetDisplayNode().SetVisibility3D(False)
            slicer.util.resetThreeDViews()

            self.progress.setValue(100)
            self._setStep(3, "Terminé", f"STL créé et ouvert : {filePath}")
            self._log(f"STL créé et chargé dans la vue 3D : {filePath}")
            self.statusLabel.setText("Export terminé. Le STL est affiché dans la vue 3D de Slicer.")
        except Exception as exc:
            logging.exception("Échec de l'export STL")
            self._setStep(3, "Échec", str(exc))
            slicer.util.errorDisplay(f"L'export STL a échoué :\n{exc}")

    def _setStep(self, index, state, detail):
        if index < 0 or index >= len(self.stepLabels):
            return
        baseText = self.stepLabels[index].text.split("  - ")[0]
        self.stepLabels[index].setText(f"{baseText}  - {state} : {detail}")
        self.statusLabel.setText(detail)
        self._log(f"{baseText} : {state} - {detail}")

    def _setActionsEnabled(self, enabled):
        self.minimumHU.setEnabled(enabled)
        self.maximumHU.setEnabled(enabled)
        self.smoothingFactor.setEnabled(enabled)
        self.applyButton.setEnabled(enabled)
        self.saveSegmentationButton.setEnabled(enabled)
        self.exportButton.setEnabled(enabled)

    def _log(self, message):
        self.logText.append(message)


def showRobVetSlicerApplication():
    mainWindow = slicer.util.mainWindow()
    oldDock = mainWindow.findChild(qt.QDockWidget, "RobVetThresholdDock")
    if oldDock:
        mainWindow.removeDockWidget(oldDock)
        oldDock.deleteLater()

    dock = qt.QDockWidget("Rob-Vet | DICOM vers STL", mainWindow)
    dock.setObjectName("RobVetThresholdDock")
    dock.setMinimumWidth(420)
    dock.setWidget(RobVetSlicerApplication(dock))
    mainWindow.addDockWidget(qt.Qt.LeftDockWidgetArea, dock)
    dock.show()
    slicer.robVetThresholdDock = dock


showRobVetSlicerApplication()