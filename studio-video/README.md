# Studio vidéo Mission Vacances, moteur de montage

Moteur qui tourne sur le PC de Leslie. Il sera branché à l'application Mission Vacances (PHP sur Hostinger), sur le même principe que la génération des fascicules sur le PC.

## Ce que fait pipeline.py

- normalize : convertit un rush en MP4 1080x1920, 30 i/s, et extrait l'audio 16 kHz.
- transcribe : transcription mot par mot avec faster-whisper (GPU si dispo, sinon CPU int8). Les "euh, bah" sont marqués à couper.
- keep_segments : garde les mots non coupés et retire les blancs de plus de 0,35 s.
- render : coupes, zoom doux une coupe sur deux, sous-titres un mot à la fois (Poppins blanc, ombre douce), mots clés en Satisfy rose framboise #EB266E, son normalisé à -14 LUFS, export .mp4 et .srt.

Chaque mot : {"i", "w", "s", "e", "cut", "emph"}. Mettre "cut" à true pour couper un mot, "emph" à true pour le mettre en valeur.

## Reste à faire

1. Onglet Studio dans l'application PHP : scripts, prompteur mobile (caméra + texte qui défile, envoi par morceaux), bibliothèque, lien avec le calendrier éditorial.
2. Programme sur le PC qui interroge l'application pour récupérer les rushes à traiter, comme pour les fascicules, puis renvoie la vidéo montée.
3. Claude (API) : écriture de scripts, repérage des phrases répétées, légende et hashtags avec l'appel à l'action « Commente DÉPART ».
4. Polices Poppins et Satisfy à placer dans un dossier fonts (paramètre fonts_dir de render).

Règles de montage complètes : ../prompt_montage_mission_vacances.txt
