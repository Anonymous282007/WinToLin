#!/usr/bin/env python3
"""
WinToLin Desktop GUI

Modern, soft, minimal interface for migrating from Windows to Arch Linux.
Supports both Light and Dark themes with live switching and OS auto-detection.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, scrolledtext, ttk
from typing import Any, Callable

if os.name == "nt":
    import winreg

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import wintolin_core as core  # noqa: E402


CHECK_ON = "●"
CHECK_OFF = "○"

STRATEGY_LABELS = {
    "convert_and_install": "Ready for Linux",
    "replace_with_linux": "Linux Alternative",
    "wine_or_proton": "Runs via Steam",
    "incompatible_drop": "Windows Only",
    "unclassified_review": "Check Manually",
}

FILTER_TO_STRATEGY = {
    "All": "All",
    "Ready": "convert_and_install",
    "Alternatives": "replace_with_linux",
    "Games": "wine_or_proton",
    "Windows Only": "incompatible_drop",
    "Check": "unclassified_review",
}

CONFLICT_LABELS = {
    "Backup old files": "backup",
    "Skip existing": "skip",
    "Replace": "overwrite",
}


LIGHT_PALETTE = {
    "BG": "#F2F5F9",
    "SHELL": "#F8FAFC",
    "CARD": "#FFFFFF",
    "SUBTLE": "#EEF2F7",
    "TRACK": "#E5EBF3",
    "BORDER": "#DCE3EE",
    "BORDER_FOCUS": "#4B7BEC",
    "TEXT": "#1E293B",
    "MUTED": "#64748B",
    "PRIMARY": "#4B7BEC",
    "PRIMARY_HOVER": "#3B69D6",
    "PRIMARY_ACTIVE": "#2F58BA",
    "PRIMARY_TEXT": "#FFFFFF",
    "SECONDARY": "#EEF2F7",
    "SECONDARY_HOVER": "#E2E8F0",
    "SECONDARY_ACTIVE": "#D3DCE8",
    "TOGGLE_OFF": "#CBD5E1",
    "GOOD_BG": "#E8F7EE",
    "GOOD_FG": "#15803D",
    "WARN_BG": "#FEF5E7",
    "WARN_FG": "#B45309",
    "BAD_BG": "#FDECEC",
    "BAD_FG": "#B91C1C",
}

DARK_PALETTE = {
    "BG": "#0F141D",
    "SHELL": "#151B26",
    "CARD": "#1C2433",
    "SUBTLE": "#252F42",
    "TRACK": "#222B3C",
    "BORDER": "#2B364B",
    "BORDER_FOCUS": "#608FF5",
    "TEXT": "#E8EEF7",
    "MUTED": "#94A3B8",
    "PRIMARY": "#5B8DEF",
    "PRIMARY_HOVER": "#4A7CE0",
    "PRIMARY_ACTIVE": "#3B6AD0",
    "PRIMARY_TEXT": "#FFFFFF",
    "SECONDARY": "#252F42",
    "SECONDARY_HOVER": "#2F3B52",
    "SECONDARY_ACTIVE": "#3A4863",
    "TOGGLE_OFF": "#3B4861",
    "GOOD_BG": "#133124",
    "GOOD_FG": "#4ADE80",
    "WARN_BG": "#332512",
    "WARN_FG": "#FBBF24",
    "BAD_BG": "#36171C",
    "BAD_FG": "#F87171",
}


class Theme:
    mode: str = "light"
    BG = LIGHT_PALETTE["BG"]
    SHELL = LIGHT_PALETTE["SHELL"]
    CARD = LIGHT_PALETTE["CARD"]
    SUBTLE = LIGHT_PALETTE["SUBTLE"]
    TRACK = LIGHT_PALETTE["TRACK"]
    BORDER = LIGHT_PALETTE["BORDER"]
    BORDER_FOCUS = LIGHT_PALETTE["BORDER_FOCUS"]
    TEXT = LIGHT_PALETTE["TEXT"]
    MUTED = LIGHT_PALETTE["MUTED"]
    PRIMARY = LIGHT_PALETTE["PRIMARY"]
    PRIMARY_HOVER = LIGHT_PALETTE["PRIMARY_HOVER"]
    PRIMARY_ACTIVE = LIGHT_PALETTE["PRIMARY_ACTIVE"]
    PRIMARY_TEXT = LIGHT_PALETTE["PRIMARY_TEXT"]
    SECONDARY = LIGHT_PALETTE["SECONDARY"]
    SECONDARY_HOVER = LIGHT_PALETTE["SECONDARY_HOVER"]
    SECONDARY_ACTIVE = LIGHT_PALETTE["SECONDARY_ACTIVE"]
    TOGGLE_OFF = LIGHT_PALETTE["TOGGLE_OFF"]
    GOOD_BG = LIGHT_PALETTE["GOOD_BG"]
    GOOD_FG = LIGHT_PALETTE["GOOD_FG"]
    WARN_BG = LIGHT_PALETTE["WARN_BG"]
    WARN_FG = LIGHT_PALETTE["WARN_FG"]
    BAD_BG = LIGHT_PALETTE["BAD_BG"]
    BAD_FG = LIGHT_PALETTE["BAD_FG"]

    FONT_FAMILY = "Segoe UI" if os.name == "nt" else "Sans"
    MONO_FAMILY = "Consolas" if os.name == "nt" else "Monospace"

    FONT_TITLE = (FONT_FAMILY, 16, "bold")
    FONT_SUBTITLE = (FONT_FAMILY, 10)
    FONT_HEADING = (FONT_FAMILY, 11, "bold")
    FONT_BODY = (FONT_FAMILY, 10)
    FONT_BODY_BOLD = (FONT_FAMILY, 10, "bold")
    FONT_SMALL = (FONT_FAMILY, 9)
    FONT_MONO = (MONO_FAMILY, 10)

    @classmethod
    def set_mode(cls, mode: str) -> None:
        normalized = "dark" if str(mode).lower() == "dark" else "light"
        cls.mode = normalized
        palette = DARK_PALETTE if normalized == "dark" else LIGHT_PALETTE
        for key, value in palette.items():
            setattr(cls, key, value)

    @classmethod
    def color(cls, role: str | None) -> str | None:
        if role is None:
            return None
        return getattr(cls, role, role)


def detect_system_theme() -> str:
    """Detect OS light/dark preference on Windows or Linux, defaulting to 'light'."""
    if os.name == "nt":
        try:
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except OSError:
            return "light"

    gtk_theme = os.environ.get("GTK_THEME", "").lower()
    if "dark" in gtk_theme:
        return "dark"
    kdeglobals = Path.home() / ".config" / "kdeglobals"
    if kdeglobals.is_file():
        try:
            if "dark" in kdeglobals.read_text(encoding="utf-8", errors="replace").lower():
                return "dark"
        except OSError:
            pass
    if shutil.which("gsettings"):
        try:
            proc = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True,
                text=True,
                timeout=1,
                check=False,
            )
            if "dark" in proc.stdout.lower():
                return "dark"
        except (OSError, subprocess.SubprocessError):
            pass
    return "light"


def _set_windows_titlebar_dark(window: tk.Misc, dark: bool) -> None:
    """Apply dark or light window titlebar on Windows 10/11 when supported."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        val = ctypes.c_int(1 if dark else 0)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (19 on older Win10 builds)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
            )
    except Exception:
        pass


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _lerp_hex(c1: str, c2: str, t: float) -> str:
    r1, g1, b1 = _hex_to_rgb(c1)
    r2, g2, b2 = _hex_to_rgb(c2)
    r = int(r1 + (r2 - r1) * t)
    g = int(g1 + (g2 - g1) * t)
    b = int(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def draw_rounded_shape(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    fill: str,
    tag: str = "bg",
) -> None:
    """Draw a smooth solid rounded rectangle using corner ovals and rectangles."""
    w = max(2.0, x2 - x1)
    h = max(2.0, y2 - y1)
    r = max(1.0, min(radius, w / 2.0, h / 2.0))
    d = r * 2.0

    canvas.create_oval(x1, y1, x1 + d, y1 + d, fill=fill, outline="", tags=tag)
    canvas.create_oval(x2 - d, y1, x2, y1 + d, fill=fill, outline="", tags=tag)
    canvas.create_oval(x1, y2 - d, x1 + d, y2, fill=fill, outline="", tags=tag)
    canvas.create_oval(x2 - d, y2 - d, x2, y2, fill=fill, outline="", tags=tag)
    canvas.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline="", tags=tag)
    canvas.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline="", tags=tag)


