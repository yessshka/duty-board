"""Лёгкая тема оформления дежурного экрана на стандартных ttk/Tk 8.6.

Модуль не требует сторонних пакетов и не зависит от бизнес-логики приложения.
Цвета собраны в два набора токенов (тёмный и светлый), а все виджеты получают
единые стили, состояния и отступы.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

DEFAULT_THEME = "dark"
THEME_LABELS = {"dark": "Тёмная", "light": "Светлая"}

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#11161C",
        "surface": "#182029",
        "surface_alt": "#202B36",
        "control_bg": "#202B36",
        "control_hover": "#2A3948",
        "control_active": "#35495B",
        "field_bg": "#0F141A",
        "row_bg": "#202B36",
        "border": "#2C3A48",
        "border_strong": "#405164",
        "text": "#E8EEF5",
        "muted": "#9AA8B6",
        "accent": "#73AEE3",
        "on_accent": "#11161C",
        "accent_hover": "#8CC0EF",
        "accent_active": "#5F9ED6",
        "accent_soft": "#20394D",
        "accent_soft_hover": "#2A4A62",
        "on_accent_soft": "#9CCBEF",
        "success": "#6FC49B",
        "on_success": "#11161C",
        "success_soft": "#1F3A30",
        "success_soft_hover": "#294A3D",
        "on_success_soft": "#8ED6B2",
        "warning": "#E3B65B",
        "danger": "#F19A9A",
        "on_danger": "#11161C",
        "danger_soft": "#3A2328",
        "danger_soft_hover": "#4A2B31",
        "on_danger_soft": "#F3AAAA",
        "disabled_bg": "#1A232C",
        "disabled_fg": "#6D7F91",
        "selection_bg": "#2A4C67",
        "selection_fg": "#E8EEF5",
        "focus": "#8CC0EF",
    },
    "light": {
        "bg": "#F3F6F9",
        "surface": "#FFFFFF",
        "surface_alt": "#F4F7FA",
        "control_bg": "#E9EEF4",
        "control_hover": "#DBE4EE",
        "control_active": "#CDD9E5",
        "field_bg": "#FFFFFF",
        "row_bg": "#F3F6FA",
        "border": "#D5DEE7",
        "border_strong": "#B9C6D3",
        "text": "#17212B",
        "muted": "#5F6B7A",
        "accent": "#2F6FAB",
        "on_accent": "#FFFFFF",
        "accent_hover": "#286198",
        "accent_active": "#21517F",
        "accent_soft": "#E1EEF9",
        "accent_soft_hover": "#D2E5F5",
        "on_accent_soft": "#235D91",
        "success": "#1B7F5C",
        "on_success": "#FFFFFF",
        "success_soft": "#E1F3EB",
        "success_soft_hover": "#D0EADF",
        "on_success_soft": "#176348",
        "warning": "#946200",
        "danger": "#B4232A",
        "on_danger": "#FFFFFF",
        "danger_soft": "#FBE9EA",
        "danger_soft_hover": "#F6D7D9",
        "on_danger_soft": "#932027",
        "disabled_bg": "#E8EDF2",
        "disabled_fg": "#7A8796",
        "selection_bg": "#D6E8F8",
        "selection_fg": "#17212B",
        "focus": "#2F6FAB",
    },
}


def normalize_theme(name: str | None, default: str = DEFAULT_THEME) -> str:
    return name if name in PALETTES else default


def get_palette(name: str | None = None) -> dict[str, str]:
    return dict(PALETTES[normalize_theme(name)])


def _button_style(
    style: ttk.Style,
    name: str,
    palette: dict[str, str],
    *,
    bg: str,
    fg: str,
    hover: str,
    active: str,
    font: tuple,
    padding: tuple[int, int],
) -> None:
    border = palette["border"]
    disabled_bg = palette["disabled_bg"]
    disabled_fg = palette["disabled_fg"]
    focus = palette["focus"]
    style.configure(
        name,
        background=bg,
        foreground=fg,
        bordercolor=border,
        lightcolor=bg,
        darkcolor=bg,
        focuscolor=focus,
        padding=padding,
        font=font,
        relief="flat",
        anchor="center",
    )
    style.map(
        name,
        background=[
            ("disabled", disabled_bg),
            ("pressed", active),
            ("active", hover),
        ],
        foreground=[
            ("disabled", disabled_fg),
            ("pressed", fg),
            ("active", fg),
        ],
        bordercolor=[
            ("disabled", disabled_bg),
            ("focus", focus),
            ("pressed", active),
            ("active", hover),
        ],
        lightcolor=[
            ("disabled", disabled_bg),
            ("pressed", active),
            ("active", hover),
        ],
        darkcolor=[
            ("disabled", disabled_bg),
            ("pressed", active),
            ("active", hover),
        ],
    )


def apply_theme(root: tk.Misc, name: str, ui_font: str, mono_font: str) -> dict[str, str]:
    """Применяет палитру и все ttk-стили; возвращает активные токены."""
    p = get_palette(name)
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    body = (ui_font, 10)
    small = (ui_font, 9)
    strong = (ui_font, 10, "bold")
    section = (ui_font, 11, "bold")
    title = (ui_font, 16, "bold")

    style.configure("TFrame", background=p["bg"])
    style.configure("TLabel", background=p["bg"], foreground=p["text"], font=body)
    style.configure("TSeparator", background=p["border"])
    style.configure(
        "Card.TFrame",
        background=p["surface"],
        bordercolor=p["border"],
        lightcolor=p["border"],
        darkcolor=p["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure("Surface.TFrame", background=p["surface"])
    style.configure("Row.TFrame", background=p["row_bg"])
    style.configure("Dialog.TFrame", background=p["surface"])

    _button_style(
        style,
        "TButton",
        p,
        bg=p["control_bg"],
        fg=p["text"],
        hover=p["control_hover"],
        active=p["control_active"],
        font=strong,
        padding=(12, 6),
    )
    _button_style(
        style,
        "Secondary.TButton",
        p,
        bg=p["control_bg"],
        fg=p["text"],
        hover=p["control_hover"],
        active=p["control_active"],
        font=strong,
        padding=(12, 6),
    )
    _button_style(
        style,
        "Ghost.TButton",
        p,
        bg=p["surface"],
        fg=p["muted"],
        hover=p["control_bg"],
        active=p["control_hover"],
        font=strong,
        padding=(10, 6),
    )
    _button_style(
        style,
        "Primary.TButton",
        p,
        bg=p["accent"],
        fg=p["on_accent"],
        hover=p["accent_hover"],
        active=p["accent_active"],
        font=strong,
        padding=(14, 6),
    )
    _button_style(
        style,
        "Selected.TButton",
        p,
        bg=p["accent_soft"],
        fg=p["on_accent_soft"],
        hover=p["accent_soft_hover"],
        active=p["accent_soft_hover"],
        font=strong,
        padding=(12, 6),
    )
    _button_style(
        style,
        "Danger.TButton",
        p,
        bg=p["danger_soft"],
        fg=p["on_danger_soft"],
        hover=p["danger_soft_hover"],
        active=p["danger_soft_hover"],
        font=strong,
        padding=(14, 6),
    )
    _button_style(
        style,
        "Done.TButton",
        p,
        bg=p["success_soft"],
        fg=p["on_success_soft"],
        hover=p["success_soft_hover"],
        active=p["success_soft_hover"],
        font=(ui_font, 9, "bold"),
        padding=(10, 4),
    )
    _button_style(
        style,
        "Small.TButton",
        p,
        bg=p["control_bg"],
        fg=p["text"],
        hover=p["control_hover"],
        active=p["control_active"],
        font=(ui_font, 9, "bold"),
        padding=(8, 3),
    )
    _button_style(
        style,
        "SmallDanger.TButton",
        p,
        bg=p["danger_soft"],
        fg=p["on_danger_soft"],
        hover=p["danger_soft_hover"],
        active=p["danger_soft_hover"],
        font=(ui_font, 9, "bold"),
        padding=(8, 3),
    )

    style.configure(
        "TEntry",
        fieldbackground=p["field_bg"],
        foreground=p["text"],
        insertcolor=p["text"],
        bordercolor=p["border_strong"],
        lightcolor=p["border_strong"],
        darkcolor=p["border_strong"],
        selectbackground=p["selection_bg"],
        selectforeground=p["selection_fg"],
        padding=(8, 5),
        relief="flat",
    )
    style.map(
        "TEntry",
        fieldbackground=[
            ("disabled", p["disabled_bg"]),
            ("readonly", p["surface_alt"]),
        ],
        foreground=[("disabled", p["disabled_fg"])],
        insertcolor=[("disabled", p["disabled_fg"])],
        bordercolor=[
            ("focus", p["focus"]),
            ("disabled", p["border"]),
        ],
        lightcolor=[("focus", p["focus"]), ("disabled", p["border"])],
        darkcolor=[("focus", p["focus"]), ("disabled", p["border"])],
    )

    style.configure(
        "TScrollbar",
        background=p["control_bg"],
        troughcolor=p["surface"],
        bordercolor=p["surface"],
        lightcolor=p["control_bg"],
        darkcolor=p["control_bg"],
        arrowcolor=p["muted"],
        borderwidth=0,
        relief="flat",
        arrowsize=11,
        width=10,
    )
    style.map(
        "TScrollbar",
        background=[("pressed", p["control_active"]), ("active", p["control_hover"])],
        arrowcolor=[("pressed", p["text"]), ("active", p["text"])],
    )

    # Текстовые стили для разных поверхностей.
    style.configure("Title.TLabel", background=p["bg"], foreground=p["text"], font=title)
    style.configure(
        "Heading.TLabel",
        background=p["surface"],
        foreground=p["text"],
        font=section,
    )
    style.configure(
        "DialogTitle.TLabel",
        background=p["surface"],
        foreground=p["text"],
        font=(ui_font, 13, "bold"),
    )
    style.configure(
        "DangerHeading.TLabel",
        background=p["surface"],
        foreground=p["danger"],
        font=(ui_font, 13, "bold"),
    )
    style.configure(
        "WarningHeading.TLabel",
        background=p["surface"],
        foreground=p["warning"],
        font=(ui_font, 13, "bold"),
    )
    style.configure("Surface.TLabel", background=p["surface"], foreground=p["text"], font=body)
    style.configure("SurfaceMuted.TLabel", background=p["surface"], foreground=p["muted"], font=small)
    style.configure("Muted.TLabel", background=p["bg"], foreground=p["muted"], font=small)
    style.configure("Clock.TLabel", background=p["surface"], foreground=p["text"], font=(mono_font, 16, "bold"))
    style.configure("BoardClock.TLabel", background=p["surface"], foreground=p["text"], font=(mono_font, 24, "bold"))
    style.configure("Shift.TLabel", background=p["surface"], foreground=p["muted"], font=body)
    style.configure("BoardShift.TLabel", background=p["surface"], foreground=p["muted"], font=(ui_font, 11))

    # Смысловые акценты заголовков информационных секций.
    for role, token in (
        ("Focus", "accent"),
        ("Wait", "danger"),
        ("Risk", "warning"),
        ("Safe", "success"),
    ):
        colour = p[token] if token != "accent" else p["on_accent_soft"]
        style.configure(
            f"{role}.TLabel",
            background=p["surface"],
            foreground=colour,
            font=(ui_font, 10, "bold"),
        )

    # Текст в строках карточек.
    style.configure("Row.TLabel", background=p["row_bg"], foreground=p["text"], font=body)
    style.configure("RowMeta.TLabel", background=p["row_bg"], foreground=p["muted"], font=small)
    style.configure("RowWarning.TLabel", background=p["row_bg"], foreground=p["warning"], font=small)
    style.configure("RowSuccess.TLabel", background=p["row_bg"], foreground=p["success"], font=small)
    style.configure(
        "RowNumber.TLabel",
        background=p["row_bg"],
        foreground=p["on_accent_soft"],
        font=(ui_font, 12, "bold"),
    )
    style.configure(
        "RowStrong.TLabel",
        background=p["row_bg"],
        foreground=p["text"],
        font=strong,
    )

    # Содержимое табло смены: крупнее, чем в рабочем окне.
    style.configure("Board.TLabel", background=p["surface"], foreground=p["text"], font=(ui_font, 12))
    style.configure(
        "BoardStrong.TLabel",
        background=p["surface"],
        foreground=p["text"],
        font=(ui_font, 12, "bold"),
    )
    style.configure("BoardMuted.TLabel", background=p["surface"], foreground=p["muted"], font=(ui_font, 11))

    style.configure("Status.TLabel", background=p["bg"], foreground=p["muted"], font=small)
    return p


# ---------------------------------------------------------------------------
# Небольшие модальные окна в той же теме. Они заменяют системные
# messagebox/simpledialog только в интерфейсе дежурной доски.
# ---------------------------------------------------------------------------


def _geometry_over(parent: tk.Misc, win: tk.Toplevel) -> None:
    win.update_idletasks()
    w = max(win.winfo_reqwidth(), 300)
    h = max(win.winfo_reqheight(), 100)
    try:
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
    except tk.TclError:
        px = py = 0
        pw = ph = 0
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    x = px + max(0, (pw - w) // 2)
    y = py + max(0, (ph - h) // 2)
    x = max(12, min(x, sw - w - 24))
    y = max(12, min(y, sh - h - 48))
    win.geometry(f"+{x}+{y}")


def _dialog_shell(parent: tk.Misc, title: str):
    palette = get_palette(getattr(parent, "theme_name", None))
    # parent — окно приложения; у Toplevel тема хранится в app/theme_name.
    app = getattr(parent, "app", None)
    if app is not None:
        palette = get_palette(getattr(app, "theme_name", None))
    top = tk.Toplevel(parent)
    top.withdraw()
    top.title(title)
    top.resizable(False, False)
    top.configure(bg=palette["bg"])
    try:
        top.transient(parent.winfo_toplevel())
    except tk.TclError:
        pass
    shell = ttk.Frame(top, style="Card.TFrame", padding=(20, 16))
    shell.pack(fill="both", expand=True)
    return top, shell


def _show_modal(top: tk.Toplevel, focus_widget: tk.Misc) -> None:
    top.deiconify()
    top.update_idletasks()
    _geometry_over(top.master, top)
    try:
        top.wait_visibility()
        top.grab_set()
    except tk.TclError:
        pass
    focus_widget.focus_set()


def show_message(
    parent: tk.Misc,
    title: str,
    message: str,
    *,
    kind: str = "info",
) -> None:
    top, shell = _dialog_shell(parent, title)
    if kind == "error":
        title_style = "DangerHeading.TLabel"
    elif kind == "warning":
        title_style = "WarningHeading.TLabel"
    else:
        title_style = "DialogTitle.TLabel"
    ttk.Label(shell, text=title, style=title_style).pack(anchor="w", pady=(0, 8))
    ttk.Label(
        shell,
        text=message,
        style="Surface.TLabel",
        justify="left",
        wraplength=480,
    ).pack(anchor="w", fill="x")

    def close(_event=None):
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    buttons = ttk.Frame(shell, style="Surface.TFrame")
    buttons.pack(fill="x", pady=(16, 0))
    ok = ttk.Button(buttons, text="Понятно", style="Primary.TButton", command=close)
    ok.pack(side="right")
    top.protocol("WM_DELETE_WINDOW", close)
    top.bind("<Escape>", close)
    top.bind("<Return>", close)
    _show_modal(top, ok)
    top.wait_window()


def ask_yes_no(
    parent: tk.Misc,
    title: str,
    message: str,
    *,
    confirm_text: str = "Да",
    cancel_text: str = "Отмена",
    destructive: bool = True,
) -> bool:
    top, shell = _dialog_shell(parent, title)
    ttk.Label(
        shell,
        text=title,
        style="DangerHeading.TLabel" if destructive else "DialogTitle.TLabel",
    ).pack(anchor="w", pady=(0, 8))
    ttk.Label(
        shell,
        text=message,
        style="Surface.TLabel",
        justify="left",
        wraplength=460,
    ).pack(anchor="w", fill="x")
    result = {"value": False}

    def close(value: bool, _event=None):
        result["value"] = value
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    buttons = ttk.Frame(shell, style="Surface.TFrame")
    buttons.pack(fill="x", pady=(16, 0))
    confirm = ttk.Button(
        buttons,
        text=confirm_text,
        style="Danger.TButton" if destructive else "Primary.TButton",
        command=lambda: close(True),
    )
    confirm.pack(side="right")
    cancel = ttk.Button(
        buttons,
        text=cancel_text,
        style="Secondary.TButton",
        command=lambda: close(False),
    )
    cancel.pack(side="right", padx=(0, 8))
    top.protocol("WM_DELETE_WINDOW", lambda: close(False))
    top.bind("<Escape>", lambda _e: close(False))
    if not destructive:
        top.bind("<Return>", lambda _e: close(True))
    _show_modal(top, cancel if destructive else confirm)
    top.wait_window()
    return bool(result["value"])


def ask_string(
    parent: tk.Misc,
    title: str,
    prompt: str,
    *,
    initialvalue: str = "",
    confirm_text: str = "Сохранить",
) -> str | None:
    top, shell = _dialog_shell(parent, title)
    ttk.Label(shell, text=title, style="DialogTitle.TLabel").pack(anchor="w", pady=(0, 8))
    ttk.Label(shell, text=prompt, style="Surface.TLabel", justify="left").pack(
        anchor="w", fill="x", pady=(0, 8)
    )
    value = tk.StringVar(value=initialvalue)
    entry = ttk.Entry(shell, textvariable=value, width=42)
    entry.pack(fill="x")
    result = {"value": None}

    def close(ok: bool, _event=None):
        result["value"] = value.get() if ok else None
        try:
            top.grab_release()
        except tk.TclError:
            pass
        top.destroy()

    buttons = ttk.Frame(shell, style="Surface.TFrame")
    buttons.pack(fill="x", pady=(16, 0))
    ok_btn = ttk.Button(
        buttons,
        text=confirm_text,
        style="Primary.TButton",
        command=lambda: close(True),
    )
    ok_btn.pack(side="right")
    cancel = ttk.Button(
        buttons,
        text="Отмена",
        style="Secondary.TButton",
        command=lambda: close(False),
    )
    cancel.pack(side="right", padx=(0, 8))
    top.protocol("WM_DELETE_WINDOW", lambda: close(False))
    top.bind("<Escape>", lambda _e: close(False))
    top.bind("<Return>", lambda _e: close(True))
    _show_modal(top, entry)
    entry.selection_range(0, tk.END)
    entry.icursor(tk.END)
    top.wait_window()
    return result["value"]
