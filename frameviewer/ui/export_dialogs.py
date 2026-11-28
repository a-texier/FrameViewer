# -*- coding: utf-8 -*-
#### Aurelien Texier
#### Date : 2026-10-11
#### Obj  : dialogues de conversion et d'extraction d'une sequence
"""Dialogues de conversion/extraction sur toute une sequence :
ClipExtractDialog (bouton "Convertir" par vue + extraction IN->OUT),
SplitExtractDialog (plusieurs morceaux d'un coup),
RoiConvertDialog (export de la ROI, fixe ou suivie, sur toute la sequence).

Les dialogues ne sont pas modaux : l'export tourne en tache de fond
(``export_jobs.JobRunner``) a partir d'un etat fige de la vue
(``export_jobs.ExportSnapshot``), on peut donc continuer a travailler dans la
fenetre principale pendant qu'il s'execute. `mw` (MainWindow) est utilise en
duck-typing, aucun import de MainWindow ici."""

import os
import shutil
import subprocess
from dataclasses import replace

import cv2
import numpy as np
from PySide6 import QtWidgets

from frameviewer.core.export_formats import (
    ExportSpec,
    SequenceStats,
    convert_frame,
    needs_sequence_pass,
    VariableRateMp4Writer,
    find_ffmpeg,
    open_writer,
    pruned_count,
    pruned_indices,
    stream_copy_possible,
    with_sequence_window,
)
from frameviewer.core.feature_registry import operation_for_kind
from frameviewer.core.sources import describe_source
from frameviewer.ui.export_format_panel import ExportFormatPanel
from frameviewer.ui.export_jobs import ExportSnapshot, JobRunner
from frameviewer.ui.export_prune import PruneOptions, settings_of
from frameviewer.ui.export_zone import ExportZone, ZoneGeometry, default_zone
from frameviewer.ui.i18n import set_ui_pair, set_ui_text, ui_text

write_overlay_sidecar = operation_for_kind("overlay_format", "write")


def _apply_symlink_state(chk, note, panel):
    """Etat de l'option symlink selon le format d'export. Le lien n'a de sens
    qu'en « Copie des fichiers originaux » (entree = sortie, un fichier source
    unique a lier). Sinon on grise ET on BARRE le libelle, avec une explication
    juste en dessous. Masquee quand cette copie n'est pas proposee du tout."""
    available = panel.offers("copy")
    chk.setVisible(available)
    note.setVisible(available)
    is_copy = panel.fmt() == "copy"
    chk.setEnabled(is_copy)
    f = chk.font()
    f.setStrikeOut(not is_copy)
    chk.setFont(f)
    if is_copy:
        note.setText("")
        return
    chk.setChecked(False)
    set_ui_text(
        note,
        "Symlink possible uniquement avec « Copie des fichiers originaux » "
        "(séquence extraite telle quelle, entrée = sortie). Les autres formats "
        "ré-encodent chaque image : il n'existe plus de fichier source unique à "
        "lier, donc aucun lien n'est possible.",
    )