def draw_bordered_rounded_rect(
    canvas: tk.Canvas,
    width: int,
    height: int,
    radius: int,
    fill: str,
    border: str | None = None,
    border_width: int = 1,
    tag: str = "shape",
) -> None:
    """Render a seamless rounded rectangle with an optional crisp outer border."""
    canvas.delete(tag)
    if width < 4 or height < 4:
        return
    if border and border_width > 0:
        draw_rounded_shape(canvas, 0, 0, width, height, radius, border, tag=tag)
        inset = border_width
        inner_r = max(1, radius - inset)
        draw_rounded_shape(
            canvas,
            inset,
            inset,
            width - inset,
            height - inset,
            inner_r,
            fill,
            tag=tag,
        )
    else:
        draw_rounded_shape(canvas, 0, 0, width, height, radius, fill, tag=tag)


def make_frame(parent: tk.Widget, bg_role: str = "CARD", **kwargs: Any) -> tk.Frame:
    """Create a tk.Frame tagged with its semantic background role for live theming."""
    frame = tk.Frame(parent, bg=Theme.color(bg_role), **kwargs)
    frame._bg_role = bg_role  # type: ignore[attr-defined]
    return frame


def make_label(
    parent: tk.Widget,
    bg_role: str = "CARD",
    fg_role: str = "TEXT",
    **kwargs: Any,
) -> tk.Label:
    """Create a tk.Label tagged with semantic roles for live theming."""
    label = tk.Label(parent, bg=Theme.color(bg_role), fg=Theme.color(fg_role), **kwargs)
    label._bg_role = bg_role  # type: ignore[attr-defined]
    label._fg_role = fg_role  # type: ignore[attr-defined]
    return label


class RoundedCard(tk.Canvas):
    """Soft rounded container hosting a padded inner Frame."""

    def __init__(
        self,
        parent: tk.Widget,
        bg_outer_role: str = "SHELL",
        fill_role: str = "CARD",
        border_role: str | None = "BORDER",
        radius: int = 16,
        padding: int = 14,
        expanding: bool = False,
        **kwargs: Any,
    ) -> None:
        self._bg_outer_role = bg_outer_role
        self._fill_role = fill_role
        self._border_role = border_role
        self.radius = radius
        self.padding = padding
        self.expanding = expanding

        super().__init__(parent, bg=Theme.color(bg_outer_role), highlightthickness=0, bd=0, **kwargs)
        self.body = make_frame(self, bg_role=fill_role, bd=0, highlightthickness=0)
        self._win_id = self.create_window(padding, padding, window=self.body, anchor="nw")

        self.bind("<Configure>", self._on_canvas_configure)
        if not expanding:
            self.body.bind("<Configure>", self._on_body_configure)

    def apply_theme(self) -> None:
        self.configure(bg=Theme.color(self._bg_outer_role))
        self.body.configure(bg=Theme.color(self._fill_role))
        self._redraw()

    def _on_body_configure(self, _event: tk.Event) -> None:
        req_h = self.body.winfo_reqheight() + (self.padding * 2)
        if int(self.cget("height") or 0) != req_h:
            self.configure(height=req_h)
        self._redraw()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        w = max(20, event.width - (self.padding * 2))
        if self.expanding:
            h = max(20, event.height - (self.padding * 2))
            self.itemconfigure(self._win_id, width=w, height=h)
        else:
            self.itemconfigure(self._win_id, width=w)
        self._redraw(event.width, event.height)

    def _redraw(self, w: int | None = None, h: int | None = None) -> None:
        cw = w or self.winfo_width()
        ch = h or self.winfo_height()
        if cw > 4 and ch > 4:
            draw_bordered_rounded_rect(
                self,
                cw,
                ch,
                self.radius,
                Theme.color(self._fill_role) or Theme.CARD,
                Theme.color(self._border_role),
                border_width=1,
                tag="card_bg",
            )
            self.tag_lower("card_bg")


