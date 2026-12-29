"""Liquid-glass theme tokens, theme manager and application stylesheet.

The visual language follows Apple's macOS / visionOS glass materials: layered
translucent surfaces, soft ambient colour blobs, hairline highlights, rounded
geometry and restrained accent colours.  Everything is themeable at runtime.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from string import Template

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication

from app.paths import resource_path


@dataclass
class Palette:
    bg0: str
    bg1: str
    bg2: str
    blob1: tuple[int, int, int, int]
    blob2: tuple[int, int, int, int]
    blob3: tuple[int, int, int, int]
    text: str
    text_secondary: str
    text_tertiary: str
    muted: str
    card_top: str
    card_bottom: str
    card_border: str
    card_highlight: str
    card_shadow: tuple[int, int, int, int]
    inset_bg: str
    inset_border: str
    input_bg: str
    input_border: str
    hover_bg: str
    pressed_bg: str
    divider: str
    popup_bg: str
    tooltip_bg: str
    scrollbar: str
    scrollbar_hover: str
    glass_button_bg: str
    glass_button_hover: str
    glass_button_border: str
    danger: str
    danger_hover: str
    danger_soft: str
    warning: str
    warning_soft: str
    success: str
    success_soft: str
    dim_overlay: tuple[int, int, int, int]


DARK_BASE = dict(
    bg0="#070B14", bg1="#0F1729", bg2="#0A101D",
    blob1=(64, 120, 255, 90), blob2=(124, 82, 255, 70), blob3=(30, 190, 170, 45),
    text="#F5F7FC", text_secondary="#A9B3C7", text_tertiary="#7C88A0", muted="#5D6982",
    card_top="rgba(255, 255, 255, 30)", card_bottom="rgba(255, 255, 255, 13)",
    card_border="rgba(255, 255, 255, 34)", card_highlight="rgba(255, 255, 255, 60)",
    card_shadow=(0, 0, 0, 110),
    inset_bg="rgba(4, 8, 18, 92)", inset_border="rgba(255, 255, 255, 16)",
    input_bg="rgba(4, 8, 18, 120)", input_border="rgba(255, 255, 255, 26)",
    hover_bg="rgba(255, 255, 255, 22)", pressed_bg="rgba(255, 255, 255, 32)",
    divider="rgba(255, 255, 255, 20)",
    popup_bg="rgba(22, 28, 44, 248)", tooltip_bg="rgba(20, 26, 42, 245)",
    scrollbar="rgba(255, 255, 255, 42)", scrollbar_hover="rgba(255, 255, 255, 80)",
    glass_button_bg="rgba(255, 255, 255, 20)", glass_button_hover="rgba(255, 255, 255, 34)",
    glass_button_border="rgba(255, 255, 255, 38)",
    danger="#FF5A52", danger_hover="#FF746C", danger_soft="rgba(255, 82, 74, 42)",
    warning="#FFC14D", warning_soft="rgba(255, 184, 58, 36)",
    success="#4BE3A3", success_soft="rgba(54, 211, 153, 34)",
    dim_overlay=(3, 6, 14, 150),
)

LIGHT_BASE = dict(
    bg0="#E8EEF8", bg1="#F6F1EC", bg2="#E9F0F7",
    blob1=(80, 145, 255, 78), blob2=(180, 130, 255, 62), blob3=(70, 210, 190, 52),
    text="#111827", text_secondary="#4F5D73", text_tertiary="#76839A", muted="#9AA5B8",
    card_top="rgba(255, 255, 255, 200)", card_bottom="rgba(255, 255, 255, 132)",
    card_border="rgba(255, 255, 255, 235)", card_highlight="rgba(255, 255, 255, 255)",
    card_shadow=(32, 48, 84, 42),
    inset_bg="rgba(255, 255, 255, 120)", inset_border="rgba(17, 24, 39, 22)",
    input_bg="rgba(255, 255, 255, 165)", input_border="rgba(17, 24, 39, 30)",
    hover_bg="rgba(17, 24, 39, 16)", pressed_bg="rgba(17, 24, 39, 26)",
    divider="rgba(17, 24, 39, 24)",
    popup_bg="rgba(252, 253, 255, 250)", tooltip_bg="rgba(245, 247, 252, 250)",
    scrollbar="rgba(17, 24, 39, 55)", scrollbar_hover="rgba(17, 24, 39, 100)",
    glass_button_bg="rgba(255, 255, 255, 150)", glass_button_hover="rgba(255, 255, 255, 225)",
    glass_button_border="rgba(17, 24, 39, 26)",
    danger="#F0453B", danger_hover="#FF5B51", danger_soft="rgba(240, 69, 59, 30)",
    warning="#C77A0A", warning_soft="rgba(240, 165, 40, 34)",
    success="#0D9F73", success_soft="rgba(16, 185, 129, 32)",
    dim_overlay=(12, 18, 32, 120),
)

ACCENTS = {
    "blue": {"dark": "#5B9BFF", "light": "#2F7DF6", "hover_dark": "#76ACFF", "hover_light": "#4A91FF", "soft_dark": "rgba(91, 155, 255, 46)", "soft_light": "rgba(47, 125, 246, 34)", "fg": "#FFFFFF"},
    "violet": {"dark": "#A98BFF", "light": "#7B5CF5", "hover_dark": "#BBA2FF", "hover_light": "#9278FF", "soft_dark": "rgba(169, 139, 255, 46)", "soft_light": "rgba(123, 92, 245, 32)", "fg": "#FFFFFF"},
    "mint": {"dark": "#4BE0BC", "light": "#0FAE8A", "hover_dark": "#6CE8C9", "hover_light": "#23C29D", "soft_dark": "rgba(75, 224, 188, 40)", "soft_light": "rgba(15, 174, 138, 28)", "fg": "#05221C"},
    "amber": {"dark": "#FFC15A", "light": "#DE8A00", "hover_dark": "#FFD07D", "hover_light": "#F09D17", "soft_dark": "rgba(255, 193, 90, 38)", "soft_light": "rgba(222, 138, 0, 28)", "fg": "#2A1B00"},
}

BOARD_PALETTES = {
    "sage": {"light": "#F1ECE1", "light_alt": "#E8E1D3", "dark": "#6F8D8A", "dark_alt": "#63817E", "coord_on_light": "#6E7C7A", "coord_on_dark": "#F0EADD"},
    "slate": {"light": "#E8ECF3", "light_alt": "#DCE3EE", "dark": "#5C6F8C", "dark_alt": "#516480", "coord_on_light": "#55637A", "coord_on_dark": "#F2F5FA"},
    "walnut": {"light": "#F0D9B5", "light_alt": "#E5C9A0", "dark": "#B58863", "dark_alt": "#A47651", "coord_on_light": "#7B5738", "coord_on_dark": "#F6E7D2"},
}


@dataclass
class ThemeTokens:
    name: str = "dark"
    accent_name: str = "blue"
    palette: Palette = field(default_factory=lambda: Palette(**DARK_BASE))
    accent: str = "#5B9BFF"
    accent_hover: str = "#76ACFF"
    accent_soft: str = "rgba(91, 155, 255, 46)"
    accent_fg: str = "#FFFFFF"
    body_font: str = "Segoe UI"
    display_font: str = "Segoe UI"
    mono_font: str = "Consolas"
    is_dark: bool = True

    def color(self, value: str, alpha: int | None = None) -> QColor:
        c = QColor(value)
        if alpha is not None:
            c.setAlpha(alpha)
        return c

    def board_palette(self, board_style: str) -> dict[str, str]:
        return BOARD_PALETTES.get(board_style, BOARD_PALETTES["sage"])


def _detect_fonts() -> tuple[str, str, str]:
    families = set()
    try:
        families = set(QFontDatabase.families())
    except Exception:
        pass
    body = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Arial") if f in families), "Segoe UI")
    display = next((f for f in ("Segoe UI Variable Display", body, "Segoe UI", "Arial") if f in families), body)
    mono = next((f for f in ("Cascadia Code", "Cascadia Mono", "Consolas", "Courier New") if f in families), "Consolas")
    return body, display, mono


class ThemeManager(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.tokens = ThemeTokens()
        self._stylesheets: dict[str, str] = {}

    def apply(self, theme_name: str, accent_name: str) -> ThemeTokens:
        theme_name = "light" if str(theme_name).lower() == "light" else "dark"
        accent_name = accent_name if accent_name in ACCENTS else "blue"
        base = LIGHT_BASE if theme_name == "light" else DARK_BASE
        acc = ACCENTS[accent_name]
        body, display, mono = _detect_fonts()
        p = Palette(**base)
        tokens = ThemeTokens(
            name=theme_name,
            accent_name=accent_name,
            palette=p,
            accent=acc[f"{theme_name}"],
            accent_hover=acc[f"hover_{theme_name}"],
            accent_soft=acc[f"soft_{theme_name}"],
            accent_fg=acc["fg"],
            body_font=body,
            display_font=display,
            mono_font=mono,
            is_dark=(theme_name == "dark"),
        )
        self.tokens = tokens
        self.changed.emit()
        return tokens


theme_manager = ThemeManager()


def tokens() -> ThemeTokens:
    return theme_manager.tokens


def rgba(c: QColor, alpha: int | None = None) -> str:
    if alpha is not None:
        c.setAlpha(alpha)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alpha()})"


# ---------------------------------------------------------------------------
# Global stylesheet
# ---------------------------------------------------------------------------

def _qss_url(path) -> str:
    return str(path).replace("\\", "/")


def build_stylesheet(t: ThemeTokens | None = None) -> str:
    t = t or tokens()
    p = t.palette
    check_light = _qss_url(resource_path("icons", "check-black.svg"))
    check_dark = _qss_url(resource_path("icons", "check-white.svg"))
    check_url = check_dark if t.is_dark else check_light
    # On an accent-coloured checkbox the check must contrast with the accent.
    if t.accent_name == "mint":
        check_url = check_light
    elif t.is_dark and t.accent_name == "amber":
        check_url = check_light

    tpl = Template(
        r"""
