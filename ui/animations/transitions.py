"""Reusable subtle Qt animations (fade, press pulse)."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget


def fade_in(widget: QWidget, duration: int = 220, delay: int = 0) -> QPropertyAnimation | None:
    """Fade a widget in. Keeps a reference on the widget so it is not GC'd."""
    if duration <= 0:
        return None
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _start():
        anim.start()

    def _finish():
        # Remove the effect so native child rendering and drop shadows remain crisp.
        widget.setGraphicsEffect(None)

    anim.finished.connect(_finish)
    if delay > 0:
        QTimer.singleShot(delay, _start)
    else:
        _start()
    widget._fade_anim = anim  # type: ignore[attr-defined]
    return anim


def pop_pulse(widget: QWidget, duration: int = 180) -> None:
    """Brief opacity pulse used to acknowledge copy/apply actions."""
    effect = widget.graphicsEffect()
    if effect is not None and not isinstance(effect, QGraphicsOpacityEffect):
        return
    if effect is None:
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setKeyValueAt(0.0, 1.0)
    anim.setKeyValueAt(0.4, 0.55)
    anim.setKeyValueAt(1.0, 1.0)
    anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    anim.start()
    widget._pulse_anim = anim  # type: ignore[attr-defined]
