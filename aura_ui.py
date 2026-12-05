"""aura_ui.py - Black Neural workspace (same look as before, rebuilt to be lighter and thread-safe).

Changes vs the old UI: worker threads never touch Tk (they post to a queue the UI polls), the orb is
animated by moving existing canvas items instead of delete-and-redraw, replies stream into the chat as
they are generated, and the placeholder buttons became real controls.
"""
import math
import queue
import re
import tkinter as tk
from tkinter import scrolledtext

import aura_config as cfg

BG, PANEL, SIDEBAR = "#000000", "#080808", "#050505"
ACCENT, ACCENT_HOVER = "#9B5CFF", "#B27BFF"
WHITE, GREY, GREEN, RED, AMBER, CYAN = "#F5F2FF", "#77717F", "#47F5B2", "#FF456A", "#FFC857", "#5CE1FF"
BORDER, SOFT = "#202026", "#170D24"
STATE_COLORS = {"ready": ACCENT, "listening": GREEN, "thinking": AMBER, "speaking": CYAN,
                "writing": AMBER, "starting": GREY, "error": RED}


class AuraUI:
    def __init__(self, engine_factory, background=False):
        self.q = queue.Queue()
        self.root = tk.Tk()
        if background:
            self.root.withdraw()                      # never flash a window at login
        self.root.title(cfg.OWN_TITLE)
        self.root.geometry("1180x780")
        self.root.minsize(900, 620)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.tray = None
        self.state, self.phase = "starting", 0.0
        self._streaming = False
        self._history, self._hidx = [], -1
        self._build()
        self.engine = engine_factory(self.q.put)
        self.root.bind("<Escape>", lambda e: self.engine.stop_all())
        self.root.after(30, self._poll)
        self.root.after(40, self._animate)
        import startup
        startup.show_cb = lambda: self.q.put(("ui", "show"))
        self._start_tray()
        if background and not self.tray:
            self.root.iconify()                       # no tray library: stay minimised in the taskbar
        self.engine.start()

    # ------------------------------------------------------------ layout
    def _btn(self, parent, text, cmd, **kw):
        base = dict(bg=SIDEBAR, fg="#B6AFBF", activebackground=SOFT, activeforeground=WHITE, relief="flat", bd=0,
                    cursor="hand2", anchor="w", padx=15, pady=10, font=("Segoe UI", 10))
        base.update(kw)
        return tk.Button(parent, text=text, command=cmd, **base)

    def _build(self):
        r = self.root
        r.grid_rowconfigure(0, weight=1)
        r.grid_columnconfigure(1, weight=1)
        sb = tk.Frame(r, bg=SIDEBAR, width=226, highlightbackground="#17131C", highlightthickness=1)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)
        tk.Label(sb, text="AURA", font=("Segoe UI", 22, "bold"), fg=WHITE, bg=SIDEBAR).pack(anchor="w", padx=22, pady=(24, 0))
        tk.Label(sb, text="NEURAL DESKTOP INTELLIGENCE", font=("Segoe UI", 7, "bold"), fg=GREY, bg=SIDEBAR).pack(anchor="w", padx=22, pady=(4, 20))
        self._btn(sb, "+   New session", self._new, bg=ACCENT, fg="#FFFFFF", activebackground=ACCENT_HOVER,
                  font=("Segoe UI", 10, "bold"), anchor="center").pack(fill="x", padx=15, pady=(0, 18))
        self.b_mode = self._btn(sb, "", self._toggle_mode)
        self.b_mode.pack(fill="x", padx=11, pady=2)
        self.b_gest = self._btn(sb, "", self._toggle_gest)
        self.b_gest.pack(fill="x", padx=11, pady=2)
        self.b_voice = self._btn(sb, "", self._toggle_voice)
        self.b_voice.pack(fill="x", padx=11, pady=2)
        self._btn(sb, "■   Stop speaking  (Esc)", lambda: self.engine.stop_all()).pack(fill="x", padx=11, pady=2)
        self._gest_on, self._voice_on = False, True
        self._refresh_buttons("wake")
        foot = tk.Frame(sb, bg=SIDEBAR)
        foot.pack(side="bottom", fill="x", padx=18, pady=18)
        tk.Label(foot, text="●  LOCAL CORE  /  OLLAMA", font=("Segoe UI", 8, "bold"), fg=GREEN, bg=SIDEBAR).pack(anchor="w")
        self.lat = tk.Label(foot, text="latency: --", font=("Segoe UI", 8), fg=GREY, bg=SIDEBAR)
        self.lat.pack(anchor="w", pady=(5, 0))

        main = tk.Frame(r, bg=BG)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_rowconfigure(1, weight=1)
        main.grid_columnconfigure(0, weight=1)
        head = tk.Frame(main, bg=BG)
        head.grid(row=0, column=0, sticky="ew", padx=28, pady=(14, 6))
        self.orb = tk.Canvas(head, width=96, height=96, bg=BG, highlightthickness=0)
        self.orb.pack(side="left")
        self._rings = [self.orb.create_oval(0, 0, 1, 1, outline="#351C4B", width=1) for _ in range(3)]
        self._glow = self.orb.create_oval(0, 0, 1, 1, fill="#31134A", outline=ACCENT)
        self._core = self.orb.create_oval(0, 0, 1, 1, fill="#D8B8FF", outline="")
        self._nodes = [self.orb.create_oval(0, 0, 1, 1, fill=ACCENT, outline="") for _ in range(3)]
        tx = tk.Frame(head, bg=BG)
        tx.pack(side="left", padx=16)
        tk.Label(tx, text="NEURAL WORKSPACE", font=("Segoe UI", 9, "bold"), fg=WHITE, bg=BG).pack(anchor="w")
        tk.Label(tx, text="Your AI. Your machine. Your rules.", font=("Segoe UI", 10), fg=ACCENT, bg=BG).pack(anchor="w")
        self.status = tk.Label(head, text="starting", font=("Segoe UI", 10, "bold"), fg=GREY, bg=BG)
        self.status.pack(side="right")

        box = tk.Frame(main, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        box.grid(row=1, column=0, sticky="nsew", padx=28, pady=(0, 12))
        box.grid_rowconfigure(0, weight=1)
        box.grid_columnconfigure(0, weight=1)
        self.chat = scrolledtext.ScrolledText(box, wrap=tk.WORD, font=("Segoe UI", 10), bg=PANEL, fg=WHITE, relief="flat",
                                              borderwidth=0, padx=20, pady=16, spacing1=3, spacing3=8,
                                              selectbackground="#352048", state="disabled")
        self.chat.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.chat.tag_config("aura", foreground=ACCENT, font=("Segoe UI", 10, "bold"))
        self.chat.tag_config("you", foreground=GREEN, font=("Segoe UI", 10, "bold"))
        self.chat.tag_config("system", foreground=GREY, font=("Segoe UI", 9, "italic"))
        self.chat.tag_config("bold", font=("Segoe UI", 10, "bold"), foreground="#FFFFFF")
        self.chat.tag_config("italic", font=("Segoe UI", 10, "italic"))
        self.chat.tag_config("icode", font=("Consolas", 10), background="#1B1230", foreground="#E3CFFF")
        self.chat.tag_config("code", font=("Consolas", 10), background="#0F0A18", foreground="#D9E4FF", lmargin1=18, lmargin2=18,
                             spacing1=0, spacing3=0)
        self.chat.tag_config("h1", font=("Segoe UI", 15, "bold"), foreground="#FFFFFF", spacing1=8, spacing3=4)
        self.chat.tag_config("h2", font=("Segoe UI", 12, "bold"), foreground=ACCENT_HOVER, spacing1=6, spacing3=3)
        self.chat.tag_config("h3", font=("Segoe UI", 11, "bold"), foreground=WHITE, spacing1=4, spacing3=2)
        self.chat.tag_config("bullet", lmargin1=16, lmargin2=34, spacing3=2)
        self.chat.tag_config("quote", foreground="#B9B1C6", font=("Segoe UI", 10, "italic"), lmargin1=16, lmargin2=16)

        comp = tk.Frame(main, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        comp.grid(row=2, column=0, sticky="ew", padx=28, pady=(0, 18))
        comp.grid_columnconfigure(0, weight=1)
        self.entry = tk.Entry(comp, font=("Segoe UI", 11), bg=PANEL, fg=WHITE, insertbackground=ACCENT, relief="flat", bd=0)
        self.entry.grid(row=0, column=0, sticky="ew", padx=(16, 8), pady=14, ipady=4)
        self.entry.bind("<Return>", lambda e: self._send())
        self.entry.bind("<Up>", self._hist)
        self.entry.bind("<Down>", self._hist)
        tk.Button(comp, text="Send  ↑", command=self._send, font=("Segoe UI", 9, "bold"), bg=ACCENT, fg="#FFFFFF",
                  activebackground=ACCENT_HOVER, relief="flat", bd=0, padx=17, pady=9, cursor="hand2").grid(row=0, column=1, padx=(0, 10))
        self.entry.focus_set()

    # ------------------------------------------------------------ controls
    def _refresh_buttons(self, mode):
        self.b_mode.config(text="◉   Listening: " + {"casual": "Casual", "lockin": "Lock-in"}.get(mode, "Wake word"))
        self.b_gest.config(text="✋   Gestures: " + ("On" if self._gest_on else "Off"))
        self.b_voice.config(text="♪   Voice replies: " + ("On" if self._voice_on else "Off"))

    def _toggle_mode(self):
        self.engine.set_mode({"casual": "lockin", "lockin": "casual"}.get(self.engine.mode, "casual"))

    def _toggle_gest(self):
        self.engine.set_gestures(not self._gest_on)

    def _toggle_voice(self):
        self._voice_on = not self._voice_on
        self.engine.set_voice(self._voice_on)
        self._refresh_buttons(self.engine.mode)

    def _new(self):
        self._set_chat(lambda: self.chat.delete("1.0", tk.END))
        self.engine.new_session()

    def _send(self):
        text = self.entry.get().strip()
        if not text:
            return
        self._history.append(text)
        self._hidx = -1
        self.entry.delete(0, tk.END)
        self.engine.submit_text(text)

    def _hist(self, e):
        if not self._history:
            return "break"
        self._hidx = min(self._hidx + 1, len(self._history) - 1) if e.keysym == "Up" else self._hidx - 1
        self.entry.delete(0, tk.END)
        if self._hidx >= 0:
            self.entry.insert(0, self._history[-1 - self._hidx])
        else:
            self._hidx = -1
        return "break"

    # ------------------------------------------------------------ background / tray
    def _start_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((4, 4, 60, 60), fill=(155, 92, 255, 255))
            d.ellipse((22, 22, 42, 42), fill=(245, 242, 255, 255))
            menu = pystray.Menu(pystray.MenuItem("Show AURA", lambda: self.q.put(("ui", "show")), default=True),
                                pystray.MenuItem("Quit AURA", lambda: self.q.put(("quit",))))
            self.tray = pystray.Icon("AURA", img, "AURA - listening", menu)
            self.tray.run_detached()
        except Exception as e:
            print("Tray unavailable (pip install pystray):", repr(e))
            self.tray = None

    def hide(self):
        """Closing the window keeps AURA running: to the tray if available, otherwise minimised."""
        if self.tray:
            self.root.withdraw()
        else:
            self.root.iconify()

    def show(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(250, lambda: self.root.attributes("-topmost", False))
        self.entry.focus_set()

    def quit(self):
        try:
            if self.tray:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.engine.shutdown()
        finally:
            self.root.destroy()

    # ------------------------------------------------------------ chat helpers (UI thread only)
    def _set_chat(self, fn):
        self.chat.config(state="normal")
        fn()
        self.chat.see(tk.END)
        self.chat.config(state="disabled")

    _INLINE = re.compile(r"(\*\*[^*\n]+\*\*|`[^`\n]+`|(?<![\w*])\*[^*\s][^*\n]*\*(?![\w*]))")

    def _inline(self, text, base=()):
        pos = 0
        for m in self._INLINE.finditer(text):
            if m.start() > pos:
                self.chat.insert(tk.END, text[pos:m.start()], base)
            tok = m.group(0)
            if tok.startswith("**"):
                self.chat.insert(tk.END, tok[2:-2], base + ("bold",))
            elif tok.startswith("`"):
                self.chat.insert(tk.END, tok[1:-1], base + ("icode",))
            else:
                self.chat.insert(tk.END, tok[1:-1], base + ("italic",))
            pos = m.end()
        if pos < len(text):
            self.chat.insert(tk.END, text[pos:], base)

    def _insert_md(self, text):
        """Render Markdown (headings, bullets, numbered lists, **bold**, *italic*, `code`, ``` blocks) like ChatGPT/Claude."""
        in_code = False
        lines = text.split("\n")
        for i, line in enumerate(lines):
            nl = "\n" if i < len(lines) - 1 else ""
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                self.chat.insert(tk.END, "  " + line + "\n", "code")
                continue
            m = re.match(r"^(#{1,3})\s+(.*)", line)
            if m:
                self._inline(m.group(2), ("h%d" % len(m.group(1)),))
                self.chat.insert(tk.END, nl)
                continue
            m = re.match(r"^\s*[-*\u2022]\s+(.*)", line)
            if m:
                self.chat.insert(tk.END, "\u2022  ", "bullet")
                self._inline(m.group(1), ("bullet",))
                self.chat.insert(tk.END, nl)
                continue
            m = re.match(r"^\s*(\d+[.)])\s+(.*)", line)
            if m:
                self.chat.insert(tk.END, m.group(1) + "  ", ("bullet", "bold"))
                self._inline(m.group(2), ("bullet",))
                self.chat.insert(tk.END, nl)
                continue
            m = re.match(r"^>\s?(.*)", line)
            if m:
                self._inline(m.group(1), ("quote",))
                self.chat.insert(tk.END, nl)
                continue
            self._inline(line)
            self.chat.insert(tk.END, nl)

    def _write(self, role, text):
        label = {"you": "YOU", "aura": "AURA", "system": "SYSTEM"}[role]

        def go():
            self.chat.insert(tk.END, label + ": ", role)
            if role == "aura":
                self._insert_md(text)
                self.chat.insert(tk.END, "\n\n")
            else:
                self.chat.insert(tk.END, text + "\n\n")
        self._set_chat(go)

    # ------------------------------------------------------------ event pump
    def _poll(self):
        try:
            for _ in range(60):
                ev = self.q.get_nowait()
                k = ev[0]
                if k == "log":
                    self._write(ev[1], ev[2])
                elif k == "status":
                    self._set_state(ev[1])
                elif k == "stream_start":
                    self._streaming = False
                    self._stream_open = True
                elif k == "stream":
                    if not self._streaming:
                        self._streaming = True
                        def _start():
                            self.chat.insert(tk.END, "AURA: ", "aura")
                            self.chat.mark_set("mdstart", "end-1c")
                            self.chat.mark_gravity("mdstart", "left")
                        self._set_chat(_start)
                    self._set_chat(lambda t=ev[1]: self.chat.insert(tk.END, t))
                elif k == "stream_end":
                    if self._streaming:
                        def _finish():
                            raw = self.chat.get("mdstart", "end-1c").strip("\n")
                            self.chat.delete("mdstart", "end-1c")
                            self._insert_md(raw)
                            self.chat.insert(tk.END, "\n\n")
                        self._set_chat(_finish)
                    self._streaming = False
                elif k == "latency":
                    self.lat.config(text="latency: %d ms (%s)" % (ev[1], ev[2]))
                elif k == "mode":
                    self._refresh_buttons(ev[1])
                elif k == "gestures":
                    self._gest_on = ev[1]
                    self._refresh_buttons(self.engine.mode)
                elif k == "ui":
                    self.show() if ev[1] == "show" else self.hide()
                elif k == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        self.root.after(30, self._poll)

    def _set_state(self, s):
        self.state = s
        self.status.config(text=s, fg=STATE_COLORS.get(s, ACCENT))

    # ------------------------------------------------------------ orb (moves items, never redraws)
    def _animate(self):
        speed = {"thinking": 0.22, "speaking": 0.16, "listening": 0.10, "writing": 0.2}.get(self.state, 0.05)
        self.phase += speed
        ph, cx = self.phase, 48
        color = STATE_COLORS.get(self.state, ACCENT)
        pulse = (math.sin(ph) + 1) / 2
        for i, ring in enumerate(self._rings):
            r = (18, 25, 32)[i] + 2 * math.sin(ph + i * 0.8)
            self.orb.coords(ring, cx - r, cx - r, cx + r, cx + r)
            self.orb.itemconfig(ring, outline=color if i == 0 else "#351C4B")
        g = 9 + 3 * pulse
        self.orb.coords(self._glow, cx - g, cx - g, cx + g, cx + g)
        self.orb.itemconfig(self._glow, outline=color)
        self.orb.coords(self._core, cx - 6, cx - 6, cx + 6, cx + 6)
        for i, n in enumerate(self._nodes):
            a = ph * 1.4 + i * 2.094
            x, y = cx + math.cos(a) * 36, cx + math.sin(a) * 36
            rr = 3 if i else 4
            self.orb.coords(n, x - rr, y - rr, x + rr, y + rr)
            self.orb.itemconfig(n, fill=color)
        self.root.after(45, self._animate)

    def run(self):
        self.root.mainloop()