* {
    outline: none;
}
QWidget {
    color: $text;
    font-family: "$body_font";
    font-size: 13px;
    selection-background-color: $accent;
    selection-color: $accent_fg;
}
QWidget#windowRoot, QWidget#dialogRoot {
    background: transparent;
}
QLabel {
    background: transparent;
    color: $text;
    font-size: 13px;
}
QLabel[role="title"] {
    font-family: "$display_font";
    font-size: 26px;
    font-weight: 700;
    color: $text;
}
QLabel[role="pagetitle"] {
    font-family: "$display_font";
    font-size: 23px;
    font-weight: 750;
    color: $text;
}
QLabel[role="pagedesc"] {
    color: $text_secondary;
    font-size: 12px;
}
QLabel[role="rowtitle"] {
    font-size: 13px;
    font-weight: 600;
    color: $text;
}
QLabel[role="heading"] {
    font-family: "$display_font";
    font-size: 16px;
    font-weight: 650;
    color: $text;
}
QLabel[role="subheading"] {
    font-family: "$display_font";
    font-size: 14px;
    font-weight: 600;
    color: $text;
}
QLabel[role="secondary"] {
    color: $text_secondary;
    font-size: 12px;
}
QLabel[role="tertiary"] {
    color: $text_tertiary;
    font-size: 11px;
}
QLabel[role="eyebrow"] {
    color: $text_tertiary;
    font-size: 10px;
    font-weight: 700;
}
QLabel[role="badge"] {
    background-color: $inset_bg;
    border: 1px solid $inset_border;
    border-radius: 9px;
    padding: 3px 9px;
    color: $text_secondary;
    font-size: 11px;
    font-weight: 600;
}
QLabel[role="chip"] {
    background-color: $inset_bg;
    border: 1px solid $inset_border;
    border-radius: 10px;
    padding: 4px 10px;
    color: $text_secondary;
    font-size: 12px;
    font-weight: 600;
}
QLabel[role="mono"] {
    font-family: "$mono_font";
    font-size: 11px;
    color: $text_secondary;
}
QLabel[role="warning"] {
    color: $warning;
    font-size: 12px;
}
QLabel[role="danger"] {
    color: $danger;
    font-size: 12px;
}
QLabel[role="success"] {
    color: $success;
    font-size: 12px;
}
QLabel[role="brand"] {
    font-family: "$display_font";
    font-size: 19px;
    font-weight: 750;
    color: $text;
}
QLabel[role="bigMove"] {
    font-family: "$display_font";
    font-size: 38px;
    font-weight: 750;
    color: $text;
}
QLabel[role="eval"] {
    font-family: "$display_font";
    font-size: 25px;
    font-weight: 700;
    color: $text;
}

