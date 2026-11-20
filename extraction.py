import cv2
import os

video_path = "vertebres_video.mov"  
dossier_sortie = "images_pour_colmap"
images_par_seconde_voulues = 10

# Création du dossier 
os.makedirs(dossier_sortie, exist_ok=True)

# Lecture de la vidéo
cam = cv2.VideoCapture(video_path)
fps_video = round(cam.get(cv2.CAP_PROP_FPS))

if fps_video == 0:
    print("Impossible de lire la vidéo")
else:
    # Calcul de l'intervalle pour extraire 10 images par seconde
    frame_interval = max(1, fps_video // images_par_seconde_voulues)
    frame_count = 0
    saved_count = 0

    print(" Extraction en cours...")
    
    while True:
        ret, frame = cam.read()
        if not ret:
            break
        
        # Sauvegarde d'une image 
        if frame_count % frame_interval == 0:
            chemin_image = os.path.join(dossier_sortie, f"image_{saved_count:04d}.jpg")
            cv2.imwrite(chemin_image, frame)
            saved_count += 1
            
        frame_count += 1

    cam.release()
    print(f" {saved_count} images extraites dans le dossier '{dossier_sortie}'.")