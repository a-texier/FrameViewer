# Plugins FrameViewer

Ce dossier vit **a cote de `FrameViewer.exe`** (ou a la racine du depot en
mode source). Les plugins qu'il contient sont **decouverts mais decoches
par defaut** : ils n'affectent rien tant qu'on ne les active pas depuis
**Parametres > Plugins**. Voir `docs/plugins.md` pour l'API complete ; dans
l'appli, le bouton **?** de l'onglet Plugins en donne un resume (FR ou ENG
selon la langue choisie). Le rendu des plugins (cache, pre-rendu, dessins
dans la ROI) se regle dans **Parametres > Rendu des plugins**.

## Deux facons de faire un plugin

1. **En code** -- un `plugin.py` qui expose `PLUGIN = MaClasse` (sous-classe
   de `FrameViewerPlugin`). Controle total (hooks `get_overlays`,
   `render_patch`, `build_panel`, `accepts_drop`/`on_drop`...).
2. **En blocs (blueprint)** -- l'**editeur de graphe** (Parametres >
   Plugins > *Editeur de graphe (blocs)...* ou *Nouveau plugin graphe...*).
   Un mini-langage visuel : on pose des blocs (colonne CSV, calcul,
   condition, couleur, forme, sortie), on relie une sortie a une entree, on
   enregistre. Cela produit un `graph.json` (la logique) + un `plugin.py`
   wrapper genere : un plugin graphe reste un plugin normal pour le loader.
   L'editeur est **non bloquant** : on peut naviguer dans la sequence et
   cliquer *Tester (frame courante)* pour voir le JSON produit en direct.

Structure d'un plugin :

```
plugins/
  plugins_mon_plugin/
    plugin.py          # code, ou wrapper genere par l'editeur de graphe
    graph.json         # (plugins blocs uniquement) la logique du graphe
    donnees.csv        # fichiers annexes libres (CSV, config...)
```

## Plugins de test fournis

Tous decoches au demarrage -- cocher dans Parametres > Plugins pour activer,
puis **glisser-deposer le CSV du dossier sur la vue** pour alimenter le
plugin.

Version **code** :

- `plugins_code_bbox/` -- LE plus complet : glisse-depose n'importe quel CSV
  de detections (colonnes libres, associees a la volee via un dialogue),
  dessine les boites avec couleur/score/ellipse de covariance optionnels.
  CSV d'essai : `sample_detections.csv`.
- `plugins_demo_frame_mode/` -- mode `RENDER_MODE = "frame"` : le plugin
  renvoie l'image finale (vignettage, contours, etiquette), pre-rendue en
  tache de fond (`RENDER_PREFETCH`) et visible dans la vue ROI
  (`OVERLAY_IN_ROI`). Pas de fichier a deposer.
- `plugins_carre_1_frame/`, `plugins_carre_2_overlay/`,
  `plugins_carre_3_bas_niveau/`, `plugins_carre_4_plein_cadre/` -- le meme
  sujet ecrit de quatre facons.
  Un carre 100 x 100 au centre, avec un pixel rouge et sa trainee de
  40 points sur un trajet en courbe, lu dans un des 3 CSV du dossier
  (300 frames, regeneres par `dev_tools/make_carre_csv.py`). Une barre en haut (`add_dock(..., area="top")`) propose
  Blanc, Gris et Noir.
  - 1 : mode frame. Le carre teinte l'image affichee et affiche sa moyenne :
    il suit la LUT.
  - 2 : overlay simple, cache et pre-rendu par FrameViewer
    (`RENDER_PREFETCH`).
  - 3 : overlay sans cache FrameViewer. Le plugin pre-rend lui-meme les
    3 couleurs autour de la frame, dans son thread.
  - 4 : overlay sans cache FrameViewer. Le plugin pre-rend dans son thread
    le calque plein cadre complet de la couleur affichee : quand la frame
    est prete, render_overlay renvoie le calque sans rien calculer.

  Les quatre sont ranges dans le groupe `cache_prefetch_demo` et lisent
  leurs CSV par tranches (`FrameCsv`, voir `PLUGIN_API.md`) : ce sont des
  modeles pour de gros CSV.

  Comparaison detaillee : `plugin_cache_prefetch.md` (racine), bloc 2.
- `plugins_code_patch/` -- incruste une mini-vignette (aiguille) dans un coin
  de la vue (hook `render_patch`).
- `plugins_code_points/` -- lit un CSV fixe et dessine un point par frame
  (hook `get_overlays`). CSV : `points.csv`.

Version **blueprint (graphe de blocs)** -- meme genre de rendu, mais construit
visuellement, editable dans l'editeur de graphe :

- `plugins_graph_bbox/` -- boites depuis un CSV `frame,x1,y1,x2,y2,rgb`
  (colonne CSV -> rectangle, couleur analysee depuis `rgb`). CSV :
  `detections.csv`.
- `plugins_graph_keypoints/` -- correspondances de keypoints : chaque ligne
  `frame,x1,y1,x2,y2` devient un **segment** reliant les deux points, avec une
  croix a chaque extremite (visuel type appariement SIFT dans une meme vue).
  CSV : `keypoints.csv`.

## Palette de blocs (editeur de graphe)

- **Source** : Colonne CSV, Constante, Numero de frame.
- **Calcul** : Milieu, Operation (a op b : + - * /).
- **Logique** : Comparer (>, <, >=, <=, ==).
- **Apparence** : Couleur (R,G,B), Couleur fixe, Analyser couleur ("R,G,B").
- **Forme** : Rectangle, Ellipse, Point/Croix, Segment (2 points), Texte.
- **Sortie** : Calques (collecte les formes de la frame).

## Depuis l'appli

Parametres > **Plugins** : cocher/decocher pour activer, *Recharger* apres
edition d'un fichier, *Editeur de graphe (blocs)* / *Editeur de code* /
*Nouveau plugin graphe* pour creer ou modifier. L'etat coche est memorise
entre deux lancements.