QPushButton {
    background-color: transparent;
    color: $text;
    border: 1px solid transparent;
    border-radius: 12px;
    padding: 9px 15px;
    font-family: "$body_font";
    font-size: 13px;
    font-weight: 600;
    min-height: 20px;
}
QPushButton:hover {
    background-color: $hover_bg;
}
QPushButton:pressed {
    background-color: $pressed_bg;
}
QPushButton:disabled {
    color: $muted;
    background-color: transparent;
    border-color: transparent;
}
QPushButton[variant="primary"] {
    background-color: $accent;
    color: $accent_fg;
    border: 1px solid $accent_highlight;
    padding: 10px 18px;
    font-weight: 700;
}
QPushButton[variant="primary"]:hover {
    background-color: $accent_hover;
}
QPushButton[variant="primary"]:pressed {
    background-color: $accent;
}
QPushButton[variant="primary"]:disabled {
    background-color: $disabled_fill;
    color: $muted;
    border-color: $divider;
}
QPushButton[variant="secondary"] {
    background-color: $glass_button_bg;
    border: 1px solid $glass_button_border;
}
QPushButton[variant="secondary"]:hover {
    background-color: $glass_button_hover;
}
QPushButton[variant="secondary"]:disabled {
    background-color: $inset_bg;
    border-color: $inset_border;
    color: $muted;
}
QPushButton[variant="soft"] {
    background-color: $accent_soft;
    color: $accent_text_on_soft;
    border: 1px solid $accent_soft_border;
}
QPushButton[variant="soft"]:hover {
    background-color: $accent_soft_hover;
}
QPushButton[variant="soft"]:disabled {
    background-color: $inset_bg;
    color: $muted;
    border-color: $inset_border;
}
QPushButton[variant="ghost"] {
    background-color: transparent;
    border: 1px solid transparent;
    color: $text_secondary;
}
QPushButton[variant="ghost"]:hover {
    background-color: $hover_bg;
    color: $text;
}
QPushButton[variant="danger-soft"] {
    background-color: $danger_soft;
    color: $danger;
    border: 1px solid $danger_soft_border;
}
QPushButton[variant="danger-soft"]:hover {
    background-color: $danger_hover;
    color: #FFFFFF;
}
QPushButton[variant="stop"] {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FF655D, stop:1 #E0352D);
    color: #FFFFFF;
    border: 1px solid rgba(255, 255, 255, 0.38);
    font-family: "$display_font";
    font-weight: 800;
    font-size: 14px;
    padding: 10px 22px;
    border-radius: 15px;
}
QPushButton[variant="stop"]:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FF7A73, stop:1 #EA463E);
}
QPushButton[variant="stop"]:pressed {
    background-color: #D42E27;
}
QPushButton[variant="window"], QPushButton[variant="window-close"] {
    background-color: transparent;
    border-radius: 9px;
    padding: 0px;
    min-height: 0px;
}
QPushButton[variant="window"]:hover {
    background-color: $hover_bg;
}
QPushButton[variant="window-close"]:hover {
    background-color: #E5484D;
}
QPushButton[variant="nav"] {
    background-color: transparent;
    border-radius: 11px;
    padding: 10px 12px;
    text-align: left;
    font-weight: 600;
    color: $text_secondary;
}
QPushButton[variant="nav"]:hover {
    background-color: $hover_bg;
    color: $text;
}
QPushButton[variant="nav"]:checked {
    background-color: $accent_soft;
    color: $accent_text_on_soft;
    border: 1px solid $accent_soft_border;
}
QPushButton[variant="preset"] {
    background-color: $glass_button_bg;
    border: 1px solid $glass_button_border;
    border-radius: 14px;
    padding: 11px 12px;
    text-align: left;
    font-weight: 600;
}
QPushButton[variant="preset"]:hover {
    background-color: $glass_button_hover;
}
QPushButton[variant="preset"][active="true"] {
    background-color: $accent_soft;
    border: 1px solid $accent;
    color: $accent_text_on_soft;
}
QPushButton[stepper="true"] {
    padding: 0px;
    min-height: 0px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
}
QPushButton[stepper="true"]:hover {
    background-color: $hover_bg;
}
QPushButton[variant="chip"] {
    background-color: $inset_bg;
    border: 1px solid $inset_border;
    border-radius: 10px;
    padding: 6px 12px;
    font-size: 12px;
    color: $text_secondary;
}
QPushButton[variant="chip"]:hover {
    background-color: $hover_bg;
    color: $text;
}

