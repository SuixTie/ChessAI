"""End-to-end recognition of the board inside an ROI image."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import numpy as np

from vision.board_calibration import CalibrationStore
from vision.board_detector import BoardDetection, BoardDetector, crop_board, split_squares
from vision.fen_generator import (
    grid_to_placement,
    resolve_orientation,
    resolve_orientation_info,
    visual_square_index,
)
from vision.piece_recognition import GridRecognition, RecognitionUnavailable, recognize_grid, trimmed_confidence

log = logging.getLogger(__name__)


@dataclass
class AnalyzeOptions:
    orientation_setting: str = "auto"
    previous_orientation: str = "white"
    previous_orientation_resolved: bool = False
    previous_placement: str = ""
    detection_sensitivity: float = 0.5
    auto_detect_board: bool = True
    use_templates: bool = True
    fallback_heuristic: bool = True
    min_confidence: float = 0.60


@dataclass
class RecognitionFrameResult:
    visual_grid: list[list[str]]
    confidences: list[list[float]]
    uncertain_cells: list[tuple[int, int]]
    uncertain_squares: list[int]
    placement_fen: str
    orientation: str
    confidence: float
    source: str  # user | builtin | heuristic | none
    board_rect: tuple[int, int, int, int]  # ROI coordinates
    board_rect_abs: tuple[int, int, int, int]  # physical virtual-desktop coordinates
    monitor_rect: tuple[int, int, int, int]
    roi_rect: tuple[int, int, int, int]
    frame_size: tuple[int, int]
    stable: bool = False
    scan_id: int = 0
    timestamp: float = field(default_factory=time.time)
    detection_confidence: float = 0.0
    detection_method: str = "grid"
    error: str = ""
    orientation_resolved: bool = True


@dataclass
class CalibrationContext:
    """Everything the calibration dialog needs for its interactive canvas."""

    roi_bgr: np.ndarray
    board_rect: tuple[int, int, int, int]
    detection: BoardDetection
    grid: GridRecognition
    squares_rgb: list[list[np.ndarray]]
    orientation: str
    placement_fen: str
    confidence: float
    monitor_index: int
    monitor_rect: tuple[int, int, int, int]
    roi_rect: tuple[int, int, int, int]
    board_rect_abs: tuple[int, int, int, int]
    orientation_resolved: bool = True


    def as_snapshot(self) -> RecognitionFrameResult:
        """Use the exact calibration frame and labels, without another screenshot."""
        h, w = self.roi_bgr.shape[:2]
        return RecognitionFrameResult(
            visual_grid=self.grid.labels, confidences=self.grid.confidences,
            uncertain_cells=list(self.grid.uncertain),
            uncertain_squares=[visual_square_index(r, c, self.orientation) for r, c in self.grid.uncertain],
            placement_fen=self.placement_fen, orientation=self.orientation,
            confidence=self.confidence, source=self.grid.source, board_rect=self.board_rect,
            board_rect_abs=self.board_rect_abs, monitor_rect=self.monitor_rect,
            roi_rect=self.roi_rect, frame_size=(w, h), stable=True,
            detection_method=self.detection.method, detection_confidence=self.detection.confidence,
            orientation_resolved=self.orientation_resolved,
        )


class BoardAnalyzer:
    """Combines board detection, piece recognition, orientation and FEN output."""

    def __init__(self, store: CalibrationStore) -> None:
        self.store = store

    def detect(self, frame_bgr: np.ndarray, options: AnalyzeOptions) -> BoardDetection:
        detector = BoardDetector(options.detection_sensitivity)
        return detector.detect(frame_bgr, auto_detect=options.auto_detect_board)

    def analyze(
        self,
        frame_bgr: np.ndarray,
        options: AnalyzeOptions,
        cached_rect: tuple[int, int, int, int] | None = None,
        force_detect: bool = False,
    ) -> tuple[RecognitionFrameResult | None, BoardDetection | None]:
        """Analyze an ROI frame.

        Returns ``(result, detection)``; ``detection`` is non-None when the board
        grid was (re)detected in this call.  On recoverable recognition failure
        ``result`` contains an ``error`` message instead of raising.
        """
        detection: BoardDetection | None = None
        if force_detect or cached_rect is None:
            detection = self.detect(frame_bgr, options)
            rect = detection.rect
            det_conf = detection.confidence
            det_method = detection.method
        else:
            rect = cached_rect
            det_conf = 0.0
            det_method = "cached"
        x, y, w, h = rect
        fh, fw = frame_bgr.shape[:2]
        if w < 16 or h < 16 or x < 0 or y < 0 or x + w > fw or y + h > fh:
            return None, detection
        try:
            board_crop = crop_board(frame_bgr, rect)
            squares = split_squares(board_crop, size=64)
            grid = recognize_grid(
                squares,
                self.store,
                use_templates=options.use_templates,
                fallback_heuristic=options.fallback_heuristic,
            )
            orientation_info = resolve_orientation_info(
                grid.labels,
                setting=options.orientation_setting,
                previous=options.previous_orientation,
                previous_placement=options.previous_placement,
                previous_resolved=options.previous_orientation_resolved,
            )
            orientation = orientation_info.orientation
            placement = grid_to_placement(grid.labels, orientation)
            uncertain_squares = [visual_square_index(r, c, orientation) for r, c in grid.uncertain]
            confidence = trimmed_confidence(grid)
            result = RecognitionFrameResult(
                visual_grid=grid.labels,
                confidences=grid.confidences,
                uncertain_cells=list(grid.uncertain),
                uncertain_squares=uncertain_squares,
                placement_fen=placement,
                orientation=orientation,
                confidence=confidence,
                source=grid.source,
                board_rect=rect,
                board_rect_abs=(0, 0, w, h),  # filled by the capture worker
                monitor_rect=(0, 0, 0, 0),
                roi_rect=(0, 0, fw, fh),
                frame_size=(fw, fh),
                detection_confidence=det_conf,
                detection_method=det_method,
                orientation_resolved=orientation_info.resolved,
            )
            return result, detection
        except RecognitionUnavailable as exc:
            log.warning("Recognition unavailable: %s", exc)
            return (
                RecognitionFrameResult(
                    visual_grid=[["."] * 8 for _ in range(8)],
                    confidences=[[0.0] * 8 for _ in range(8)],
                    uncertain_cells=[], uncertain_squares=[], placement_fen="",
                    orientation=options.previous_orientation, confidence=0.0, source="none",
                    board_rect=rect, board_rect_abs=(0, 0, w, h), monitor_rect=(0, 0, 0, 0),
                    roi_rect=(0, 0, fw, fh), frame_size=(fw, fh),
                    detection_confidence=det_conf, detection_method=det_method,
                    error=str(exc),
                ),
                detection,
            )
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Recognition failed")
            return (
                RecognitionFrameResult(
                    visual_grid=[["."] * 8 for _ in range(8)],
                    confidences=[[0.0] * 8 for _ in range(8)],
                    uncertain_cells=[], uncertain_squares=[], placement_fen="",
                    orientation=options.previous_orientation, confidence=0.0, source="none",
                    board_rect=rect, board_rect_abs=(0, 0, w, h), monitor_rect=(0, 0, 0, 0),
                    roi_rect=(0, 0, fw, fh), frame_size=(fw, fh),
                    detection_confidence=det_conf, detection_method=det_method,
                    error=f"Recognition error: {exc}",
                ),
                detection,
            )

    def calibration_context(
        self,
        frame_bgr: np.ndarray,
        options: AnalyzeOptions,
        monitor_index: int,
        monitor_rect: tuple[int, int, int, int],
        roi_rect: tuple[int, int, int, int],
    ) -> CalibrationContext:
        detection = self.detect(frame_bgr, options)
        rect = detection.rect
        x, y, w, h = rect
        board_crop = crop_board(frame_bgr, rect)
        squares = split_squares(board_crop, size=64)
        grid = recognize_grid(
            squares, self.store, use_templates=options.use_templates, fallback_heuristic=options.fallback_heuristic
        )
        orientation_info = resolve_orientation_info(
            grid.labels,
            setting=options.orientation_setting,
            previous=options.previous_orientation,
            previous_placement=options.previous_placement,
            previous_resolved=options.previous_orientation_resolved,
        )
        orientation = orientation_info.orientation
        placement = grid_to_placement(grid.labels, orientation)
        confidence = trimmed_confidence(grid)
        board_abs = (roi_rect[0] + x, roi_rect[1] + y, w, h)
        return CalibrationContext(
            roi_bgr=frame_bgr,
            board_rect=rect,
            detection=detection,
            grid=grid,
            squares_rgb=squares,
            orientation=orientation,
            placement_fen=placement,
            confidence=confidence,
            monitor_index=monitor_index,
            monitor_rect=monitor_rect,
            roi_rect=roi_rect,
            board_rect_abs=board_abs,
            orientation_resolved=orientation_info.resolved,
        )


def heuristic_allowed(options: AnalyzeOptions) -> bool:
    return bool(options.fallback_heuristic)