class PillButton(tk.Canvas):
    """Fully rounded pill button with smooth hover and press transitions."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None] | None = None,
        variant: str = "secondary",
        parent_bg_role: str = "CARD",
        width: int | None = None,
        height: int = 36,
        radius: int | None = None,
    ) -> None:
        self._text = text
        self._command = command
        self._variant = variant
        self._parent_bg_role = parent_bg_role
        self._height = height
        self._radius = radius if radius is not None else height // 2
        self._enabled = True
        self._anim_job: str | None = None

        if width is None:
            width = max(92, len(text) * 8 + 34)
        self._width = width

        super().__init__(
            parent,
            width=width,
            height=height,
            bg=Theme.color(parent_bg_role),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )

        self._sync_palette()
        self._current_bg = self._base_bg
        self._render()

        self.bind("<Enter>", lambda _e: self._on_hover(True))
        self.bind("<Leave>", lambda _e: self._on_hover(False))
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _sync_palette(self) -> None:
        if self._variant == "primary":
            self._base_bg = Theme.PRIMARY
            self._hover_bg = Theme.PRIMARY_HOVER
            self._active_bg = Theme.PRIMARY_ACTIVE
            self._fg = Theme.PRIMARY_TEXT
            self._border = None
        else:
            self._base_bg = Theme.SECONDARY
            self._hover_bg = Theme.SECONDARY_HOVER
            self._active_bg = Theme.SECONDARY_ACTIVE
            self._fg = Theme.TEXT
            self._border = Theme.BORDER

    def apply_theme(self) -> None:
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None
        self.configure(bg=Theme.color(self._parent_bg_role))
        self._sync_palette()
        self._current_bg = self._base_bg
        self._render()

    def _render(self) -> None:
        draw_bordered_rounded_rect(
            self,
            self._width,
            self._height,
            self._radius,
            self._current_bg,
            border=self._border,
            border_width=1,
            tag="btn_bg",
        )
        self.delete("btn_txt")
        fg = self._fg if self._enabled else Theme.MUTED
        self.create_text(
            self._width / 2,
            self._height / 2,
            text=self._text,
            fill=fg,
            font=Theme.FONT_BODY_BOLD if self._variant == "primary" else Theme.FONT_BODY,
            tags="btn_txt",
        )

    def _animate_to(self, target_hex: str, steps: int = 5) -> None:
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

        start_hex = self._current_bg

        def step(i: int) -> None:
            t = i / steps
            self._current_bg = _lerp_hex(start_hex, target_hex, t)
            self._render()
            if i < steps:
                self._anim_job = self.after(16, lambda: step(i + 1))

        step(1)

    def _on_hover(self, entering: bool) -> None:
        if not self._enabled:
            return
        self._animate_to(self._hover_bg if entering else self._base_bg)

    def _on_press(self, _event: tk.Event) -> None:
        if not self._enabled:
            return
        self._current_bg = self._active_bg
        self._render()

    def _on_release(self, event: tk.Event) -> None:
        if not self._enabled:
            return
        inside = 0 <= event.x <= self._width and 0 <= event.y <= self._height
        self._animate_to(self._hover_bg if inside else self._base_bg)
        if inside and self._command:
            self._command()

    def set_text(self, text: str) -> None:
        self._text = text
        self._render()


class PillTabs(tk.Canvas):
    """Segmented pill tab switcher with zero sharp edges."""

    def __init__(
        self,
        parent: tk.Widget,
        tabs: list[tuple[str, str]],
        on_select: Callable[[str], None],
        bg_outer_role: str = "SHELL",
        min_tab_width: int = 122,
        height: int = 42,
    ) -> None:
        self._tabs = tabs
        self._on_select = on_select
        self._bg_outer_role = bg_outer_role
        self._min_tab_width = min_tab_width
        self._active_key = tabs[0][0]
        self._height = height
        self._tab_boxes: list[tuple[str, str, float, float]] = []

        total_w = sum(max(min_tab_width, len(lbl) * 9 + 30) for _, lbl in tabs) + 10
        super().__init__(
            parent,
            width=total_w,
            height=self._height,
            bg=Theme.color(bg_outer_role),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._width = total_w
        self.bind("<Button-1>", self._on_click)
        self._render()

    def apply_theme(self) -> None:
        self.configure(bg=Theme.color(self._bg_outer_role))
        self._render()

    def set_active(self, key: str) -> None:
        if self._active_key != key:
            self._active_key = key
            self._render()

    def _render(self) -> None:
        self.delete("all")
        draw_bordered_rounded_rect(
            self, self._width, self._height, self._height // 2, Theme.TRACK, border=Theme.BORDER, tag="track"
        )
        self._tab_boxes.clear()
        x = 5.0
        for key, label in self._tabs:
            tab_w = float(max(self._min_tab_width, len(label) * 9 + 30))
            is_active = key == self._active_key
            if is_active:
                draw_rounded_shape(
                    self, x, 5, x + tab_w, self._height - 5, (self._height - 10) / 2.0, Theme.CARD, tag="active_pill"
                )
            self.create_text(
                x + tab_w / 2.0,
                self._height / 2.0,
                text=label,
                fill=Theme.TEXT if is_active else Theme.MUTED,
                font=Theme.FONT_BODY_BOLD if is_active else Theme.FONT_BODY,
                tags="tab_text",
            )
            self._tab_boxes.append((key, label, x, x + tab_w))
            x += tab_w

    def _on_click(self, event: tk.Event) -> None:
        for key, _lbl, x1, x2 in self._tab_boxes:
            if x1 <= event.x <= x2:
                self._active_key = key
                self._render()
                self._on_select(key)
                break


class RoundedEntry(tk.Canvas):
    """Soft 12px-rounded search or path input field with focus highlight."""

    def __init__(
        self,
        parent: tk.Widget,
        textvariable: tk.StringVar,
        placeholder: str = "",
        parent_bg_role: str = "CARD",
        width: int = 240,
        height: int = 36,
        radius: int = 12,
    ) -> None:
        self._parent_bg_role = parent_bg_role
        super().__init__(
            parent, width=width, height=height, bg=Theme.color(parent_bg_role), highlightthickness=0, bd=0
        )
        self._width = width
        self._height = height
        self._radius = radius
        self._focused = False

        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            bg=Theme.CARD,
            fg=Theme.TEXT,
            insertbackground=Theme.TEXT,
            font=Theme.FONT_BODY,
            bd=0,
            highlightthickness=0,
        )
        self._win_id = self.create_window(12, height // 2, window=self.entry, anchor="w", width=width - 24)
        self._placeholder = placeholder
        self._showing_placeholder = False

        if placeholder and not textvariable.get():
            self._show_placeholder()

        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Configure>", self._on_configure)
        self._draw()

    def apply_theme(self) -> None:
        self.configure(bg=Theme.color(self._parent_bg_role))
        self.entry.configure(
            bg=Theme.CARD,
            fg=Theme.MUTED if self._showing_placeholder else Theme.TEXT,
            insertbackground=Theme.TEXT,
        )
        self._draw()

    def _show_placeholder(self) -> None:
        if self._placeholder and not self.entry.get():
            self._showing_placeholder = True
            self.entry.configure(fg=Theme.MUTED)
            self.entry.insert(0, self._placeholder)

    def _on_focus_in(self, _e: tk.Event) -> None:
        self._focused = True
        if self._showing_placeholder:
            self.entry.delete(0, "end")
            self.entry.configure(fg=Theme.TEXT)
            self._showing_placeholder = False
        self._draw()

    def _on_focus_out(self, _e: tk.Event) -> None:
        self._focused = False
        if not self.entry.get():
            self._show_placeholder()
        self._draw()

    def _on_configure(self, event: tk.Event) -> None:
        self._width = event.width
        self._height = event.height
        self.itemconfigure(self._win_id, width=max(20, event.width - 24))
        self._draw()

    def _draw(self) -> None:
        border = Theme.BORDER_FOCUS if self._focused else Theme.BORDER
        draw_bordered_rounded_rect(
            self, self._width, self._height, self._radius, Theme.CARD, border=border, border_width=1, tag="entry_bg"
        )
        self.tag_lower("entry_bg")


class RoundedDropdown(tk.Canvas):
    """Pill-rounded selector button opening a clean dropdown menu."""

    def __init__(
        self,
        parent: tk.Widget,
        variable: tk.StringVar,
        options: list[str],
        parent_bg_role: str = "CARD",
        width: int = 165,
        height: int = 36,
        radius: int = 12,
    ) -> None:
        self._parent_bg_role = parent_bg_role
        super().__init__(
            parent, width=width, height=height, bg=Theme.color(parent_bg_role), highlightthickness=0, bd=0, cursor="hand2"
        )
        self._var = variable
        self._choices = options
        self._width = width
        self._height = height
        self._radius = radius
        self._hovered = False

        self._menu = tk.Menu(
            self,
            tearoff=0,
            bg=Theme.CARD,
            fg=Theme.TEXT,
            activebackground=Theme.SUBTLE,
            activeforeground=Theme.TEXT,
            bd=1,
            font=Theme.FONT_BODY,
        )
        self.set_options(options)
        self._var.trace_add("write", lambda *_: self._render())

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._open_menu)
        self._render()

    def apply_theme(self) -> None:
        self.configure(bg=Theme.color(self._parent_bg_role))
        self._menu.configure(
            bg=Theme.CARD,
            fg=Theme.TEXT,
            activebackground=Theme.SUBTLE,
            activeforeground=Theme.TEXT,
        )
        self._render()

    def set_options(self, options: list[str]) -> None:
        self._choices = options
        self._menu.delete(0, "end")
        for opt in options:
            self._menu.add_command(label=opt, command=lambda v=opt: self._var.set(v))

    def _set_hover(self, state: bool) -> None:
        self._hovered = state
        self._render()

    def _open_menu(self, _event: tk.Event) -> None:
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self._height + 4
        try:
            self._menu.tk_popup(x, y)
        finally:
            self._menu.grab_release()

    def _render(self) -> None:
        fill = Theme.SUBTLE if self._hovered else Theme.CARD
        draw_bordered_rounded_rect(
            self, self._width, self._height, self._radius, fill, border=Theme.BORDER, border_width=1, tag="dd_bg"
        )
        self.delete("dd_txt")
        val = self._var.get()
        max_chars = max(8, (self._width - 34) // 7)
        if len(val) > max_chars:
            val = val[: max_chars - 1] + "…"
        self.create_text(14, self._height / 2, text=val, anchor="w", fill=Theme.TEXT, font=Theme.FONT_BODY, tags="dd_txt")
        self.create_text(
            self._width - 14, self._height / 2, text="▾", anchor="e", fill=Theme.MUTED, font=Theme.FONT_BODY, tags="dd_txt"
        )


class SoftToggle(tk.Frame):
    """Rounded pill toggle switch paired with a concise label."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        command: Callable[[], None] | None = None,
        bg_role: str = "CARD",
    ) -> None:
        self._bg_role = bg_role
        super().__init__(parent, bg=Theme.color(bg_role))
        self._var = variable
        self._command = command
        self._switch_w = 38
        self._switch_h = 22

        self.switch = tk.Canvas(
            self,
            width=self._switch_w,
            height=self._switch_h,
            bg=Theme.color(bg_role),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.switch.pack(side="left", padx=(0, 8))

        self.label = tk.Label(
            self, text=text, bg=Theme.color(bg_role), fg=Theme.TEXT, font=Theme.FONT_BODY, cursor="hand2"
        )
        self.label.pack(side="left")

        self.switch.bind("<Button-1>", self._toggle)
        self.label.bind("<Button-1>", self._toggle)
        self._var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def apply_theme(self) -> None:
        bg = Theme.color(self._bg_role)
        self.configure(bg=bg)
        self.switch.configure(bg=bg)
        self.label.configure(bg=bg, fg=Theme.TEXT)
        self._draw()

    def _toggle(self, _event: tk.Event) -> None:
        self._var.set(not self._var.get())
        if self._command:
            self._command()

    def _draw(self) -> None:
        self.switch.delete("all")
        on = self._var.get()
        track_color = Theme.PRIMARY if on else Theme.TOGGLE_OFF
        draw_rounded_shape(
            self.switch, 0, 0, self._switch_w, self._switch_h, self._switch_h / 2.0, track_color, tag="t"
        )
        pad = 3
        knob_d = self._switch_h - (pad * 2)
        kx = self._switch_w - pad - knob_d if on else pad
        self.switch.create_oval(kx, pad, kx + knob_d, pad + knob_d, fill="#FFFFFF", outline="")


class RoundedProgressBar(tk.Canvas):
    """Capsule-shaped progress indicator supporting determinate and indeterminate modes."""

    def __init__(self, parent: tk.Widget, parent_bg_role: str = "SHELL", width: int = 210, height: int = 10) -> None:
        self._parent_bg_role = parent_bg_role
        super().__init__(
            parent, width=width, height=height, bg=Theme.color(parent_bg_role), highlightthickness=0, bd=0
        )
        self._width = width
        self._height = height
        self._value = 0.0
        self._max = 100.0
        self._indeterminate = False
        self._anim_pos = 0.0
        self._anim_job: str | None = None
        self._draw()

    def apply_theme(self) -> None:
        self.configure(bg=Theme.color(self._parent_bg_role))
        self._draw()

    def set_progress(self, value: float, maximum: float = 100.0) -> None:
        self._indeterminate = False
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None
        self._max = max(1.0, maximum)
        self._value = max(0.0, min(self._max, value))
        self._draw()

    def start_indeterminate(self) -> None:
        self._indeterminate = True
        self._anim_pos = 0.0
        self._tick()

    def stop(self) -> None:
        self._indeterminate = False
        if self._anim_job:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None
        self._value = 0.0
        self._draw()

    def _tick(self) -> None:
        if not self._indeterminate:
            return
        self._anim_pos = (self._anim_pos + 0.04) % 1.0
        self._draw()
        self._anim_job = self.after(30, self._tick)

    def _draw(self) -> None:
        self.delete("all")
        r = self._height / 2.0
        draw_rounded_shape(self, 0, 0, self._width, self._height, r, Theme.TRACK, tag="bg")
        if self._indeterminate:
            seg_w = self._width * 0.32
            x1 = (self._width - seg_w) * abs(2.0 * self._anim_pos - 1.0)
            draw_rounded_shape(self, x1, 0, x1 + seg_w, self._height, r, Theme.PRIMARY, tag="bar")
        elif self._value > 0:
            fill_w = max(self._height, self._width * (self._value / self._max))
            draw_rounded_shape(self, 0, 0, fill_w, self._height, r, Theme.PRIMARY, tag="bar")


class SoftModal(tk.Toplevel):
    """Minimal rounded modal dialog replacing sharp OS alert boxes."""

    def __init__(
        self,
        parent: tk.Tk,
        title: str,
        message: str,
        confirm_mode: bool = False,
        confirm_text: str = "Continue",
    ) -> None:
        super().__init__(parent)
        self.result = False
        self.title(title)
        self.configure(bg=Theme.BG)
        self.resizable(False, False)
        self.transient(parent)
        _set_windows_titlebar_dark(self, Theme.mode == "dark")

        outer = make_frame(self, bg_role="BG", padx=16, pady=16)
        outer.pack(fill="both", expand=True)

        card = RoundedCard(
            outer, bg_outer_role="BG", fill_role="CARD", border_role="BORDER", radius=18, padding=18
        )
        card.pack(fill="both", expand=True)

        make_label(
            card.body, bg_role="CARD", fg_role="TEXT", text=title, font=Theme.FONT_HEADING, anchor="w"
        ).pack(fill="x", pady=(0, 8))
        make_label(
            card.body,
            bg_role="CARD",
            fg_role="MUTED",
            text=message,
            font=Theme.FONT_BODY,
            justify="left",
            wraplength=380,
            anchor="w",
        ).pack(fill="x", pady=(0, 16))

        btn_row = make_frame(card.body, bg_role="CARD")
        btn_row.pack(fill="x")

        if confirm_mode:
            PillButton(btn_row, confirm_text, command=self._accept, variant="primary", width=116).pack(
                side="right", padx=(8, 0)
            )
            PillButton(btn_row, "Cancel", command=self._cancel, variant="secondary", width=96).pack(side="right")
        else:
            PillButton(btn_row, "OK", command=self._accept, variant="primary", width=96).pack(side="right")

        self.update_idletasks()
        px = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(40, px)}+{max(40, py)}")
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.grab_set()
        self.wait_window(self)

    def _accept(self) -> None:
        self.result = True
        self.destroy()

    def _cancel(self) -> None:
        self.result = False
        self.destroy()


