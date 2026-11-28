# demo_ultra_complet

Plugin de reference : il utilise tout ce que le contrat plugin de FrameViewer
permet, sur des donnees fictives de missions. Quand on se demande "comment
fait-on X dans un plugin ?", la reponse est dans `plugin.py` (sections
marquees `# ====`).

Il est autonome : au premier chargement, il genere ses donnees dans `data/`
(voir "Donnees").

## Prise en main

1. Onglet Plugins, groupe **Reference**, cocher **Actif**.
2. **Ouvrir le panneau (dock)** : trois docks s'ouvrent ensemble.
   - gauche **Missions : reglages** : source, mission, options, reglages ;
   - haut **Missions : timeline** : une ligne par mission, curseur de frame ;
     un clic va a la frame (et choisit la mission de la ligne) ;
   - bas **Missions : journal** : evenements, double-clic = aller a la frame.
3. Choisir la mission dans la liste : avec **Suivre**, la vue saute a sa
   premiere frame.

Les donnees fictives couvrent 600 frames. Sur une sequence plus courte, la
console le signale ; **Actions > Regenerer les donnees fictives** les recale
sur la longueur de la sequence ouverte.

## Donnees : 5 fichiers, 5 formats

| Entree (manifest) | Fichier fictif     | Format                                             |
|-------------------|--------------------|----------------------------------------------------|
| `missions`        | `missions.csv`     | CSV virgule : id, nom, frames, couleur, zone       |
| `cibles`          | `cibles.tsv`       | CSV tabulation : frame, mission, cible, classe, x, y, score |
| `zones`           | `zones.json`       | JSON : polygones de zones interdites par mission   |
| `trajectoire`     | `trajectoire.npy`  | numpy float32 (n, 3) : frame, x, y du porteur       |
| `evenements`      | `evenements.txt`   | texte `frame;niveau;mission;message`, `#` = commentaire |

Coordonnees en fractions de l'image (0..1). La lecture est dans `donnees.py`
(module frere importe par `import donnees`, sans Qt : utilisable dans le
thread de pre-rendu et dans un test).

**Source des donnees** (dock gauche), jamais choisie en silence :

- **Donnees fictives** : les fichiers de `data/`.
- **Fichiers deposes / entrees** : les fichiers deposes sur les entrees de la
  carte, ou glisses sur la vue. Le type est reconnu a l'extension (et a
  l'en-tete pour un CSV). Un CSV de cibles aux colonnes inconnues ouvre
  `api.map_csv_columns` (frame, x, y obligatoires ; le choix est memorise).
  Une entree sans fichier est signalee dans la console.

## Ce que montre chaque partie

| Besoin du dev                                   | Ou dans `plugin.py`                          |
|-------------------------------------------------|----------------------------------------------|
| Rendu en cache + pre-rendu en thread            | attributs `RENDER_*`, regle "pas de Qt"      |
| Fenetre de pre-rendu et memoire propres         | `RENDER_PREFETCH_BEFORE/AFTER`, `RENDER_CACHE_MB` |
| Rendu visible dans la vue ROI                   | `OVERLAY_IN_ROI = True`                      |
| Couches modulaires (une ligne par couche)       | table `DESSINS` + methodes `_dessiner_*`     |
| Cases parent / enfant                           | `overlay_elements` : `mission:zone`...       |
| Cases creees depuis les donnees                 | une case par classe + `api.refresh_elements()` |
| Pastille verte cochee / rouge decochee          | couleur `ON_OFF = (cochee, decochee)`        |
| Badge dans un coin                              | `render_patch` + attribut `corner`           |
| Apercu dans la carte du plugin                  | `render_panel`                               |
| Forme exportee avec l'image                     | `get_overlays` (croix sur la selection)      |
| Texte par vue en multivue                       | `get_multiview_overlays`                     |
| Boutons Actions de la carte                     | `menu_actions`                               |
| Glisser-deposer multi-formats                   | `accepts_drop` / `on_drop`                   |
| Survol / clic sur la vue                        | `on_view_hover` / `on_view_click`            |
| Raccourcis clavier                              | `on_view_key` : n / p / c / l / b            |
| Suivre la frame dans un dock                    | `on_frame_changed`                           |
| Aller a une frame                               | `api.go_to_frame` (Debut, Fin, timeline, boucle) |
| Plusieurs docks a des endroits differents       | `build_panel` : left, top, bottom            |
| Interrupteur general + sous-boutons grises      | `_toggle(..., sous=[...])`                   |
| Bouton qui change de couleur coche / decoche    | feuille de style `QPushButton:checked`       |
| Reglages gardes entre deux sessions             | `api.setting` / `api.set_setting` via `_set` |
| Widget dessine a la main (QPainter)             | classe `Timeline` dans `_dock_timeline`      |
| Ecrire un fichier de sortie                     | `_exporter_rapport` -> `data/rapports/`      |
| Tout ce que l'api sait de la sequence           | action "Infos sequence et entrees"           |