QToolButton[variant="palette"] {
    background-color: $glass_button_bg;
    border: 1px solid $glass_button_border;
    border-radius: 11px;
    padding: 2px;
    color: $text_secondary;
    font-size: 9px;
    font-weight: 600;
}
QToolButton[variant="palette"]:hover {
    background-color: $glass_button_hover;
    color: $text;
}
QToolButton[variant="palette"]:checked {
    background-color: $accent_soft;
    border: 1px solid $accent;
    color: $accent_text_on_soft;
}

QLineEdit, QPlainTextEdit, QTextEdit {
    background-color: $input_bg;
    border: 1px solid $input_border;
    border-radius: 10px;
    padding: 8px 11px;
    color: $text;
    font-size: 13px;
    selection-background-color: $accent;
    selection-color: $accent_fg;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1px solid $accent;
    background-color: $input_bg_focus;
}
QLineEdit:disabled, QPlainTextEdit:disabled {
    color: $muted;
}
QLineEdit[role="mono"], QPlainTextEdit[role="mono"] {
    font-family: "$mono_font";
    font-size: 12px;
}
QLineEdit[role="path"] {
    font-family: "$mono_font";
    font-size: 11px;
    color: $text_secondary;
}

QComboBox {
    background-color: $input_bg;
    border: 1px solid $input_border;
    border-radius: 10px;
    padding: 8px 34px 8px 11px;
    color: $text;
    min-height: 20px;
}
QComboBox:hover {
    border-color: $glass_button_border;
    background-color: $input_bg_focus;
}
QComboBox:focus, QComboBox:on {
    border-color: $accent;
}
QComboBox::drop-down {
    border: none;
    width: 30px;
}
QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}
QComboBox QAbstractItemView {
    background-color: $popup_bg;
    border: 1px solid $card_border;
    border-radius: 10px;
    padding: 5px;
    color: $text;
    outline: none;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding: 4px 8px;
    border-radius: 7px;
}

QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QAbstractScrollArea::corner {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 1px;
}
QScrollBar::handle:vertical {
    background: $scrollbar;
    border-radius: 4px;
    min-height: 32px;
    margin: 0px 2px;
}
QScrollBar::handle:vertical:hover {
    background: $scrollbar_hover;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: transparent;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
}
QScrollBar::handle:horizontal {
    background: $scrollbar;
    border-radius: 4px;
    min-width: 32px;
    margin: 2px 0px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}

QToolTip {
    background-color: $tooltip_bg;
    color: $text;
    border: 1px solid $card_border;
    padding: 6px 9px;
    border-radius: 8px;
    font-size: 12px;
}

QCheckBox {
    spacing: 8px;
    color: $text;
    font-size: 13px;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 6px;
    border: 1px solid $input_border;
    background-color: $input_bg;
}
QCheckBox::indicator:checked {
    background-color: $accent;
    border-color: $accent;
    image: url($check_url);
}

QMenu {
    background-color: $popup_bg;
    border: 1px solid $card_border;
    border-radius: 12px;
    padding: 6px;
    color: $text;
}
QMenu::item {
    padding: 7px 22px 7px 12px;
    border-radius: 7px;
}
QMenu::item:selected {
    background-color: $accent_soft;
}
QMenu::separator {
    height: 1px;
    background: $divider;
    margin: 5px 8px;
}