class WinToLinApp:
    """Main desktop application controller."""

    def __init__(self, root: tk.Tk, theme_mode: str | None = None) -> None:
        self.root = root
        initial_mode = theme_mode if theme_mode in {"light", "dark"} else detect_system_theme()
        Theme.set_mode(initial_mode)

        self.root.title("WinToLin")
        self.root.geometry("1140x750")
        self.root.minsize(940, 620)
        self.root.configure(bg=Theme.BG)
        _set_windows_titlebar_dark(self.root, Theme.mode == "dark")

        self.is_windows = os.name == "nt"
        self.backup_items: list[core.BackupItem] = []
        self.drive_meta: dict[str, Any] = {"drive_items": [], "discovered_steam_games": []}
        self.apps_manifest: dict[str, Any] | None = None
        self.custom_paths: list[Path] = []

        self.keep_other_drives_var = tk.BooleanVar(value=True)
        self.dest_var = tk.StringVar(value=self._default_destination())
        self.search_backup_var = tk.StringVar()
        self.search_apps_var = tk.StringVar()
        self.strategy_filter_var = tk.StringVar(value="All")

        self.drv_enable_var = tk.BooleanVar(value=True)
        self.drv_gaming_stack_var = tk.BooleanVar(value=True)
        self.drv_aur_var = tk.BooleanVar(value=True)

        self.bundle_dir_var = tk.StringVar(value=self._default_bundle_dir())
        self.conflict_label_var = tk.StringVar(value="Backup old files")
        self.restore_personal_var = tk.BooleanVar(value=True)
        self.restore_dotfiles_var = tk.BooleanVar(value=True)
        self.restore_games_var = tk.BooleanVar(value=True)
        self.restore_steam_var = tk.BooleanVar(value=True)
        self.restore_drives_var = tk.BooleanVar(value=True)

        self._tree_item_to_backup_idx: dict[str, int] = {}
        self._tree_cat_to_indices: dict[str, list[int]] = {}
        self._app_row_to_idx: dict[str, int] = {}
        self._busy = False
        self._pages: dict[str, tk.Frame] = {}

        self._setup_treeview_style()
        self._build_ui()
        self._refresh_storage_summary()

        if (Path(self.bundle_dir_var.get()) / "manifest.json").is_file() and not self.is_windows:
            self._switch_tab("arch")
            self.pill_tabs.set_active("arch")
            self._load_apps_from_bundle()

    def set_theme_mode(self, mode: str) -> None:
        """Switch between Light and Dark themes live across the entire UI."""
        Theme.set_mode(mode)
        self.root.configure(bg=Theme.BG)
        _set_windows_titlebar_dark(self.root, Theme.mode == "dark")
        self._setup_treeview_style()
        self._retheme_tree(self.root)
        self.theme_tabs.set_active(Theme.mode)
        self._refresh_storage_summary()

    def _retheme_tree(self, widget: tk.Widget) -> None:
        for child in widget.winfo_children():
            if hasattr(child, "apply_theme"):
                child.apply_theme()  # type: ignore[attr-defined]
            elif isinstance(child, scrolledtext.ScrolledText):
                child.configure(bg=Theme.SHELL, fg=Theme.TEXT, insertbackground=Theme.TEXT)
            elif isinstance(child, tk.Label):
                child.configure(
                    bg=Theme.color(getattr(child, "_bg_role", "CARD")),
                    fg=Theme.color(getattr(child, "_fg_role", "TEXT")),
                )
            elif isinstance(child, tk.Frame):
                child.configure(bg=Theme.color(getattr(child, "_bg_role", "CARD")))
            self._retheme_tree(child)

    def _default_destination(self) -> str:
        drives = core.get_fixed_drives()
        for preferred in ("D", "E"):
            for d in drives:
                if d["letter"] == preferred:
                    return f"{preferred}:\\WinToLinBackup"
        for d in drives:
            if d["is_removable"]:
                return f"{d['letter']}:\\WinToLinBackup"
        return str(Path.home() / "WinToLinBackup")

    def _default_bundle_dir(self) -> str:
        if (core.REPO_ROOT / "manifest.json").is_file():
            return str(core.REPO_ROOT)
        if (HERE / "manifest.json").is_file():
            return str(HERE)
        return self._default_destination()

    def _setup_treeview_style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Soft.Treeview",
            background=Theme.CARD,
            fieldbackground=Theme.CARD,
            foreground=Theme.TEXT,
            rowheight=32,
            borderwidth=0,
            relief="flat",
            font=Theme.FONT_BODY,
        )
        style.map(
            "Soft.Treeview",
            background=[("selected", Theme.SUBTLE)],
            foreground=[("selected", Theme.TEXT)],
        )
        style.configure(
            "Soft.Treeview.Heading",
            background=Theme.CARD,
            foreground=Theme.MUTED,
            borderwidth=0,
            relief="flat",
            font=Theme.FONT_SMALL,
            padding=(8, 6),
        )
        style.layout("Soft.Treeview", [("Soft.Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Soft.Vertical.TScrollbar",
            background=Theme.TRACK,
            troughcolor=Theme.CARD,
            borderwidth=0,
            arrowsize=0,
            relief="flat",
            width=10,
        )

    def _build_ui(self) -> None:
        outer_pad = make_frame(self.root, bg_role="BG", padx=16, pady=14)
        outer_pad.pack(fill="both", expand=True)

        self.shell_card = RoundedCard(
            outer_pad,
            bg_outer_role="BG",
            fill_role="SHELL",
            border_role="BORDER",
            radius=22,
            padding=18,
            expanding=True,
        )
        self.shell_card.pack(fill="both", expand=True)
        shell = self.shell_card.body

        # Header + Theme Switcher + Segmented Pill Navigation
        header = make_frame(shell, bg_role="SHELL")
        header.pack(fill="x", pady=(0, 14))

        title_col = make_frame(header, bg_role="SHELL")
        title_col.pack(side="left")
        make_label(title_col, bg_role="SHELL", fg_role="TEXT", text="WinToLin", font=Theme.FONT_TITLE).pack(anchor="w")
        sub = "Move your files, game saves, and apps to Linux." if self.is_windows else "Restore files and set up Arch Linux."
        make_label(title_col, bg_role="SHELL", fg_role="MUTED", text=sub, font=Theme.FONT_SUBTITLE).pack(anchor="w")

        nav_right = make_frame(header, bg_role="SHELL")
        nav_right.pack(side="right", pady=2)

        self.theme_tabs = PillTabs(
            nav_right,
            tabs=[("light", "Light"), ("dark", "Dark")],
            on_select=self.set_theme_mode,
            bg_outer_role="SHELL",
            min_tab_width=64,
            height=42,
        )
        self.theme_tabs.set_active(Theme.mode)
        self.theme_tabs.pack(side="right", padx=(10, 0))

        self.pill_tabs = PillTabs(
            nav_right,
            tabs=[
                ("backup", "1. Backup"),
                ("apps", "2. Apps & Drivers"),
                ("arch", "3. Arch Restore"),
            ],
            on_select=self._switch_tab,
            bg_outer_role="SHELL",
        )
        self.pill_tabs.pack(side="right")

        # Page container
        self.page_host = make_frame(shell, bg_role="SHELL")
        self.page_host.pack(fill="both", expand=True)

        self._pages["backup"] = make_frame(self.page_host, bg_role="SHELL")
        self._pages["apps"] = make_frame(self.page_host, bg_role="SHELL")
        self._pages["arch"] = make_frame(self.page_host, bg_role="SHELL")

        self._build_backup_tab(self._pages["backup"])
        self._build_apps_tab(self._pages["apps"])
        self._build_arch_tab(self._pages["arch"])

        self._switch_tab("backup")

        # Footer status bar
        footer = make_frame(shell, bg_role="SHELL")
        footer.pack(fill="x", pady=(12, 0))
        self.status_var = tk.StringVar(value="Click Scan PC to check files and storage.")
        make_label(
            footer, bg_role="SHELL", fg_role="MUTED", textvariable=self.status_var, font=Theme.FONT_SMALL
        ).pack(side="left")
        self.progress = RoundedProgressBar(footer, parent_bg_role="SHELL", width=220, height=10)
        self.progress.pack(side="right", pady=4)

    def _switch_tab(self, key: str) -> None:
        for k, frame in self._pages.items():
            if k == key:
                frame.pack(fill="both", expand=True)
            else:
                frame.pack_forget()

    # ------------------------------------------------------------------
    # Tab 1: Backup & Storage
    # ------------------------------------------------------------------
    def _build_backup_tab(self, parent: tk.Frame) -> None:
        ctrl_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=12
        )
        ctrl_card.pack(fill="x", pady=(0, 12))
        ctrl = ctrl_card.body

        row_top = make_frame(ctrl, bg_role="CARD")
        row_top.pack(fill="x")

        PillButton(row_top, "Scan PC", command=self._on_scan_pc, variant="primary", width=116).pack(
            side="left", padx=(0, 14)
        )
        SoftToggle(
            row_top,
            text="Keep D: & E: untouched",
            variable=self.keep_other_drives_var,
            command=self._on_toggle_keep_drives,
        ).pack(side="left", padx=(0, 12))

        PillButton(row_top, "Add Folder", command=self._on_add_custom_folder, width=116).pack(side="right", padx=(8, 0))
        PillButton(row_top, "Clear All", command=lambda: self._set_all_backup(False), width=98).pack(
            side="right", padx=(6, 0)
        )
        PillButton(row_top, "Select All", command=lambda: self._set_all_backup(True), width=98).pack(side="right")

        row_filter = make_frame(ctrl, bg_role="CARD")
        row_filter.pack(fill="x", pady=(10, 0))
        self.search_backup_var.trace_add("write", lambda *_: self._populate_backup_tree())
        RoundedEntry(row_filter, textvariable=self.search_backup_var, placeholder="Search items...", width=260).pack(
            side="left"
        )
        make_label(
            row_filter,
            bg_role="CARD",
            fg_role="MUTED",
            text="Click any row to include or skip it.",
            font=Theme.FONT_SMALL,
        ).pack(side="right")

        list_card = RoundedCard(
            parent,
            bg_outer_role="SHELL",
            fill_role="CARD",
            border_role="BORDER",
            radius=16,
            padding=12,
            expanding=True,
        )
        list_card.pack(fill="both", expand=True, pady=(0, 12))
        lf = list_card.body

        cols = ("sel", "category", "files", "size", "linux_target")
        self.backup_tree = ttk.Treeview(
            lf, columns=cols, show="tree headings", selectmode="browse", style="Soft.Treeview"
        )
        self.backup_tree.heading("#0", text="Backup Item", anchor="w")
        self.backup_tree.heading("sel", text="Pick", anchor="center")
        self.backup_tree.heading("category", text="Group", anchor="w")
        self.backup_tree.heading("files", text="Files", anchor="e")
        self.backup_tree.heading("size", text="Size", anchor="e")
        self.backup_tree.heading("linux_target", text="Linux Folder", anchor="w")

        self.backup_tree.column("#0", width=260, minwidth=180)
        self.backup_tree.column("sel", width=54, minwidth=46, anchor="center", stretch=False)
        self.backup_tree.column("category", width=130, minwidth=100)
        self.backup_tree.column("files", width=72, minwidth=55, anchor="e", stretch=False)
        self.backup_tree.column("size", width=95, minwidth=75, anchor="e", stretch=False)
        self.backup_tree.column("linux_target", width=310, minwidth=180)

        vsb = ttk.Scrollbar(lf, orient="vertical", command=self.backup_tree.yview, style="Soft.Vertical.TScrollbar")
        self.backup_tree.configure(yscrollcommand=vsb.set)
        self.backup_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y", padx=(6, 0))

        self.backup_tree.bind("<Button-1>", self._on_backup_tree_click)
        self.backup_tree.bind("<space>", self._on_backup_tree_space)

        storage_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=14
        )
        storage_card.pack(fill="x")
        st = storage_card.body

        dest_row = make_frame(st, bg_role="CARD")
        dest_row.pack(fill="x", pady=(0, 10))
        make_label(dest_row, bg_role="CARD", fg_role="TEXT", text="Save To", font=Theme.FONT_HEADING).pack(
            side="left", padx=(0, 12)
        )

        drive_choices = [f"{d['letter']}:\\WinToLinBackup" for d in core.get_fixed_drives() if d["letter"] != "/"]
        if not drive_choices:
            drive_choices = [self.dest_var.get()]
        self.dest_dropdown = RoundedDropdown(dest_row, variable=self.dest_var, options=drive_choices, width=230)
        self.dest_dropdown.pack(side="left", padx=(0, 8))
        self.dest_var.trace_add("write", lambda *_: self._refresh_storage_summary())

        PillButton(dest_row, "Browse", command=self._on_browse_dest, width=92).pack(side="left")
        PillButton(dest_row, "Start Backup", command=self._on_start_backup, variant="primary", width=134).pack(
            side="right"
        )

        info_row = make_frame(st, bg_role="CARD")
        info_row.pack(fill="x")
        self.storage_req_var = tk.StringVar(value="Need 0 B · 0 items")
        make_label(
            info_row, bg_role="CARD", fg_role="TEXT", textvariable=self.storage_req_var, font=Theme.FONT_BODY_BOLD
        ).pack(side="left")

        self.fit_badge = tk.Canvas(info_row, height=28, width=260, bg=Theme.CARD, highlightthickness=0, bd=0)
        self.fit_badge.pack(side="right")

    def _draw_fit_badge(self, text: str, bg_hex: str, fg_hex: str) -> None:
        self.fit_badge.configure(bg=Theme.CARD)
        self.fit_badge.delete("all")
        w = max(140, len(text) * 7 + 28)
        self.fit_badge.configure(width=w)
        draw_rounded_shape(self.fit_badge, 0, 0, w, 28, 14, bg_hex, tag="badge")
        self.fit_badge.create_text(w / 2, 14, text=text, fill=fg_hex, font=Theme.FONT_SMALL)

    def _on_toggle_keep_drives(self) -> None:
        keep = self.keep_other_drives_var.get()
        for item in self.backup_items:
            if item.kind == "drive_data" and not item.name.upper().startswith("C:"):
                item.selected = not keep
        self._populate_backup_tree()
        self._refresh_storage_summary()

    def _on_browse_dest(self) -> None:
        chosen = filedialog.askdirectory(title="Choose Backup Folder")
        if chosen:
            p = Path(chosen)
            if p.name.lower() != "wintolinbackup":
                p = p / "WinToLinBackup"
            self.dest_var.set(str(p))

    def _on_add_custom_folder(self) -> None:
        if self._busy:
            return
        chosen = filedialog.askdirectory(title="Select Folder to Add")
        if not chosen:
            return
        path = Path(chosen)
        if path in self.custom_paths:
            return

        self._set_busy(True, f"Scanning {path.name}...")

        def worker() -> None:
            try:
                files, total = core.collect_files(
                    path,
                    progress_cb=lambda msg: self.root.after(0, lambda m=msg: self.status_var.set(m)),
                )
                self.root.after(0, lambda: self._finish_custom_folder_scan(path, files, total))
            except Exception as exc:
                error = str(exc)
                self.root.after(0, lambda e=error: self._fail_busy(f"Could not scan {path}: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_custom_folder_scan(
        self, path: Path, files: list[tuple[Path, str, int, str]], total: int
    ) -> None:
        if not files:
            self._set_busy(False, "Folder scan finished; no files were found.")
            SoftModal(self.root, "Empty Folder", f"No files were found inside {path}.")
            return
        self.custom_paths.append(path)
        idx = len(self.custom_paths)
        self.backup_items.append(
            core.BackupItem(
                id=f"custom_{idx}_{path.name}",
                category="Game Saves",
                kind="custom_save",
                name=path.name,
                windows_source=path,
                bundle_rel_root=f"payload/games/custom/{idx}_{path.name}",
                linux_target=f"$XDG_DATA_HOME/game-saves/custom/{idx}_{path.name}",
                hash_files=True,
                selected=True,
                files=files,
                total_bytes=total,
            )
        )
        self._populate_backup_tree()
        self._refresh_storage_summary()
        self._set_busy(False, f"Added {path.name}: {len(files):,} files found.")

    def _set_all_backup(self, value: bool) -> None:
        for item in self.backup_items:
            item.selected = value
        self._populate_backup_tree()
        self._refresh_storage_summary()

    def _on_scan_pc(self) -> None:
        if self._busy:
            return
        keep_other_drives_unchecked = self.keep_other_drives_var.get()
        custom_paths = list(self.custom_paths)
        self._set_busy(True, "Scanning your files and drives...")

        def worker() -> None:
            try:
                items, meta = core.scan_backup_items(
                    keep_other_drives_unchecked=keep_other_drives_unchecked,
                    custom_paths=custom_paths,
                    progress_cb=lambda msg: self.root.after(0, lambda m=msg: self.status_var.set(m)),
                )
                self.root.after(0, lambda: self._finish_scan_pc(items, meta))
            except Exception as exc:
                error = str(exc)
                self.root.after(0, lambda e=error: self._fail_busy(f"Scan failed: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan_pc(self, items: list[core.BackupItem], meta: dict[str, Any]) -> None:
        self.backup_items = items
        self.drive_meta = meta
        self._populate_backup_tree()
        self._refresh_storage_summary()
        self._set_busy(False, f"Found {len(items)} items ready to check.")
        warnings = meta.get("warnings", [])
        if warnings:
            shown = warnings[:6]
            details = "\n".join(f"• {warning}" for warning in shown)
            extra = len(warnings) - len(shown)
            if extra:
                details += f"\n• ...and {extra} more warning(s)."
            SoftModal(
                self.root,
                f"Scan finished with {len(warnings)} warning(s)",
                "Some locations could not be read, so the estimate may be incomplete. "
                "Review these access warnings and check protected folders or drives manually.\n\n" + details,
            )

    def _populate_backup_tree(self) -> None:
        if not hasattr(self, "backup_tree"):
            return
        self.backup_tree.delete(*self.backup_tree.get_children())
        self._tree_item_to_backup_idx.clear()
        self._tree_cat_to_indices.clear()

        raw_q = self.search_backup_var.get().strip()
        query = "" if raw_q == "Search items..." else raw_q.lower()
        categories: dict[str, list[int]] = {}
        for idx, item in enumerate(self.backup_items):
            if query and query not in item.name.lower() and query not in item.category.lower() and query not in item.linux_target.lower():
                continue
            categories.setdefault(item.category, []).append(idx)

        for cat_name, indices in categories.items():
            cat_bytes = sum(self.backup_items[i].total_bytes for i in indices if self.backup_items[i].selected)
            cat_files = sum(self.backup_items[i].file_count for i in indices if self.backup_items[i].selected)
            all_sel = all(self.backup_items[i].selected for i in indices)
            cat_id = self.backup_tree.insert(
                "",
                "end",
                text=cat_name,
                values=(CHECK_ON if all_sel else CHECK_OFF, "Group", f"{cat_files}", core.format_bytes(cat_bytes), ""),
                open=True,
            )
            self._tree_cat_to_indices[cat_id] = indices
            for idx in indices:
                it = self.backup_items[idx]
                row_id = self.backup_tree.insert(
                    cat_id,
                    "end",
                    text=it.name,
                    values=(
                        CHECK_ON if it.selected else CHECK_OFF,
                        it.category,
                        f"{it.file_count}",
                        core.format_bytes(it.total_bytes),
                        it.linux_target,
                    ),
                )
                self._tree_item_to_backup_idx[row_id] = idx

    def _toggle_tree_node(self, node_id: str) -> None:
        if node_id in self._tree_item_to_backup_idx:
            idx = self._tree_item_to_backup_idx[node_id]
            self.backup_items[idx].selected = not self.backup_items[idx].selected
        elif node_id in self._tree_cat_to_indices:
            indices = self._tree_cat_to_indices[node_id]
            target_state = not all(self.backup_items[i].selected for i in indices)
            for i in indices:
                self.backup_items[i].selected = target_state
        else:
            return
        self._populate_backup_tree()
        self._refresh_storage_summary()

    def _on_backup_tree_click(self, event: tk.Event) -> None:
        if self.backup_tree.identify("region", event.x, event.y) not in {"cell", "tree"}:
            return
        row_id = self.backup_tree.identify_row(event.y)
        if row_id:
            self._toggle_tree_node(row_id)

    def _on_backup_tree_space(self, _event: tk.Event) -> None:
        sel = self.backup_tree.selection()
        if sel:
            self._toggle_tree_node(sel[0])

    def _refresh_storage_summary(self) -> None:
        selected = [it for it in self.backup_items if it.selected]
        req_bytes = sum(it.total_bytes for it in selected)
        req_files = sum(it.file_count for it in selected)
        self.storage_req_var.set(f"Need {core.format_bytes(req_bytes)} · {len(selected)} items · {req_files} files")

        dest_str = self.dest_var.get().strip()
        if not dest_str:
            self._draw_fit_badge("Pick a destination folder", Theme.WARN_BG, Theme.WARN_FG)
            return

        probe = Path(dest_str)
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(str(probe)).free
            if req_bytes == 0:
                self._draw_fit_badge(f"{core.format_bytes(free)} free", Theme.SUBTLE, Theme.MUTED)
            elif req_bytes < free * 0.9:
                self._draw_fit_badge(f"Fits easily · {core.format_bytes(free)} free", Theme.GOOD_BG, Theme.GOOD_FG)
            elif req_bytes <= free:
                self._draw_fit_badge(f"Tight fit · {core.format_bytes(free)} free", Theme.WARN_BG, Theme.WARN_FG)
            else:
                shortfall = req_bytes - free
                self._draw_fit_badge(f"Need {core.format_bytes(shortfall)} more space", Theme.BAD_BG, Theme.BAD_FG)
        except OSError:
            self._draw_fit_badge("Free space unknown", Theme.WARN_BG, Theme.WARN_FG)

    def _on_start_backup(self) -> None:
        if self._busy:
            return
        selected = [it for it in self.backup_items if it.selected]
        if not selected:
            SoftModal(self.root, "Nothing Selected", "Scan your PC and pick at least one item to back up.")
            return
        dest_text = self.dest_var.get().strip()
        if not dest_text:
            SoftModal(self.root, "Choose a Backup Folder", "Enter or browse to a folder for the backup first.")
            return
        dest = Path(dest_text).expanduser()
        req_bytes = sum(it.total_bytes for it in selected)
        driver_opts = {
            "enable_drivers": self.drv_enable_var.get(),
            "gaming_stack": self.drv_gaming_stack_var.get(),
            "with_aur": self.drv_aur_var.get(),
        }

        modal = SoftModal(
            self.root,
            "Start Backup",
            f"Back up {len(selected)} items ({core.format_bytes(req_bytes)}) to {dest}?",
            confirm_mode=True,
            confirm_text="Start Backup",
        )
        if not modal.result:
            return

        total_files = max(1, sum(it.file_count for it in selected))
        self._set_busy(True, f"Backing up to {dest}...")
        self.progress.set_progress(0, total_files)

        def worker() -> None:
            try:
                apps_data = self.apps_manifest
                if apps_data is None and self.is_windows:
                    self.root.after(0, lambda: self.status_var.set("Checking installed apps..."))
                    apps_data = core.scan_installed_apps()

                def on_prog(msg: str, cur: int, tot: int) -> None:
                    self.root.after(0, lambda m=msg, c=cur, t=tot: self._update_progress(m, c, t))

                out = core.export_selected_bundle(
                    destination=dest,
                    selected_items=self.backup_items,
                    drive_meta=self.drive_meta,
                    apps_manifest=apps_data,
                    driver_options=driver_opts,
                    progress_cb=on_prog,
                )
                self.root.after(0, lambda: self._finish_backup(out, apps_data))
            except Exception as exc:
                error = str(exc)
                self.root.after(0, lambda e=error: self._fail_busy(f"Backup failed: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _update_progress(self, msg: str, cur: int, tot: int) -> None:
        self.progress.set_progress(cur, max(1, tot))
        self.status_var.set(msg)

    def _finish_backup(self, out: Path, apps_data: dict[str, Any] | None) -> None:
        if apps_data is not None and self.apps_manifest is None:
            self.apps_manifest = apps_data
            self._populate_apps_tree()
        self.bundle_dir_var.set(str(out))
        self._refresh_storage_summary()
        self._set_busy(False, f"Saved to {out}")
        SoftModal(
            self.root,
            "Backup Ready",
            f"Saved to {out}.\n\nBefore installing Arch, run 'powercfg /h off' in Admin CMD and only format C:.",
        )

    # ------------------------------------------------------------------
    # Tab 2: Linux Apps & Drivers
    # ------------------------------------------------------------------
    def _build_apps_tab(self, parent: tk.Frame) -> None:
        top_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=12
        )
        top_card.pack(fill="x", pady=(0, 12))
        top = top_card.body

        PillButton(top, "Scan Apps", command=self._on_scan_apps, variant="primary", width=116).pack(
            side="left", padx=(0, 10)
        )
        self.strategy_filter_var.trace_add("write", lambda *_: self._populate_apps_tree())
        RoundedDropdown(
            top,
            variable=self.strategy_filter_var,
            options=list(FILTER_TO_STRATEGY.keys()),
            width=145,
        ).pack(side="left", padx=(0, 8))

        self.search_apps_var.trace_add("write", lambda *_: self._populate_apps_tree())
        RoundedEntry(top, textvariable=self.search_apps_var, placeholder="Search apps...", width=220).pack(side="left")

        PillButton(top, "Clear All", command=lambda: self._set_all_apps(False), width=96).pack(side="right", padx=(6, 0))
        PillButton(top, "Recommended", command=self._select_recommended_apps, width=124).pack(side="right")

        list_card = RoundedCard(
            parent,
            bg_outer_role="SHELL",
            fill_role="CARD",
            border_role="BORDER",
            radius=16,
            padding=12,
            expanding=True,
        )
        list_card.pack(fill="both", expand=True, pady=(0, 12))
        lf = list_card.body

        cols = ("sel", "strategy", "packages", "notes")
        self.apps_tree = ttk.Treeview(
            lf, columns=cols, show="tree headings", selectmode="browse", style="Soft.Treeview"
        )
        self.apps_tree.heading("#0", text="Windows App", anchor="w")
        self.apps_tree.heading("sel", text="Install", anchor="center")
        self.apps_tree.heading("strategy", text="Status", anchor="w")
        self.apps_tree.heading("packages", text="Linux App", anchor="w")
        self.apps_tree.heading("notes", text="Details", anchor="w")

        self.apps_tree.column("#0", width=220, minwidth=150)
        self.apps_tree.column("sel", width=60, minwidth=46, anchor="center", stretch=False)
        self.apps_tree.column("strategy", width=135, minwidth=110)
        self.apps_tree.column("packages", width=220, minwidth=140)
        self.apps_tree.column("notes", width=360, minwidth=180)

        vsb = ttk.Scrollbar(lf, orient="vertical", command=self.apps_tree.yview, style="Soft.Vertical.TScrollbar")
        self.apps_tree.configure(yscrollcommand=vsb.set)
        self.apps_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y", padx=(6, 0))

        self.apps_tree.bind("<Button-1>", self._on_apps_tree_click)

        drv_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=14
        )
        drv_card.pack(fill="x")
        drv = drv_card.body

        make_label(drv, bg_role="CARD", fg_role="TEXT", text="Game Drivers", font=Theme.FONT_HEADING).pack(
            anchor="w", pady=(0, 8)
        )
        SoftToggle(drv, text="Graphics & Vulkan drivers", variable=self.drv_enable_var).pack(anchor="w", pady=3)
        SoftToggle(drv, text="Steam & game tools", variable=self.drv_gaming_stack_var).pack(anchor="w", pady=3)
        SoftToggle(drv, text="Extra gaming tools (AUR)", variable=self.drv_aur_var).pack(anchor="w", pady=3)

    def _on_scan_apps(self) -> None:
        if self._busy:
            return
        self._set_busy(True, "Scanning installed apps...")

        def worker() -> None:
            try:
                res = core.scan_installed_apps()
                self.root.after(0, lambda: self._finish_scan_apps(res))
            except Exception as exc:
                error = str(exc)
                self.root.after(0, lambda e=error: self._fail_busy(f"App scan failed: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan_apps(self, res: dict[str, Any]) -> None:
        self.apps_manifest = res
        self._populate_apps_tree()
        self._set_busy(False, f"Found {res.get('total_apps', 0)} apps.")

    def _load_apps_from_bundle(self) -> None:
        bundle = Path(self.bundle_dir_var.get())
        p = bundle / "apps-manifest.json"
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8-sig"))
                if not isinstance(loaded, dict) or not isinstance(loaded.get("apps", []), list):
                    raise ValueError("The apps manifest must be an object with an apps list.")
                for app in loaded.get("apps", []):
                    if not isinstance(app, dict):
                        raise ValueError("The apps list contains an invalid entry.")
                    app.setdefault("selected", app.get("strategy") in {"convert_and_install", "replace_with_linux"})
                self.apps_manifest = loaded
                self._populate_apps_tree()
            except (OSError, ValueError, TypeError) as exc:
                SoftModal(self.root, "Could Not Load Apps", f"The app list in {p} could not be read.\n\n{exc}")

    def _populate_apps_tree(self) -> None:
        if not hasattr(self, "apps_tree"):
            return
        self.apps_tree.delete(*self.apps_tree.get_children())
        self._app_row_to_idx.clear()
        if not self.apps_manifest:
            return

        strat_key = FILTER_TO_STRATEGY.get(self.strategy_filter_var.get(), "All")
        raw_q = self.search_apps_var.get().strip()
        query = "" if raw_q == "Search apps..." else raw_q.lower()
        for idx, app in enumerate(self.apps_manifest.get("apps", [])):
            strat = app.get("strategy", "")
            if strat_key != "All" and strat != strat_key:
                continue
            name = app.get("windows_name", "")
            pkgs = list(app.get("arch_pacman") or []) + list(app.get("arch_aur") or [])
            if app.get("arch_flatpak"):
                pkgs.append(f"flatpak:{app['arch_flatpak']}")
            pkg_str = ", ".join(pkgs) if pkgs else "-"
            status_label = STRATEGY_LABELS.get(strat, strat)
            if query and query not in name.lower() and query not in pkg_str.lower() and query not in status_label.lower():
                continue

            row_id = self.apps_tree.insert(
                "",
                "end",
                text=name,
                values=(CHECK_ON if app.get("selected") else CHECK_OFF, status_label, pkg_str, app.get("notes", "")),
            )
            self._app_row_to_idx[row_id] = idx

    def _on_apps_tree_click(self, event: tk.Event) -> None:
        if not self.apps_manifest:
            return
        row_id = self.apps_tree.identify_row(event.y)
        if not row_id or row_id not in self._app_row_to_idx:
            return
        idx = self._app_row_to_idx[row_id]
        app = self.apps_manifest["apps"][idx]
        if app.get("strategy") == "incompatible_drop":
            SoftModal(self.root, "Windows Only", f"{app['windows_name']} does not run on Linux.")
            return
        app["selected"] = not app.get("selected", False)
        self._populate_apps_tree()

    def _set_all_apps(self, value: bool) -> None:
        if not self.apps_manifest:
            return
        for app in self.apps_manifest["apps"]:
            if app.get("strategy") != "incompatible_drop":
                app["selected"] = value
        self._populate_apps_tree()

    def _select_recommended_apps(self) -> None:
        if not self.apps_manifest:
            return
        for app in self.apps_manifest["apps"]:
            app["selected"] = app.get("strategy") in {"convert_and_install", "replace_with_linux"}
        self._populate_apps_tree()

    # ------------------------------------------------------------------
    # Tab 3: Restore & Install on Arch
    # ------------------------------------------------------------------
    def _build_arch_tab(self, parent: tk.Frame) -> None:
        opts_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=14
        )
        opts_card.pack(fill="x", pady=(0, 12))
        opts = opts_card.body

        row1 = make_frame(opts, bg_role="CARD")
        row1.pack(fill="x", pady=(0, 10))
        make_label(row1, bg_role="CARD", fg_role="TEXT", text="Backup Folder", font=Theme.FONT_HEADING).pack(
            side="left", padx=(0, 10)
        )
        RoundedEntry(row1, textvariable=self.bundle_dir_var, placeholder="Choose backup folder...", width=390).pack(
            side="left", padx=(0, 8)
        )
        PillButton(row1, "Browse", command=self._on_browse_bundle, width=90).pack(side="left", padx=(0, 14))
        RoundedDropdown(
            row1, variable=self.conflict_label_var, options=list(CONFLICT_LABELS.keys()), width=155
        ).pack(side="right")

        row2 = make_frame(opts, bg_role="CARD")
        row2.pack(fill="x")
        for label, var in (
            ("Personal", self.restore_personal_var),
            ("Settings", self.restore_dotfiles_var),
            ("Game Saves", self.restore_games_var),
            ("Steam Data", self.restore_steam_var),
            ("Other Drives", self.restore_drives_var),
        ):
            SoftToggle(row2, text=label, variable=var).pack(side="left", padx=(0, 16))

        actions_card = RoundedCard(
            parent, bg_outer_role="SHELL", fill_role="CARD", border_role="BORDER", radius=16, padding=12
        )
        actions_card.pack(fill="x", pady=(0, 12))
        btns = actions_card.body

        PillButton(btns, "Preview", command=lambda: self._run_arch_restore(apply=False), width=102).pack(
            side="left", padx=(0, 8)
        )
        PillButton(
            btns, "Restore Files", command=lambda: self._run_arch_restore(apply=True), variant="primary", width=130
        ).pack(side="left", padx=(0, 8))
        PillButton(btns, "Install Drivers", command=self._run_arch_drivers, width=130).pack(side="left", padx=(0, 8))
        PillButton(btns, "Install Apps", command=self._run_arch_apps, width=120).pack(side="left", padx=(0, 8))
        PillButton(btns, "Link Saves", command=self._run_arch_link_saves, width=116).pack(side="left")

        log_card = RoundedCard(
            parent,
            bg_outer_role="SHELL",
            fill_role="CARD",
            border_role="BORDER",
            radius=16,
            padding=14,
            expanding=True,
        )
        log_card.pack(fill="both", expand=True)
        lf = log_card.body

        make_label(lf, bg_role="CARD", fg_role="TEXT", text="Activity Log", font=Theme.FONT_HEADING).pack(
            anchor="w", pady=(0, 6)
        )
        self.arch_log = scrolledtext.ScrolledText(
            lf,
            height=16,
            font=Theme.FONT_MONO,
            bg=Theme.SHELL,
            fg=Theme.TEXT,
            insertbackground=Theme.TEXT,
            bd=0,
            highlightthickness=0,
            padx=10,
            pady=8,
        )
        self.arch_log.pack(fill="both", expand=True)

    def _on_browse_bundle(self) -> None:
        chosen = filedialog.askdirectory(title="Select Backup Folder")
        if chosen:
            self.bundle_dir_var.set(chosen)
            self._load_apps_from_bundle()

    def _append_log(self, text: str) -> None:
        self.arch_log.insert("end", text + "\n")
        self.arch_log.see("end")

    def _run_arch_subprocess(self, script_name: str, extra_args: list[str]) -> None:
        if self._busy:
            return
        bundle = Path(self.bundle_dir_var.get().strip())
        script = bundle / script_name
        if not script.is_file():
            script = core.LINUX_DIR / script_name
        if not script.is_file():
            SoftModal(self.root, "Missing File", f"Could not find {script_name} in {bundle}.")
            return

        self.arch_log.delete("1.0", "end")
        self._set_busy(True, f"Running {script_name}...")

        def worker() -> None:
            cmd = [sys.executable, str(script), *extra_args]
            self.root.after(0, lambda: self._append_log("$ " + " ".join(cmd)))
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            assert proc.stdout is not None
            for line in proc.stdout:
                self.root.after(0, lambda l=line.rstrip("\r\n"): self._append_log(l))
            rc = proc.wait()
            self.root.after(0, lambda: self._set_busy(False, f"Finished (code {rc})."))

        threading.Thread(target=worker, daemon=True).start()

    def _run_arch_restore(self, apply: bool) -> None:
        bundle = self.bundle_dir_var.get().strip()
        conflict_mode = CONFLICT_LABELS.get(self.conflict_label_var.get(), "backup")
        args = ["--bundle", bundle, "--conflict", conflict_mode]
        for flag, var in (
            ("personal", self.restore_personal_var),
            ("dotfiles", self.restore_dotfiles_var),
            ("games", self.restore_games_var),
            ("steam", self.restore_steam_var),
            ("drives", self.restore_drives_var),
        ):
            if var.get():
                args.extend(["--only", flag])
        if apply:
            args.append("--apply")
        self._run_arch_subprocess("restore_arch.py", args)

    def _run_arch_drivers(self) -> None:
        if self.is_windows:
            SoftModal(self.root, "Arch Linux Only", "Run this step after booting into Arch Linux.")
            return
        args = ["--bundle", self.bundle_dir_var.get().strip()]
        if not self.drv_gaming_stack_var.get():
            args.append("--drivers-only")
        if self.drv_aur_var.get():
            args.append("--with-aur")
        args.append("--apply")
        self._run_arch_subprocess("install_game_drivers.py", args)

    def _run_arch_apps(self) -> None:
        if self.is_windows:
            SoftModal(self.root, "Arch Linux Only", "Run this step after booting into Arch Linux.")
            return
        bundle = Path(self.bundle_dir_var.get().strip())
        if self.apps_manifest is not None and bundle.is_dir():
            selected = [a for a in self.apps_manifest.get("apps", []) if a.get("selected", False)]
            out_obj = {
                "schema_version": 1,
                "created_utc": self.apps_manifest.get("created_utc"),
                "total_apps": len(selected),
                "apps": selected,
            }
            (bundle / "apps-manifest.json").write_text(json.dumps(out_obj, indent=2), encoding="utf-8")
        self._run_arch_subprocess("migrate_apps.py", ["--bundle", str(bundle), "--apply"])

    def _run_arch_link_saves(self) -> None:
        if self.is_windows:
            SoftModal(self.root, "Arch Linux Only", "Run this step after booting into Arch Linux.")
            return
        self._run_arch_subprocess("restore_arch.py", ["--link-saves", "--apply"])

    def _set_busy(self, busy: bool, status: str) -> None:
        self._busy = busy
        self.status_var.set(status)
        if busy:
            self.progress.start_indeterminate()
        else:
            self.progress.stop()

    def _fail_busy(self, err: str) -> None:
        self._set_busy(False, err)
        SoftModal(self.root, "Something Went Wrong", err)


def main() -> int:
    root = tk.Tk()
    WinToLinApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
