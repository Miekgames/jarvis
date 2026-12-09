"""The "JARVIS is in control" banner: a tiny always-on-top window, run as its own process.

Started by banner.py when JARVIS takes the mouse and keyboard, killed when it
lets go. It reads lines on stdin: "text <message>" changes what it says,
"state acting|paused" changes its colour, "quit" closes it.

It can't be clicked (clicks pass through to whatever is under it), never takes
focus, and is excluded from screen capture, so JARVIS's own screenshots of the
desktop -- and its vision -- never see it.
"""
import ctypes
import sys
import threading
import tkinter as tk

COLOURS = {"acting": ("#0b2a3a", "#7fdcff"), "paused": ("#3a2a0b", "#ffd27f")}


def main() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.92)
    text = tk.StringVar(value=sys.argv[1] if len(sys.argv) > 1 else "JARVIS is in control")
    label = tk.Label(root, textvariable=text, font=("Segoe UI", 12, "bold"), padx=18, pady=8,
                     bg=COLOURS["acting"][0], fg=COLOURS["acting"][1])
    label.pack()

    def place() -> None:
        root.update_idletasks()
        width = root.winfo_reqwidth()
        root.geometry(f"+{(root.winfo_screenwidth() - width) // 2}+8")

    def apply_styles() -> None:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        GWL_EXSTYLE = -20
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        # layered | transparent (click-through) | toolwindow (no taskbar) | noactivate
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
        try:
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11)       # WDA_EXCLUDEFROMCAPTURE
        except Exception:
            pass

    def listen() -> None:
        for line in sys.stdin:
            line = line.rstrip("\n")
            if line == "quit":
                root.after(0, root.destroy)
                return
            if line.startswith("text "):
                message = line[5:]
                root.after(0, lambda m=message: (text.set(m), place()))
            elif line.startswith("state "):
                bg, fg = COLOURS.get(line[6:].strip(), COLOURS["acting"])
                root.after(0, lambda b=bg, f=fg: label.configure(bg=b, fg=f))
        root.after(0, root.destroy)              # JARVIS went away: so does the banner

    place()
    root.after(50, apply_styles)
    threading.Thread(target=listen, daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