class _BackgroundExportMixin:
    """Dialogue non modal dont l'export tourne en tache de fond.

    Fermer le dialogue pendant un export propose de le laisser finir en
    arriere-plan (le resultat s'affiche alors dans la barre d'etat) ou de
    l'annuler.
    """

    def _init_background_export(self, snapshot, owns_snapshot):
        self.setModal(False)
        self._snap = snapshot
        self._owns_snap = owns_snapshot
        self._runner = JobRunner(self)
        self._runner.finished.connect(self._on_job_finished)

    def is_busy(self):
        return self._runner.busy()

    def cancel_export(self):
        self._runner.cancel()

    def _launch(self, job):
        if self._runner.busy():
            return
        set_ui_text(self._status, "Export en cours...")
        self._set_ui(True)
        self._runner.start(job)

    def _on_job_finished(self, ok, message):
        self._set_ui(False)
        if not ok:
            set_ui_text(self._status, message if message else "Export interrompu.")
        if not self.isVisible():
            lines = [ln for ln in self._status.text().splitlines() if ln.strip()]
            if lines:
                self._mw.statusBar().showMessage(lines[-1], 10000)
            self._release()

    def _release(self):
        if self._owns_snap:
            self._snap.close()
        self.deleteLater()

    def done(self, result):
        if self._runner.busy():
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(ui_text(self, "Export en cours"))
            box.setText(ui_text(self, "Un export est en cours. Le laisser finir en arrière-plan ?"))
            keep = box.addButton(
                ui_text(self, "Continuer en arrière-plan"), QtWidgets.QMessageBox.AcceptRole
            )
            stop = box.addButton(
                ui_text(self, "Annuler l'export"), QtWidgets.QMessageBox.DestructiveRole
            )
            box.addButton(ui_text(self, "Rester"), QtWidgets.QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is keep:
                self.hide()
                return
            if box.clickedButton() is not stop:
                return
            self._runner.cancel()
        super().done(result)
        self._release()

    # -- zone exportee ------------------------------------------------------------
    _geom = None  # ZoneGeometry figee au lancement (None : image entiere)

    def _freeze_zone(self):
        """Fige la zone choisie : un export en cours n'est pas affecte si
        l'utilisateur change la zone ou la ROI pendant qu'il tourne."""
        self._geom = self._zone.geometry_for_export()
        return self._geom

    def _cut_frame(self, img, idx):
        """Zone exportee de la frame idx, ou None si la frame est sautee."""
        return self._geom.cut(img, idx) if self._geom is not None else img

    @staticmethod
    def _heatmap_path(dest, is_folder):
        if is_folder:
            return os.path.join(dest, "heatmap.png")
        return os.path.splitext(dest)[0] + "_heatmap.png"

    def _job_heatmap(self, path, frames):
        """Histogramme de la zone (rendu tel qu'affiche) empile sur ``frames``.
        Toutes les frames de la plage, meme elaguee : c'est un graphe."""
        frames = list(frames)
        self._prog.setMaximum(max(1, len(frames)))
        rows = []
        for i, idx in enumerate(frames):
            out = self._snap.rendered(idx)
            crop = self._cut_frame(out, idx) if out is not None else None
            if crop is None:
                rows.append(np.zeros(256, dtype=np.float64))
            else:
                gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
                hist, _ = np.histogram(gray.ravel(), bins=256, range=(0, 255))
                rows.append(hist.astype(np.float64))
            _write_progress(self._prog, i + 1)
            yield
        if rows:
            self._write_heatmap(path, rows, frames)

    def _write_heatmap(self, path, rows, frames):
        heat = np.array(rows).T  # (256 niveaux, n frames)
        raw_max = float(heat.max())
        heat_log = np.log1p(heat)
        mx = float(heat_log.max()) if heat_log.max() > 0 else 1.0
        norm = (heat_log / mx * 255).astype(np.uint8)
        norm = np.flipud(norm)  # ligne 0 = niveau 255 (haut du graphe)
        core = cv2.applyColorMap(norm, cv2.COLORMAP_INFERNO)
        core_h, core_w = core.shape[:2]

        # -- mise en page : axes (X=frame, Y=niveau de gris) + légende colormap --
        ml, mr, mt, mb, legend_w, gap = 46, 60, 14, 34, 18, 10
        W = ml + core_w + gap + legend_w + mr
        H = mt + core_h + mb
        canvas = np.full((H, W, 3), 24, dtype=np.uint8)
        canvas[mt : mt + core_h, ml : ml + core_w] = core

        font = cv2.FONT_HERSHEY_SIMPLEX
        col_txt = (210, 210, 210)
        # axe Y : niveau de gris, 255 en haut -> 0 en bas
        for frac, lbl in ((0.0, "255"), (0.5, "128"), (1.0, "0")):
            y = int(mt + frac * core_h)
            cv2.line(canvas, (ml - 4, y), (ml, y), col_txt, 1, cv2.LINE_AA)
            (tw, th), _ = cv2.getTextSize(lbl, font, 0.35, 1)
            cv2.putText(
                canvas, lbl, (ml - 8 - tw, y + th // 2), font, 0.35, col_txt, 1, cv2.LINE_AA
            )
        cv2.putText(canvas, "Gris", (2, mt - 2), font, 0.34, col_txt, 1, cv2.LINE_AA)
        # axe X : numero de frame source, premiere -> derniere de la plage
        ticks = ((0.0, frames[0]), (0.5, frames[len(frames) // 2]), (1.0, frames[-1]))
        for frac, val in ticks:
            x = int(ml + frac * core_w)
            cv2.line(canvas, (x, mt + core_h), (x, mt + core_h + 4), col_txt, 1, cv2.LINE_AA)
            lbl = str(val)
            (tw, th), _ = cv2.getTextSize(lbl, font, 0.35, 1)
            cv2.putText(
                canvas,
                lbl,
                (max(0, x - tw // 2), mt + core_h + 16),
                font,
                0.35,
                col_txt,
                1,
                cv2.LINE_AA,
            )
        cv2.putText(
            canvas, "Frame", (ml + core_w // 2 - 18, H - 4), font, 0.38, col_txt, 1, cv2.LINE_AA
        )

        # légende colormap : nombre de pixels (échelle réelle, mapping log)
        lx0 = ml + core_w + gap
        grad = np.linspace(255, 0, core_h).astype(np.uint8).reshape(-1, 1)
        grad_col = cv2.resize(
            cv2.applyColorMap(grad, cv2.COLORMAP_INFERNO),
            (legend_w, core_h),
            interpolation=cv2.INTER_NEAREST,
        )
        canvas[mt : mt + core_h, lx0 : lx0 + legend_w] = grad_col
        cv2.rectangle(canvas, (lx0, mt), (lx0 + legend_w, mt + core_h), (90, 90, 90), 1)
        for frac, val in ((0.0, raw_max), (1.0, 0.0)):
            y = int(mt + frac * core_h)
            cv2.putText(
                canvas,
                f"{val:.0f}",
                (lx0 + legend_w + 4, y + 4),
                font,
                0.32,
                col_txt,
                1,
                cv2.LINE_AA,
            )
        cv2.putText(canvas, "px", (lx0, mt - 4), font, 0.32, col_txt, 1, cv2.LINE_AA)

        cv2.imwrite(path, canvas)
        cur = self._status.text()
        set_ui_text(self._status, (cur + "\n" if cur else "") + f"Heatmap histogrammes → {path}")

    def _export_frame(self, spec, idx):
        """Frame idx prete a ecrire selon les options choisies, ou None."""
        snap = self._snap
        if spec.renders_view:
            img = snap.viewed(idx)
            return self._cut_frame(img, idx) if img is not None else None
        raw = snap.raw(idx)
        if raw is None:
            return None
        return convert_frame(self._cut_frame(raw, idx), spec)

    def _job_write(self, spec, dest, indices, prefix="frame", make_writer=None):
        """Ecrit les frames ``indices`` (dossier d'images, SPECIALIZED ou MP4).
        ``make_writer`` : ecrivain impose (MP4 a cadence variable), sinon
        celui du format."""
        indices = list(indices)
        label = (spec.label(), spec.label(english=True))
        passes = 2 if needs_sequence_pass(spec) else 1
        self._prog.setMaximum(max(1, passes * len(indices)))
        if passes == 2:
            # 1re passe : statistiques de toute la sequence exportee
            stats = SequenceStats()
            for i, idx in enumerate(indices):
                raw = self._snap.raw(idx)
                if raw is not None:
                    cut = self._cut_frame(raw, idx)
                    if cut is not None:
                        stats.add(cut)
                _write_progress(self._prog, i + 1)
                yield
            spec = with_sequence_window(spec, stats)
        done = (passes - 1) * len(indices)
        writer = make_writer(spec) if make_writer else open_writer(spec, dest, prefix)
        try:
            for i, idx in enumerate(indices):
                frame = self._export_frame(spec, idx)
                if frame is not None:
                    writer.write(i, frame)
                _write_progress(self._prog, done + i + 1)
                yield
        except GeneratorExit:
            writer.abort()  # export annule : ffmpeg est arrete net
            raise
        finally:
            writer.close()
        if writer.count == 0:
            set_ui_pair(
                self._status,
                "Aucune frame exportée (source illisible ou zone vide).",
                "No frame exported (unreadable source or empty area).",
            )
            return
        set_ui_pair(
            self._status,
            f"{label[0]} : {writer.count} frame(s) écrite(s) -> {dest}",
            f"{label[1]}: {writer.count} frame(s) written -> {dest}",
        )


def _write_progress(prog, value):
    prog.setValue(value)


def _kept_frames(ranges, step=1):
    """(indice de sortie, frame source) des plages [(IN, OUT)] mises bout a
    bout, elagage compris : la sortie est numerotee en continu."""
    out = 0
    for start, end in ranges:
        for frame in pruned_indices(start, end, step):
            yield out, frame
            out += 1


def _zone_widget(mw, snap, crop_rect, zone, parent):
    """Choix de la zone : ``crop_rect`` impose une ROI fixe, sinon la ROI et le
    suivi de la fenetre ; ``zone`` (``"full"`` / ``"roi"``) le preregle, par
    defaut celui du bouton vert."""
    roi = crop_rect if crop_rect is not None else getattr(mw, "_roi", None)
    track_id = None if crop_rect is not None else getattr(mw, "_roi_track_id", None)
    if zone is None:
        zone = "roi" if crop_rect is not None else default_zone(mw)
    return ExportZone(snap, roi, track_id, zone, parent)


def _shift_graph(graph, dx, dy):
    """Calque SIDECAR (repere affiche) ramene a l'origine de la zone exportee.
    Les formes ne sont pas rognees (un trait peut deborder de l'image) ; le
    texte est place par rapport au 1er point, il suit sans autre calcul."""
    out = dict(graph)
    out["points"] = [(x - dx, y - dy) for (x, y) in graph.get("points") or []]
    return out


def _apply_zone_state(zone, panel):
    """Une ROI n'existe pas dans les fichiers ni dans le flux d'origine : pas
    de copie quand la zone exportee est une ROI."""
    panel.set_copy_allowed(not zone.is_roi())


# --------------------- dialogues d'export ------------------------------------


class ClipExtractDialog(_BackgroundExportMixin, QtWidgets.QDialog):
    """Dialogue d'extraction d'un clip (frames IN->OUT sans degradation)."""

    def __init__(self, mw, start, end, has_in_out=True, crop_rect=None, snapshot=None, zone=None):
        super().__init__(mw)
        self._mw = mw
        self._start = start
        self._end = end
        # etat fige de la vue (partage quand un dialogue parent le fournit)
        self._init_background_export(snapshot or ExportSnapshot.from_engine(mw), snapshot is None)
        # has_in_out=False : dialogue ouvert depuis le bouton "Convertir" d'une
        # vue (toute la sequence, start/end ne sont PAS une vraie plage IN/OUT
        # choisie par l'utilisateur) -> pas de case "export calques IN->OUT".
        self._has_in_out = has_in_out
        n = end - start + 1
        self.setWindowTitle(f"Extraire clip  ─  {n} frames")
        self.setMinimumWidth(440)

        vbox = QtWidgets.QVBoxLayout(self)
        src = self._snap.source
        src_name = getattr(src, "name", "?")
        fps_src = float(getattr(src, "fps", mw.fps_spin.value()) or 25.0)
        dur = n / max(fps_src, 0.001)
        info = QtWidgets.QLabel(
            f"<b>{src_name}</b><br>"
            f"Frames {start} → {end}  ({n} frames, {dur:.2f} s @ {fps_src:.1f} fps)"
        )
        info.setWordWrap(True)
        vbox.addWidget(info)
        src_desc = QtWidgets.QLabel(describe_source(self._snap.reader))
        src_desc.setStyleSheet("color:#7fb8ff; font-size:11px;")
        src_desc.setWordWrap(True)
        vbox.addWidget(src_desc)

        # les options proposees dependent du type de la donnee d'entree
        self._panel = ExportFormatPanel(
            self._snap.raw(start),
            fps=fps_src,
            window=(self._snap.lo, self._snap.hi),
            allow_copy=hasattr(src, "paths"),
            allow_stream_copy=stream_copy_possible(src),
            parent=self,
        )
        self._zone = _zone_widget(mw, self._snap, crop_rect, zone, self)
        vbox.addWidget(self._zone)
        vbox.addWidget(self._panel)
        self._prune = PruneOptions([n], settings_of(mw), self)
        vbox.addWidget(self._prune)

        self._export_annot_chk = QtWidgets.QCheckBox(
            "Exporter aussi les calques SIDECAR + annotations (IN→OUT)"
        )
        self._export_annot_chk.setChecked(True)
        self._export_annot_chk.setToolTip(
            "Écrit à côté du clip, ré-indexés sur la plage IN→OUT :\n"
            "• les calques SIDECAR (overlays.sidecar)\n"
            "• les annotations .ver / YOLO"
        )
        has_side = bool(self._snap.annotations) or bool(self._snap.overlays)
        if not has_side or not self._has_in_out:
            self._export_annot_chk.setVisible(False)
            if not self._has_in_out:
                # pas de vraie plage IN->OUT ici : desactive aussi la logique
                # d'export (pas seulement l'affichage de la case).
                self._export_annot_chk.setChecked(False)
        vbox.addWidget(self._export_annot_chk)

        # option symlink : uniquement pour une sequence d'images extraite dans
        # son format d'origine (format "copy"), sinon grise + explication rouge.
        self._symlink_chk = QtWidgets.QCheckBox(
            "Créer des liens au lieu de copier (symlink, sans duplication)"
        )
        self._symlink_chk.setToolTip(
            "Pour une séquence d'images extraite dans son format d'origine :\n"
            "crée un lien vers chaque fichier source au lieu de le copier.\n"
            "Essaie symlink, puis lien physique, puis copie en dernier recours."
        )
        vbox.addWidget(self._symlink_chk)
        self._symlink_note = QtWidgets.QLabel("")
        self._symlink_note.setWordWrap(True)
        self._symlink_note.setStyleSheet("color:#e05555; font-size:11px;")
        vbox.addWidget(self._symlink_note)
        self._panel.changed.connect(self._upd_symlink_state)
        self._zone.changed.connect(self._upd_zone_state)
        self._upd_zone_state()

        self._prog = QtWidgets.QProgressBar()
        self._prog.setVisible(False)
        vbox.addWidget(self._prog)

        self._status = QtWidgets.QLabel("")
        self._status.setWordWrap(True)
        vbox.addWidget(self._status)

        row = QtWidgets.QHBoxLayout()
        self._go = QtWidgets.QPushButton("Extraire...")
        self._go.clicked.connect(self._extract)
        row.addWidget(self._go)
        row.addStretch(1)
        btn_close = QtWidgets.QPushButton("Fermer")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        vbox.addLayout(row)

    def _upd_zone_state(self):
        _apply_zone_state(self._zone, self._panel)
        self._freeze_zone()
        self._upd_symlink_state()

    def _upd_symlink_state(self):
        _apply_symlink_state(self._symlink_chk, self._symlink_note, self._panel)

    def _set_ui(self, running):
        self._go.setEnabled(not running)
        self._zone.setEnabled(not running)
        self._prog.setVisible(running)

    def _extract(self):
        spec = self._panel.spec()
        start, end = self._start, self._end
        name = f"clip_{start:05d}-{end:05d}"
        if spec.fmt == "mp4":
            dest, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, ui_text(self, "Enregistrer le clip..."), name + ".mp4", "Vidéo MP4 (*.mp4)"
            )
        elif spec.fmt == "specialized":
            dest, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, ui_text(self, "Enregistrer le clip SPECIALIZED..."), name + ".specialized", "SPECIALIZED (*.specialized)"
            )
        else:
            dest = QtWidgets.QFileDialog.getExistingDirectory(
                self, ui_text(self, "Dossier de destination...")
            )
        if not dest:
            return
        self._freeze_zone()
        step = self._prune.step()
        work = self._job_for(spec, dest, start, end, step)
        with_sidecars = self._export_annot_chk.isChecked()
        heatmap = self._zone.heatmap()

        def job():
            yield from work
            if with_sidecars:
                self._export_sidecars(dest, start, end, spec.is_folder, step)
            if heatmap:
                path = self._heatmap_path(dest, spec.is_folder)
                yield from self._job_heatmap(path, range(start, end + 1))

        self._launch(job())

    def _job_for(self, spec, dest, start, end, step=1):
        """Generateur d'export pour les options choisies (un ``yield`` par frame).
        ``step`` > 1 : elagage, une frame gardee sur ``step``."""
        if spec.fmt == "copy":
            return self._job_file_copy(dest, start, end, step)
        if spec.stream_copy and step == 1:
            return self._job_stream_copy(dest, start, end, spec)
        if spec.stream_copy:
            # une copie de flux ne sait pas sauter de frames : re-encodage
            spec = ExportSpec(fmt="mp4", encoder="mp4v", fps=spec.fps)
        return self._job_write(spec, dest, pruned_indices(start, end, step))

    def _export_annot_slice(self, dest, start, end, is_folder, step=1):
        """Ecrit les annotations IN->OUT dans un fichier .ver ou YOLO .txt.
        Les frame IDs sont re-indices a partir de 0 (0-based dans le clip),
        en ne gardant que les frames exportees si le clip est elague.
        """
        self._export_annot_ranges(dest, [(start, end)], is_folder, step)

    def _export_annot_ranges(self, dest, ranges, is_folder, step=1):
        annots = self._snap.annotations
        if not annots:
            return
        is_ver = os.path.splitext(self._snap.annot_path)[1].lower() == ".ver"
        geom = self._geom or ZoneGeometry(self._snap)
        kept = list(_kept_frames(ranges, step))
        # SPECIALIZED / MP4 n'ont qu'une taille : une ROI suivie y est remise a la
        # taille de sa 1re frame, les boites .ver suivent la meme echelle
        fit = None
        if geom.varies and not is_folder:
            fit = next((r for r in (geom.region(f) for _o, f in kept) if r is not None), None)

        lines = []
        for clip_idx, frame_idx in kept:
            region = geom.region(frame_idx)
            if region is None:
                continue  # frame sautee : track absent ou zone hors image
            # YOLO : normalise sur la zone exportee, pas sur l'image entiere
            w_img, h_img = region[2], region[3]
            sx = fit[2] / w_img if fit else 1.0
            sy = fit[3] / h_img if fit else 1.0
            for det in annots.get(frame_idx, []):
                cls = det[0]
                box = geom.box_in_zone(det[1], det[2], det[3], det[4], region)
                if box is None:
                    continue  # entierement hors de la zone
                x1, y1, x2, y2 = box
                track_id = det[5] if len(det) > 5 else 0
                labels = det[6] if len(det) > 6 else ()
                if is_ver:
                    # Format .ver : frame(1-based) vis x1 y1 x2 y2 track cls [sub [subsub]]
                    parts = [
                        f"{clip_idx + 1:.6e}",
                        "1.000000e+00",
                        f"{x1 * sx:.6e}",
                        f"{y1 * sy:.6e}",
                        f"{x2 * sx:.6e}",
                        f"{y2 * sy:.6e}",
                        f"{track_id:.6e}",
                    ]
                    parts.extend(labels if labels else ["unknown"])
                    lines.append("\t".join(parts))
                else:
                    # Format YOLO merge : frame cls cx cy w h (normalise)
                    cx = ((x1 + x2) / 2) / max(w_img, 1)
                    cy = ((y1 + y2) / 2) / max(h_img, 1)
                    wn = abs(x2 - x1) / max(w_img, 1)
                    hn = abs(y2 - y1) / max(h_img, 1)
                    lines.append(f"{clip_idx} {cls} {cx:.6f} {cy:.6f} {wn:.6f} {hn:.6f}")

        ext_out = ".ver" if is_ver else ".txt"
        if is_folder:
            out_file = os.path.join(dest, f"annotations{ext_out}")
        else:
            out_file = os.path.splitext(dest)[0] + ext_out

        try:
            with open(out_file, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            cur = self._status.text()
            set_ui_text(self._status, cur + f"\nAnnotations ({len(lines)} det.) → {out_file}")
        except Exception as ex:
            set_ui_text(self._status, self._status.text() + f"\nErreur annot : {ex}")

    def _export_sidecars(self, dest, start, end, is_folder, step=1):
        """Exporte, à côté du clip et ré-indexés sur IN→OUT : les calques SIDECAR,
        les annotations .ver/YOLO, PUIS les données déposées sur les plugins
        actifs (CSV/TSV, ré-indexées si une colonne de frame est détectée).
        Avec un élagage, seules les frames gardées sont reprises."""
        self._export_sidecar_ranges(dest, [(start, end)], is_folder, step)

    def _export_sidecar_ranges(self, dest, ranges, is_folder, step=1):
        """Comme ``_export_sidecars`` pour des plages mises bout a bout (morceaux
        concatenes) : la numerotation de sortie continue d'une plage a l'autre."""
        self._export_sidecar_layer_ranges(dest, ranges, is_folder, step)
        self._export_annot_ranges(dest, ranges, is_folder, step)
        self._export_plugin_data_slice(dest, ranges[0][0], ranges[0][1], is_folder, step, ranges)

    # colonnes de frame reconnues dans un CSV/TSV de plugin (minuscules)
    _FRAME_COLS = {
        "frame",
        "frames",
        "numimage",
        "num_image",
        "numimg",
        "frame_id",
        "frameid",
        "frame_index",
        "frameindex",
        "numframe",
        "num_frame",
        "idframe",
        "id_frame",
        "image",
        "img",
        "n",
        "num",
        "numero",
    }

    def _export_plugin_data_slice(self, dest, start, end, is_folder, step=1, ranges=None):
        """Découpe les fichiers déposés sur les plugins ACTIFS (entrées de la vue
        courante) sur la plage IN→OUT. Best-effort : si une colonne de frame est
        reconnue, les lignes hors plage sont retirées et la frame ré-indexée dans
        le clip ; sinon le fichier est copié tel quel (avec un avertissement)."""
        mw = self._mw
        loader = getattr(mw, "_plugin_loader", None)
        if loader is None:
            return
        view_key = self._snap.view_key
        seen = set()
        for lp in loader.enabled_plugins():
            try:
                contracts = mw._visible_contracts(lp.plugin_id, view_key)
            except Exception:
                continue
            # _visible_contracts -> [{nom_entree: chemin}, ...]
            for files in contracts:
                for var, path in (files or {}).items():
                    if not path or path in seen or not os.path.isfile(path):
                        continue
                    seen.add(path)
                    try:
                        self._slice_one_plugin_file(
                            path, dest, start, end, is_folder, lp.plugin_id, var, step, ranges
                        )
                    except Exception as ex:
                        set_ui_text(
                            self._status,
                            self._status.text() + f"\nErreur données plugin ({var}) : {ex}",
                        )

    def _slice_one_plugin_file(
        self, path, dest, start, end, is_folder, pid, var, step=1, ranges=None
    ):
        ext = os.path.splitext(path)[1].lower()
        base = os.path.basename(path)
        if is_folder:
            out_file = os.path.join(dest, f"{pid}_{var}_{base}")
        else:
            out_file = os.path.splitext(dest)[0] + f"_{pid}_{var}{ext}"

        if ext not in (".csv", ".tsv", ".txt", ".dat"):
            shutil.copy2(path, out_file)  # binaire/inconnu : copie verbatim
            set_ui_text(
                self._status,
                self._status.text() + f"\nDonnées plugin copiées (non tabulaire) → {out_file}",
            )
            return

        with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
            raw = fh.read()
        lines = raw.splitlines()
        if not lines:
            return
        # delimiteur : ; puis \t puis ,
        header = lines[0]
        delim = ";" if ";" in header else ("\t" if "\t" in header else ",")
        cols = [c.strip().strip('"').lower() for c in header.split(delim)]
        fcol = next((i for i, c in enumerate(cols) if c in self._FRAME_COLS), -1)
        if fcol < 0:
            shutil.copy2(path, out_file)
            set_ui_text(
                self._status,
                self._status.text() + f"\nDonnées plugin ({var}) copiées SANS ré-indexation "
                "(aucune colonne de frame reconnue) → " + out_file,
            )
            return

        def _parse(cell):
            try:
                return float(cell.strip().strip('"'))
            except (ValueError, AttributeError):
                return None

        # base 0 vs 1 : si une valeur vaut 0 -> 0-based, sinon on suppose 1-based
        vals = []
        for ln in lines[1:]:
            if not ln.strip():
                continue
            parts = ln.split(delim)
            if fcol < len(parts):
                v = _parse(parts[fcol])
                if v is not None:
                    vals.append(v)
        onebase = 0 if any(abs(v) < 1e-9 for v in vals) else 1

        out_lines = [header]
        kept = 0
        # plages mises bout a bout : la sortie de chacune commence apres la precedente
        offset = 0
        for r_start, r_end in ranges or [(start, end)]:
            for ln in lines[1:]:
                if not ln.strip():
                    continue
                parts = ln.split(delim)
                if fcol >= len(parts):
                    continue
                v = _parse(parts[fcol])
                if v is None:
                    continue
                app_frame = v - onebase
                if not (r_start <= app_frame <= r_end + 0.0):
                    continue
                if step == 1:
                    new_v = v - r_start + offset
                else:
                    kept_idx = (app_frame - r_start) / step
                    if abs(kept_idx - round(kept_idx)) > 1e-9:
                        continue  # frame retiree par l'elagage
                    new_v = round(kept_idx) + onebase + offset
                # conserve le format entier si la valeur d'origine etait entiere
                parts[fcol] = str(int(round(new_v))) if abs(v - round(v)) < 1e-9 else repr(new_v)
                out_lines.append(delim.join(parts))
                kept += 1
            offset += pruned_count(r_end - r_start + 1, step)

        with open(out_file, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(out_lines))
        set_ui_text(
            self._status,
            self._status.text() + f"\nDonnées plugin ({var}) : {kept} ligne(s) ré-indexée(s) "
            f"(base {onebase}) → {out_file}",
        )

    def _export_sidecar_layer_slice(self, dest, start, end, is_folder, step=1):
        """Écrit tous les calques SIDECAR de la vue présents entre IN et OUT,
        ré-indexés 0-based dans le clip (overlays.sidecar à côté du clip)."""
        self._export_sidecar_layer_ranges(dest, [(start, end)], is_folder, step)

    def _export_sidecar_layer_ranges(self, dest, ranges, is_folder, step=1):
        if write_overlay_sidecar is None:
            return
        ov = self._snap.overlays
        if not ov:
            return
        offset = self._snap.sidecar_offset
        geom = self._geom or ZoneGeometry(self._snap)
        sub = {}
        for clip_idx, frame_idx in _kept_frames(ranges, step):
            graphs = ov.get(frame_idx + offset)  # cle = frame d'affichage + decalage
            if graphs is None:
                continue
            if geom.is_roi:
                region = geom.region(frame_idx)
                if region is None:
                    continue
                graphs = [_shift_graph(g, region[0], region[1]) for g in graphs]
            sub[clip_idx] = graphs  # ré-indexe dans le clip (0-based)
        if not sub:
            return
        out_file = (
            os.path.join(dest, "overlays.sidecar") if is_folder else os.path.splitext(dest)[0] + ".sidecar"
        )
        try:
            write_overlay_sidecar(sub, out_file)
            cur = self._status.text()
            n = sum(len(v) for v in sub.values())
            set_ui_text(
                self._status,
                (cur + "\n" if cur else "")
                + f"Calques SIDECAR ({len(sub)} frames, {n} formes) → {out_file}",
            )
        except Exception as ex:
            set_ui_text(self._status, self._status.text() + f"\nErreur SIDECAR : {ex}")

    def _job_ffmpeg(self, out_path, start, end):
        """Coupe via ffmpeg sans re-compression : renvoie True si ffmpeg a reussi."""
        ff = shutil.which("ffmpeg") or shutil.which("ffmpeg.exe")
        src = self._snap.source
        if not ff or not hasattr(src, "cap"):
            return False  # ffmpeg ne peut lire que les vraies videos (VideoSource)
        fps = float(getattr(src, "fps", 25.0) or 25.0)
        t0 = start / fps
        td = (end - start + 1) / fps
        cmd = [ff, "-y", "-i", src.path, "-ss", f"{t0:.6f}", "-t", f"{td:.6f}", "-c", "copy"]
        try:
            proc = subprocess.Popen(
                [*cmd, out_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            return False
        try:
            self._prog.setMaximum(0)  # duree inconnue : barre animee
            while proc.poll() is None:
                yield
        finally:
            if proc.poll() is None:
                proc.kill()  # export annule
        if proc.returncode == 0:
            set_ui_text(self._status, f"Extrait sans re-encodage -> {out_path}")
            return True
        return False

    def _job_stream_copy(self, out_path, start, end, spec):
        ok = yield from self._job_ffmpeg(out_path, start, end)
        if not ok:
            # le conteneur refuse la copie : on re-encode en MPEG-4, frames intactes
            fallback = ExportSpec(fmt="mp4", encoder="mp4v", fps=spec.fps)
            yield from self._job_write(fallback, out_path, range(start, end + 1))

    def _link_or_copy(self, src, dst):
        """Tente symlink, puis lien physique, puis copie. -> 'sym'|'hard'|'copy'."""
        if os.path.lexists(dst):
            try:
                os.remove(dst)
            except OSError:
                pass
        try:
            os.symlink(os.path.abspath(src), dst)
            return "sym"
        except (OSError, RuntimeError, AttributeError):
            pass
        try:
            os.link(src, dst)
            return "hard"
        except (OSError, RuntimeError, AttributeError):
            pass
        shutil.copy2(src, dst)
        return "copy"

    def _job_file_copy(self, folder, start, end, step=1):
        return self._job_copy_files(folder, pruned_indices(start, end, step))

    def _job_copy_files(self, folder, indices):
        """Copie (ou lie) les fichiers sources ``indices``, numerotes en continu."""
        paths = getattr(self._snap.source, "paths", [])
        use_link = (
            hasattr(self, "_symlink_chk")
            and self._symlink_chk.isChecked()
            and self._symlink_chk.isEnabled()
        )
        indices = list(indices)
        self._prog.setMaximum(max(1, len(indices)))
        tally = {"sym": 0, "hard": 0, "copy": 0}
        for i, idx in enumerate(indices):
            if idx < len(paths):
                src_p = paths[idx]
                ext = os.path.splitext(src_p)[1]
                dst = os.path.join(folder, f"frame_{i:05d}{ext}")
                if use_link:
                    tally[self._link_or_copy(src_p, dst)] += 1
                else:
                    shutil.copy2(src_p, dst)
            _write_progress(self._prog, i + 1)
            yield
        if use_link:
            set_ui_text(
                self._status,
                f"Liens créés → {folder}  "
                f"(symlink {tally['sym']}, lien physique {tally['hard']}, "
                f"copie {tally['copy']})",
            )
        else:
            set_ui_text(self._status, f"Fichiers copiés → {folder}")


class SplitExtractDialog(_BackgroundExportMixin, QtWidgets.QDialog):
    """Extraction par morceaux : une liste de plages IN→OUT est exportee en une
    seule fois, chaque morceau nomme {base}_{in}_{out}. Reutilise les ecritures
    par clip de ClipExtractDialog (mp4 / SPECIALIZED / PNG / TIFF), crop ROI compris."""

    def __init__(self, mw, segments, crop_rect=None, zone=None):
        super().__init__(mw)
        self._mw = mw
        # copie triee/nettoyee des morceaux valides
        self._segments = [(int(s), int(e)) for (s, e) in segments if e > s]
        self._init_background_export(ExportSnapshot.from_engine(mw), True)
        self.setWindowTitle(f"Extraire les morceaux  ─  {len(self._segments)} plage(s)")
        self.setMinimumWidth(460)

        vbox = QtWidgets.QVBoxLayout(self)
        total_f = sum(e - s + 1 for (s, e) in self._segments)
        info = QtWidgets.QLabel(
            f"<b>{getattr(mw.source, 'name', '?')}</b><br>"
            f"{len(self._segments)} morceau(x), {total_f} frames au total."
        )
        info.setWordWrap(True)
        vbox.addWidget(info)

        fps_src = float(getattr(mw.source, "fps", mw.fps_spin.value()) or 25.0)
        self._table = self._segment_table(fps_src)
        vbox.addWidget(self._table)

        self._zone = _zone_widget(mw, self._snap, crop_rect, zone, self)
        vbox.addWidget(self._zone)

        first = self._segments[0][0] if self._segments else 0
        self._panel = ExportFormatPanel(
            self._snap.raw(first),
            fps=fps_src,
            window=(self._snap.lo, self._snap.hi),
            allow_copy=hasattr(mw.source, "paths"),
            allow_stream_copy=stream_copy_possible(mw.source),
            show_fps=False,
            parent=self,
        )
        self._panel.setTitle("Format et options (identiques pour tous les morceaux)")
        vbox.addWidget(self._panel)
        # elagage applique a chaque morceau depuis son propre IN
        self._prune = PruneOptions([e - s + 1 for (s, e) in self._segments], settings_of(mw), self)
        vbox.addWidget(self._prune)
        self._prune.changed.connect(self._upd_segment_counts)
        self._panel.changed.connect(self._upd_rate_state)

        self._concat_chk = QtWidgets.QCheckBox("Concaténer les morceaux en une seule sortie")
        self._concat_chk.setToolTip(
            "Images : toutes les frames des morceaux, dans l'ordre, dans un seul\n"
            "dossier, numérotées en continu.\n"
            "MP4 : une seule vidéo qui enchaîne les morceaux, chacun à sa cadence\n"
            "(horodatage variable, aucune frame dupliquée ni perdue)."
        )
        vbox.addWidget(self._concat_chk)
        self._concat_chk.toggled.connect(self._upd_rate_state)
        self._concat_note = QtWidgets.QLabel("")
        self._concat_note.setWordWrap(True)
        self._concat_note.setStyleSheet("color:#999; font-size:11px;")
        vbox.addWidget(self._concat_note)
        self._upd_segment_counts()
        self._upd_rate_state()

        # option symlink (comme en extraction simple) : active seulement pour le
        # format "copy" (séquence, même format entrée=sortie).
        self._symlink_chk = QtWidgets.QCheckBox(
            "Créer des liens au lieu de copier (symlink, sans duplication)"
        )
        vbox.addWidget(self._symlink_chk)
        self._symlink_note = QtWidgets.QLabel("")
        self._symlink_note.setWordWrap(True)
        self._symlink_note.setStyleSheet("color:#e05555; font-size:11px;")
        vbox.addWidget(self._symlink_note)
        self._panel.changed.connect(self._upd_symlink_state)
        self._zone.changed.connect(self._upd_zone_state)
        self._upd_zone_state()

        self._sidecar_chk = QtWidgets.QCheckBox(
            "Exporter aussi les calques (SIDECAR, .ver) et données plugin par morceau"
        )
        self._sidecar_chk.setToolTip(
            "Écrit à côté de CHAQUE morceau, ré-indexés sur sa plage :\n"
            "• les calques SIDECAR (overlays.sidecar)\n"
            "• les annotations .ver / YOLO\n"
            "• les CSV/TSV déposés sur les plugins actifs (si colonne de frame)"
        )
        has_side = bool(getattr(mw, "_annotations", {})) or bool(getattr(mw, "overlays", {}))
        self._sidecar_chk.setChecked(has_side)
        vbox.addWidget(self._sidecar_chk)

        name_row = QtWidgets.QHBoxLayout()
        name_row.addWidget(QtWidgets.QLabel("Nom commun :"))
        self._name_edit = QtWidgets.QLineEdit(getattr(mw.source, "stem", "clip") or "clip")
        self._name_edit.setToolTip(
            "Chaque morceau est nommé {nom}_{frameIN}_{frameOUT}.\n"
            "Morceaux concaténés : une seule sortie {nom}_concat."
        )
        name_row.addWidget(self._name_edit, 1)
        vbox.addLayout(name_row)

        self._prog = QtWidgets.QProgressBar()
        self._prog.setVisible(False)
        vbox.addWidget(self._prog)
        self._status = QtWidgets.QLabel("")
        self._status.setWordWrap(True)
        vbox.addWidget(self._status)

        row = QtWidgets.QHBoxLayout()
        self._go = QtWidgets.QPushButton("Extraire tous les morceaux...")
        self._go.clicked.connect(self._extract_all)
        row.addWidget(self._go)
        row.addStretch(1)
        btn_close = QtWidgets.QPushButton("Fermer")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        vbox.addLayout(row)

    def _upd_zone_state(self):
        _apply_zone_state(self._zone, self._panel)
        self._freeze_zone()
        self._upd_symlink_state()

    def _upd_symlink_state(self):
        _apply_symlink_state(self._symlink_chk, self._symlink_note, self._panel)

    # -- liste des morceaux : plage, frames en sortie, cadence MP4 --------------
    _COL_FRAMES, _COL_FPS = 2, 3

    def _segment_table(self, fps):
        table = QtWidgets.QTableWidget(len(self._segments), 4)
        # le traducteur de la fenetre ne parcourt pas les en-tetes de table
        table.setHorizontalHeaderLabels(
            [ui_text(self, t) for t in ("Morceau", "Plage", "Frames", "Cadence MP4")]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        table.horizontalHeader().setStretchLastSection(True)
        table.setMaximumHeight(150)
        self._rate_spins = []
        for row, (s, e) in enumerate(self._segments):
            table.setItem(row, 0, QtWidgets.QTableWidgetItem(f"#{row + 1}"))
            table.setItem(row, 1, QtWidgets.QTableWidgetItem(f"{s} → {e}"))
            table.setItem(row, self._COL_FRAMES, QtWidgets.QTableWidgetItem(""))
            spin = QtWidgets.QDoubleSpinBox()
            spin.setRange(0.1, 480.0)
            spin.setDecimals(2)
            spin.setSuffix(" fps")
            spin.setValue(fps)
            spin.setToolTip(
                "Cadence de lecture de ce morceau dans le MP4. Elle ne change ni\n"
                "le nombre de frames écrites, ni leur taille."
            )
            spin.valueChanged.connect(self._upd_rate_state)
            table.setCellWidget(row, self._COL_FPS, spin)
            self._rate_spins.append(spin)
        table.resizeColumnsToContents()
        return table

    def segment_rates(self):
        """Cadence MP4 de chaque morceau, dans l'ordre de la liste."""
        return [spin.value() for spin in self._rate_spins]

    def set_segment_rates(self, rates):
        for spin, fps in zip(self._rate_spins, rates):
            spin.setValue(float(fps))

    def _upd_segment_counts(self):
        step = self._prune.step()
        for row, (s, e) in enumerate(self._segments):
            item = self._table.item(row, self._COL_FRAMES)
            kept = pruned_count(e - s + 1, step)
            item.setText(str(kept) if step == 1 else f"{kept} / {e - s + 1}")

    def _rates_apply(self):
        spec = self._panel.spec()
        return spec.fmt == "mp4" and not spec.stream_copy

    def _upd_rate_state(self, *_args):
        rates_on = self._rates_apply()
        for spin in self._rate_spins:
            spin.setEnabled(rates_on)
        self._table.setColumnHidden(self._COL_FPS, not rates_on)
        note = ""
        if self._concat_chk.isChecked() and rates_on and len(set(self.segment_rates())) > 1:
            if find_ffmpeg() is None:
                note = (
                    "Cadences différentes : la concaténation MP4 demande ffmpeg "
                    "(horodatage variable)."
                )
            else:
                note = (
                    "Cadences différentes : un seul MP4 à horodatage variable, chaque "
                    "frame gardée une fois avec la durée de son morceau."
                )
        set_ui_text(self._concat_note, note)
        self._concat_note.setVisible(bool(note))

    def _sanitize(self, name):
        keep = "-_.() "
        return "".join(c for c in name if c.isalnum() or c in keep).strip() or "clip"

    def _set_ui(self, running):
        self._go.setEnabled(not running)
        self._zone.setEnabled(not running)
        self._prog.setVisible(running)

    def _extract_all(self):
        if not self._segments:
            set_ui_text(self._status, "Aucun morceau valide à extraire.")
            return
        base = self._sanitize(self._name_edit.text())
        spec = self._panel.spec()
        rates = self.segment_rates() if self._rates_apply() else [spec.fps] * len(self._segments)
        concat = self._concat_chk.isChecked()
        if concat and spec.fmt == "mp4" and len(set(rates)) > 1 and find_ffmpeg() is None:
            set_ui_text(
                self._status,
                "Cadences différentes : la concaténation MP4 demande ffmpeg (horodatage variable).",
            )
            return
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, ui_text(self, "Dossier de destination des morceaux...")
        )
        if not folder:
            return
        with_sidecars = self._sidecar_chk.isChecked()
        step = self._prune.step()
        self._freeze_zone()
        if concat:
            job = self._job_concat(folder, spec, base, with_sidecars, step, rates)
        else:
            job = self._job_all(folder, spec, base, with_sidecars, step, rates)
        self._launch(job)

    def _helper_dialog(self, start, end):
        """Dialogue-clip cache reutilise pour l'ecriture : il partage l'etat fige
        et ses widgets de progression/statut sont routes vers les notres."""
        d = ClipExtractDialog(
            self._mw, start, end, has_in_out=False, snapshot=self._snap, zone="full"
        )
        d._geom = self._geom
        d._prog = self._prog
        d._status = self._status
        if self._panel.fmt() == "copy":
            # propage le choix symlink au dialogue-clip cache
            d._symlink_chk.setEnabled(True)
            d._symlink_chk.setChecked(self._symlink_chk.isChecked())
        return d

    _EXTENSIONS = {"mp4": ".mp4", "specialized": ".specialized"}

    def _job_concat(self, folder, spec, base, with_sidecars, step, rates):
        """Une seule sortie qui enchaine les morceaux dans l'ordre de la liste."""
        ranges = self._segments
        indices = [frame for _out, frame in _kept_frames(ranges, step)]
        dest = os.path.join(folder, f"{base}_concat" + self._EXTENSIONS.get(spec.fmt, ""))
        d = self._helper_dialog(*ranges[0])
        writers = []
        try:
            if spec.is_folder:
                os.makedirs(dest, exist_ok=True)
            if spec.fmt == "copy":
                yield from d._job_copy_files(dest, indices)
            elif spec.fmt == "mp4":
                if spec.stream_copy:
                    # une copie de flux ne sait pas enchainer des plages : re-encodage
                    spec = ExportSpec(fmt="mp4", encoder="mp4v", fps=spec.fps)
                if len(set(rates)) <= 1:
                    yield from d._job_write(replace(spec, fps=rates[0]), dest, indices)
                else:
                    counts = [pruned_count(e - s + 1, step) for (s, e) in ranges]

                    def make_writer(final_spec):
                        writer = VariableRateMp4Writer(dest, final_spec, list(zip(counts, rates)))
                        writers.append(writer)
                        return writer

                    yield from d._job_write(spec, dest, indices, make_writer=make_writer)
            else:
                yield from d._job_write(spec, dest, indices)
            if writers:
                self._report_variable_rate(writers[0], rates)
            if with_sidecars:
                d._export_sidecar_ranges(dest, ranges, spec.is_folder, step)
            if self._zone.heatmap():
                frames = [f for (s, e) in ranges for f in range(s, e + 1)]
                yield from self._job_heatmap(self._heatmap_path(dest, spec.is_folder), frames)
        finally:
            d.deleteLater()

    def _report_variable_rate(self, writer, rates):
        listed = " / ".join(f"{fps:g}" for fps in rates)
        line = f"Cadence variable : {listed} fps."
        if writer.filled:
            line += f" {writer.filled} frame(s) illisible(s) remplacée(s) par la précédente."
        set_ui_text(self._status, self._status.text() + "\n" + line)

    def _job_all(self, folder, spec, base, with_sidecars, step=1, rates=None):
        rates = rates or [spec.fps] * len(self._segments)
        done = 0
        errors = 0
        for (s, e), fps in zip(self._segments, rates):
            tag = f"{base}_{s}_{e}"
            d = self._helper_dialog(s, e)
            is_folder = spec.is_folder
            seg_spec = replace(spec, fps=fps) if spec.fmt == "mp4" else spec
            dest = os.path.join(folder, tag + self._EXTENSIONS.get(spec.fmt, ""))
            try:
                if is_folder:
                    os.makedirs(dest, exist_ok=True)
                yield from d._job_for(seg_spec, dest, s, e, step)
                if with_sidecars:
                    d._export_sidecars(dest, s, e, is_folder, step)
                if self._zone.heatmap():
                    path = self._heatmap_path(dest, is_folder)
                    yield from self._job_heatmap(path, range(s, e + 1))
                done += 1
            except Exception as ex:
                errors += 1
                set_ui_text(self._status, f"Erreur sur {tag} : {ex}")
            finally:
                d.deleteLater()
            set_ui_text(
                self._status,
                f"{done}/{len(self._segments)} morceau(x) exporté(s) -> {folder}"
                + (f"  ({errors} erreur(s))" if errors else ""),
            )
            yield


class RoiConvertDialog(ClipExtractDialog):
    """« Convertir... » de l'onglet ROI : le dialogue Convertir de toute la
    sequence, preregle sur la ROI (suivie si un suivi .ver est actif)."""

    def __init__(self, mw):
        count = mw.source.count if mw.source is not None else 1
        super().__init__(mw, 0, max(0, count - 1), has_in_out=False, zone="roi")
        self.setWindowTitle("Convertir la ROI")


class Mp4OptionsDialog(QtWidgets.QDialog):
    """Options MP4 d'une composition multi-vues (frames deja rendues)."""

    def __init__(self, parent, fps):
        super().__init__(parent)
        self.setWindowTitle("Options de la vidéo MP4")
        self.setMinimumWidth(420)
        vbox = QtWidgets.QVBoxLayout(self)
        self.panel = ExportFormatPanel(None, fps=fps, formats=("mp4",), parent=self)
        vbox.addWidget(self.panel)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        vbox.addWidget(buttons)