## Regles respectees (et pourquoi)

- **Un seul point de changement d'etat : `_set`.** Il met a jour `self.p`,
  sauvegarde (`api.set_setting`) et appelle `api.request_repaint()`. Sans ce
  dernier appel, le cache resservirait l'ancien rendu.
- **Le rendu ne lit jamais un widget.** Il peut tourner dans le thread de
  pre-rendu. Les slots recopient la valeur dans `self.p`.
- **Les donnees sont lues sous un verrou** (`self._lock`), parce que le pre-rendu
  peut les relire en meme temps que l'interface. Une fois construites, elles ne
  sont plus modifiees.
- **`refresh_elements` seulement dans le thread interface**, et jamais dans
  `on_load` : FrameViewer relit les cases juste apres `on_load`. C'est pourquoi
  `on_frame_changed` republie les classes si le pre-rendu a relu des donnees.
- **Les widgets d'un dock peuvent avoir ete detruits** (reload) : `_vivant`
  verifie avant chaque mise a jour.

## Tester

```powershell
python run_tests.py plugins-demos
```

`frameviewer/test_pytest/test_plugin_ultra_complet.py` couvre :

- la generation et la relecture des 5 formats ;
- les cases dynamiques et les pastilles ;
- les filtres du rendu ;
- le depot d'un CSV aux colonnes inconnues ;
- les raccourcis clavier et la boucle de mission ;
- le rapport ;
- dans la vraie fenetre : les 3 docks (zones, cacher / montrer ensemble,
  reload, desactivation).

## Ce qui manque encore a un dev (non implemente)

Releve en ecrivant ce plugin. Chaque point a un contournement, mais sans
appel prevu par l'API :

1. **Pas de hook quand la sequence change** (`on_source_changed`). Ici, il faut
   regenerer a la main pour recaler les missions sur une nouvelle sequence.
2. **Pas d'etat lecture / pause ni de FPS** dans l'api. Un dock ne peut pas
   afficher "en lecture" ni se mettre en pause.
3. **Annotations en lecture seule.** `ver_boxes` et `sidecar_graphs` lisent, mais un
   plugin ne peut pas creer de boite .ver ou de forme SIDECAR durable (seulement
   des formes d'affichage via `get_overlays`).
4. **Pas d'acces a la ROI courante ni aux reglages d'affichage** (LUT,
   contraste) : un plugin ne peut pas dessiner "dans la ROI" ou adapter ses
   couleurs a la LUT.
5. **Pas de tache longue avec progression.** Un calcul lourd (rapport sur 100k
   frames) bloque l'interface, ou le plugin doit gerer son propre QThread. Une
   `api.run_in_background(fn, on_done)` avec barre de progression manque.
6. **Pas de signal quand une case On/Off change.** Le plugin est
   seulement redessine. Pour reagir (vider un cache propre, mettre a jour un
   dock), il faut comparer l'etat dans `render_overlay`.
7. **Les docks sont globaux, pas par vue.** En multivue, un dock ne sait pas
   pour quelle vue il regle les choses.
8. **Langue de l'application inconnue du plugin** (pas d'`api.language()`). Les
   textes du plugin restent dans une seule langue.
9. **Pas de liste de raccourcis declaree.** `on_view_key` ne recoit que les
   touches libres, et l'aide de l'application ne peut pas afficher les touches
   du plugin.