QProgressBar {
    background-color: $inset_bg;
    border: 1px solid $inset_border;
    border-radius: 6px;
    height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background-color: $accent;
    border-radius: 5px;
}

QFrame[role="divider"] {
    background-color: $divider;
    max-height: 1px;
    min-height: 1px;
    border: none;
}
QFrame[role="inset"] {
    background-color: $inset_bg;
    border: 1px solid $inset_border;
    border-radius: 14px;
}
QFrame[role="inset"][selected="true"] {
    background-color: $accent_soft;
    border: 1px solid $accent_soft_border;
}
QFrame[role="banner-warning"] {
    background-color: $warning_soft;
    border: 1px solid $warning_border;
    border-radius: 12px;
}
QFrame[role="banner-danger"] {
    background-color: $danger_soft;
    border: 1px solid $danger_soft_border;
    border-radius: 12px;
}
QFrame[role="banner-info"] {
    background-color: $accent_soft;
    border: 1px solid $accent_soft_border;
    border-radius: 12px;
}
QFrame[role="overlayBar"] {
    background-color: $popup_bg;
    border: 1px solid $card_border;
    border-radius: 18px;
}
"""
    )
    values = {k: v for k, v in p.__dict__.items() if isinstance(v, str)}
    values.update(
        body_font=t.body_font,
        display_font=t.display_font,
        mono_font=t.mono_font,
        accent=t.accent,
        accent_hover=t.accent_hover,
        accent_soft=t.accent_soft,
        accent_fg=t.accent_fg,
        accent_highlight=t.palette.card_highlight,
        accent_soft_border=t.accent,
        accent_soft_hover=t.accent_soft,
        accent_text_on_soft=t.accent if not t.is_dark else "#FFFFFF" if t.accent_name in ("blue", "violet") else t.accent,
        input_bg_focus=t.palette.input_bg,
        danger_soft_border="rgba(255, 90, 82, 110)" if t.is_dark else "rgba(240, 69, 59, 80)",
        warning_border="rgba(255, 193, 77, 95)" if t.is_dark else "rgba(199, 122, 10, 70)",
        disabled_fill=t.palette.inset_bg,
        check_url=check_url,
    )
    # Theme-aware accent text on soft accent surfaces.
    if t.is_dark:
        values["accent_text_on_soft"] = "#FFFFFF" if t.accent_name in ("blue", "violet") else t.accent
    else:
        values["accent_text_on_soft"] = t.accent if t.accent_name != "amber" else "#8A5600"
    values["input_bg_focus"] = t.palette.input_bg
    return tpl.substitute(values)


def apply_theme(theme_name: str, accent_name: str) -> ThemeTokens:
    t = theme_manager.apply(theme_name, accent_name)
    app = QGuiApplication.instance()
    if app is not None:
        app.setStyleSheet(build_stylesheet(t))
    return t


def qcolor(value: str, alpha: int | None = None) -> QColor:
    c = QColor(value)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


_transparent_counter = itertools.count(1)


def make_transparent(widget):
    """Make only the widget itself see-through.

    A bare ``setStyleSheet("background: transparent;")`` on a container is
    inherited by every descendant and overrides the application stylesheet
    (buttons would lose their variant colours). Scoping the rule to an
    object-name selector avoids that.
    """
    name = widget.objectName() or f"_tr_{next(_transparent_counter)}"
    if not widget.objectName():
        widget.setObjectName(name)
    widget.setStyleSheet(f"QWidget#{name} {{ background: transparent; }}")
    return widget


def qc(value: str | QColor, alpha: int | None = None) -> QColor:
    """Parse '#rrggbb' or 'rgba(r, g, b, a)' into a QColor."""
    if isinstance(value, QColor):
        c = QColor(value)
    else:
        text = str(value).strip()
        if text.startswith("rgba(") and text.endswith(")"):
            parts = [p.strip() for p in text[5:-1].split(",")]
            if len(parts) == 4:
                try:
                    c = QColor(int(float(parts[0])), int(float(parts[1])), int(float(parts[2])), int(float(parts[3])))
                except ValueError:
                    c = QColor(text)
            else:
                c = QColor(text)
        else:
            c = QColor(text)
    if alpha is not None:
        c.setAlpha(alpha)
    return c
