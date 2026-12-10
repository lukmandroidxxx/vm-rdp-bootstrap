# -*- coding: utf-8 -*-
"""VM Tools Suite - VMware Workstation.
All-in-one desktop GUI: Power Manager + Clone Manager + Guest Checks.\n"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import queue
import re
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_TITLE = "VM Tools Suite - VMware Workstation"
ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")
MANIFEST_PATH = os.path.join(ROOT, "clones-manifest.csv")
DEFAULT_CONFIG = {
    "vmrun_path": "",
    "vmware_path": "",
    "master_vmx": "",
    "clone_root": os.path.join(ROOT, "Clone-VMs"),
    "name_mode": "auto",  # auto|file
    "name_prefix": "Clone",
    "clone_count": 1,
    "name_start_number": 1,
    "names_file": os.path.join(ROOT, "names.txt"),
    "clone_type": "linked",  # linked|full
    "start_after_clone": False,
    "nogui": True,
    "open_in_workstation": False,
    # power/start features
    "excluded_vmx": [],
    "extra_vmx": [],
    "scan_dirs": [],
    # guest app check (EarnApp/Proxifier)
    "guest_check_enabled": False,
    "guest_user": "",
    "guest_pass": "",
    "proxifier_proc": "Proxifier.exe",
    "proxifier_path": "",
    "earnapp_proc": "earnapp.exe",
    "earnapp_path": "",
    "guest_wait_sec": 45,
    "guest_poll_sec": 5,
    "guest_poll_tries": 24,
    # clone network fix (avoid copied/moved MAC popup + stale network identity)
    "fix_clone_mac_on_clone": True,
    # auto install EarnApp after clone (installer already on guest desktop)
    "auto_install_earnapp_after_clone": False,
    "earnapp_installer_name": "earnapp-setup-latetest.exe",
    "earnapp_installer_args": "",
    # staggered VM start to avoid system overload
    "start_vm_delay_sec": 20,
    "start_vm_wait_guest_ready": True,
    "start_vm_ready_timeout_sec": 180,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k in DEFAULT_CONFIG:
                    if k in data:
                        cfg[k] = data[k]
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")


def find_vmrun(cfg: dict) -> str:
    candidates = [
        cfg.get("vmrun_path", ""),
        r"C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe",
        r"C:\Program Files\VMware\VMware Workstation\vmrun.exe",
        r"C:\Program Files (x86)\VMware\VMware Player\vmrun.exe",
    ]
    for p in candidates:
        p = str(p or "").strip().strip('"')
        if p and os.path.isfile(p):
            return p
    return ""


def find_vmware(cfg: dict) -> str:
    candidates = [
        cfg.get("vmware_path", ""),
        r"C:\Program Files (x86)\VMware\VMware Workstation\vmware.exe",
        r"C:\Program Files\VMware\VMware Workstation\vmware.exe",
        r"C:\Program Files (x86)\VMware\VMware Player\vmplayer.exe",
    ]
    for p in candidates:
        p = str(p or "").strip().strip('"')
        if p and os.path.isfile(p):
            return p
    return ""


def norm_path(p: str) -> str:
    return os.path.normcase(os.path.normpath(str(p or "").strip().strip('"')))


def vm_name(vmx: str) -> str:
    base = os.path.splitext(os.path.basename(vmx))[0].strip()
    return base or vmx


def load_names_file(path: str) -> list[str]:
    names = []
    if not path or not os.path.isfile(path):
        return names
    with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
        for line in f:
            n = line.strip()
            if not n or n.startswith("#"):
                continue
            for ch in '<>:"/\\|?*':
                n = n.replace(ch, "_")
            names.append(n)
    seen = set()
    out = []
    for n in names:
        k = n.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(n)
    return out


def ensure_manifest() -> None:
    if os.path.exists(MANIFEST_PATH):
        return
    with open(MANIFEST_PATH, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["created_at", "master_vmx", "clone_name", "clone_vmx", "clone_type", "status"])


def append_manifest(row: list) -> None:
    ensure_manifest()
    with open(MANIFEST_PATH, "a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(row)


def _read_vmx_lines(vmx_path: str) -> list[str]:
    try:
        with open(vmx_path, "r", encoding="utf-8-sig", errors="ignore") as f:
            return f.read().splitlines()
    except Exception:
        with open(vmx_path, "r", encoding="latin-1", errors="ignore") as f:
            return f.read().splitlines()


def _write_vmx_lines(vmx_path: str, lines: list[str]) -> None:
    tmp = vmx_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, vmx_path)


def patch_vmx_for_cloned_vm(vmx_path: str, *, force_new_uuid: bool = True, regenerate_mac: bool = True) -> dict:
    """Patch a cloned VMX to avoid moved/copied UUID popup and stale-MAC network issues.

    - uuid.action = "create" => VMware creates a fresh UUID on next boot (no popup)
    - remove static/generated MAC fields and keep addressType=generated => fresh NIC identity
    Returns summary dict.
    """
    if not vmx_path or not os.path.isfile(vmx_path):
        raise FileNotFoundError(f"VMX tidak ditemukan: {vmx_path}")
    lines = _read_vmx_lines(vmx_path)
    out: list[str] = []
    removed_keys: list[str] = []
    seen_keys: set[str] = set()

    def key_of(line: str) -> str:
        m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*=", line)
        return (m.group(1).lower() if m else "")

    # Keys to drop so VMware regenerates them cleanly.
    drop_exact = {"uuid.bios", "uuid.location", "vc.uuid", "vm.genid", "vm.genidx"}
    drop_mac_patterns = [
        r"^ethernet\d+\.generatedaddress$",
        r"^ethernet\d+\.generatedaddressoffset$",
        r"^ethernet\d+\.address$",
        r"^ethernet\d+\.checkedmacaddress$",
    ]

    for line in lines:
        k = key_of(line)
        if not k:
            out.append(line)
            continue
        if force_new_uuid and k in drop_exact:
            removed_keys.append(k)
            continue
        if regenerate_mac and any(re.match(p, k) for p in drop_mac_patterns):
            removed_keys.append(k)
            continue
        # de-duplicate identical keys (keep last occurrence later by replacing)
        if k in {"uuid.action"}:
            removed_keys.append(k)
            continue
        out.append(line)

    # Ensure ethernet adapters that exist use generated type.
    eth_indices: list[str] = []
    for line in out:
        m = re.match(r"^\s*(ethernet(\d+))\.present\s*=\s*\"?(true|1)\"?", line, flags=re.IGNORECASE)
        if m:
            eth_indices.append(m.group(2))
    # also detect any ethernetN.* lines
    for line in out:
        m = re.match(r"^\s*ethernet(\d+)\.", line, flags=re.IGNORECASE)
        if m and m.group(1) not in eth_indices:
            eth_indices.append(m.group(1))
    eth_indices = sorted(set(eth_indices), key=lambda x: int(x))

    # Rebuild with enforced settings
    filtered: list[str] = []
    for line in out:
        k = key_of(line)
        if regenerate_mac and re.match(r"^ethernet\d+\.addresstype$", k):
            continue
        filtered.append(line)
    out = filtered

    if force_new_uuid:
        out.append('uuid.action = "create"')
    for idx in eth_indices:
        if regenerate_mac:
            out.append(f'ethernet{idx}.addressType = "generated"')

    # Remove excessive blank lines
    compact: list[str] = []
    blank = 0
    for line in out:
        if line.strip() == "":
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        compact.append(line)

    _write_vmx_lines(vmx_path, compact)
    return {
        "vmx": vmx_path,
        "removed": sorted(set(removed_keys)),
        "nics": eth_indices,
        "uuid_action_create": force_new_uuid,
        "regenerated_mac": regenerate_mac,
    }


def parse_inventory_vmls() -> list[str]:
    paths = []
    appdata = os.environ.get("APPDATA", "")
    inv = os.path.join(appdata, "VMware", "inventory.vmls")
    if not os.path.isfile(inv):
        return paths
    try:
        raw = open(inv, "r", encoding="utf-8", errors="ignore").read()
    except Exception:
        return paths
    for m in re.finditer(r'\.config\s*=\s*"([^"]+\.vmx)"', raw, flags=re.IGNORECASE):
        p = m.group(1).replace("\\\\", "\\")
        if os.path.isfile(p):
            paths.append(p)
    return paths


def parse_manifest_vmx() -> list[str]:
    out = []
    if not os.path.isfile(MANIFEST_PATH):
        return out
    try:
        with open(MANIFEST_PATH, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                p = str(row.get("clone_vmx", "")).strip().strip('"')
                if p and os.path.isfile(p):
                    out.append(p)
    except Exception:
        pass
    return out


class ScrollableFrame(ttk.Frame):
    """Vertical-scroll container so content stays usable on small displays."""
    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent, *args, **kwargs)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg="#0f172a")
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner_id = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")
        self.inner.bind("<Configure>", self._on_frame_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        # mouse wheel (Windows)
        self._bind_mousewheel(self.canvas)
        self._bind_mousewheel(self.inner)

    def _bind_mousewheel(self, widget):
        widget.bind("<Enter>", lambda e: self._activate_wheel(), add="+")
        widget.bind("<Leave>", lambda e: self._deactivate_wheel(), add="+")

    def _activate_wheel(self):
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _deactivate_wheel(self):
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass

    def _on_mousewheel(self, event):
        try:
            delta = int(-1 * (event.delta / 120))
            if delta == 0:
                delta = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(delta, "units")
        except Exception:
            pass

    def _on_frame_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        # make inner frame match canvas width
        try:
            self.canvas.itemconfigure(self.inner_id, width=event.width)
        except Exception:
            pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self._configure_window_size()
        self.cfg = load_config()
        self.log_q: queue.Queue[str] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.power_worker: threading.Thread | None = None
        self.vms: list[dict] = []  # {vmx,name,status,excluded}
        self._build_ui()
        self._load_cfg_to_ui()
        self.refresh_manifest()
        self.refresh_vms()
        self.after(120, self._drain_log)

    def _configure_window_size(self):
        # Adapt to any display resolution and center the window.
        sw = max(800, int(self.winfo_screenwidth()))
        sh = max(600, int(self.winfo_screenheight()))
        w = min(1240, max(960, int(sw * 0.86)))
        h = min(900, max(680, int(sh * 0.86)))
        # leave room for taskbar
        h = min(h, sh - 60)
        w = min(w, sw - 20)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 10)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.minsize(min(920, w), min(620, h))

    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        bg = "#0f172a"
        panel = "#111827"
        card = "#1f2937"
        text = "#e5e7eb"
        muted = "#94a3b8"
        accent = "#22c55e"
        accent2 = "#3b82f6"
        warn = "#f59e0b"
        self.colors = {"bg": bg, "panel": panel, "card": card, "text": text, "muted": muted, "accent": accent, "accent2": accent2, "warn": warn}
        self.configure(bg=bg)
        style.configure(".", font=("Segoe UI", 10))
        style.configure("TFrame", background=bg)
        style.configure("Panel.TFrame", background=panel)
        style.configure("Card.TFrame", background=card)
        style.configure("TLabel", background=bg, foreground=text)
        style.configure("Muted.TLabel", background=bg, foreground=muted)
        style.configure("Card.TLabel", background=card, foreground=text)
        style.configure("Header.TLabel", background=bg, foreground=text, font=("Segoe UI", 20, "bold"))
        style.configure("Sub.TLabel", background=bg, foreground=muted, font=("Segoe UI", 10))
        style.configure("TLabelframe", background=bg, foreground=text)
        style.configure("TLabelframe.Label", background=bg, foreground="#93c5fd", font=("Segoe UI", 10, "bold"))
        style.configure("TNotebook", background=bg, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(14, 8), font=("Segoe UI", 10, "bold"))
        style.map("TNotebook.Tab", background=[("selected", card), ("!selected", panel)], foreground=[("selected", "#ffffff"), ("!selected", muted)])
        style.configure("TButton", padding=(10, 6), font=("Segoe UI", 10, "bold"))
        style.configure("Accent.TButton", foreground="#052e16", background=accent)
        style.map("Accent.TButton", background=[("active", "#16a34a"), ("!active", accent)])
        style.configure("Blue.TButton", foreground="#eff6ff", background=accent2)
        style.map("Blue.TButton", background=[("active", "#2563eb"), ("!active", accent2)])
        style.configure("Warn.TButton", foreground="#111827", background=warn)
        style.map("Warn.TButton", background=[("active", "#d97706"), ("!active", warn)])
        style.configure("Treeview", background="#0b1220", fieldbackground="#0b1220", foreground=text, rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", background="#1e293b", foreground="#e2e8f0", font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#334155")], foreground=[("selected", "#ffffff")])
        style.configure("TCheckbutton", background=bg, foreground=text)
        style.configure("TRadiobutton", background=bg, foreground=text)

    def _build_ui(self):
        self._setup_style()
        # Scrollable root so nothing gets cut off on small resolutions.
        self._scroll = ScrollableFrame(self)
        self._scroll.pack(fill="both", expand=True)
        root = self._scroll.inner
        root.columnconfigure(0, weight=1)

        top = ttk.Frame(root)
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        top.columnconfigure(0, weight=1)
        header_row = ttk.Frame(top)
        header_row.grid(row=0, column=0, sticky="ew")
        header_row.columnconfigure(0, weight=1)
        ttk.Label(header_row, text="VM Tools Suite", style="Header.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header_row, text="Power + Clone + Guest Check VMware Workstation", style="Sub.TLabel").grid(row=1, column=0, sticky="w")

        cards = ttk.Frame(top)
        cards.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        for i in range(3):
            cards.columnconfigure(i, weight=1, uniform="cards")
        for i, (t, d, c) in enumerate([
            ("Power", "Start/stop VM, exclude, status running", self.colors["accent"]),
            ("Clone", "Clone linked/full + fix network clone", self.colors["accent2"]),
            ("Deploy/UUID", "Deploy Proxifier+EarnApp, baca UUID resmi", self.colors["warn"]),
        ]):
            f = tk.Frame(cards, bg=self.colors["card"], highlightbackground=c, highlightthickness=1)
            f.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            tk.Label(f, text=t, bg=self.colors["card"], fg=c, font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=10, pady=(6, 0))
            tk.Label(f, text=d, bg=self.colors["card"], fg="#cbd5e1", font=("Segoe UI", 9), wraplength=260, justify="left").pack(anchor="w", padx=10, pady=(0, 6))

        self.nb = ttk.Notebook(root)
        self.nb.grid(row=1, column=0, sticky="nsew", padx=10, pady=4)
        root.rowconfigure(1, weight=1)
        self.clone_tab = ttk.Frame(self.nb)
        self.power_tab = ttk.Frame(self.nb)
        self.deploy_tab = ttk.Frame(self.nb)
        self.nb.add(self.clone_tab, text="Clone Manager")
        self.nb.add(self.power_tab, text="Power / Start VMs")
        self.nb.add(self.deploy_tab, text="Deploy / UUID")

        self._build_clone_tab()
        self._build_power_tab()
        self._build_deploy_tab()

        logf = ttk.LabelFrame(root, text="Log")
        logf.grid(row=2, column=0, sticky="ew", padx=10, pady=(4, 10))
        logf.rowconfigure(0, weight=1)
        logf.columnconfigure(0, weight=1)
        self.log_text = tk.Text(logf, height=7, wrap="word", bg="#020617", fg="#d1fae5", insertbackground="#e5e7eb", relief="flat", padx=8, pady=6)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        ly = ttk.Scrollbar(logf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=ly.set)
        ly.grid(row=0, column=1, sticky="ns")

    def log(self, msg: str):
        ts = dt.datetime.now().strftime("%H:%M:%S")
        self.log_q.put(f"[{ts}] {msg}\n")

    def _drain_log(self):
        try:
            while True:
                msg = self.log_q.get_nowait()
                self.log_text.insert("end", msg)
                self.log_text.see("end")
        except queue.Empty:
            pass
        self.after(120, self._drain_log)

    # ---------------- Clone tab ----------------
    def _build_clone_tab(self):
        pad = {"padx": 8, "pady": 4}
        main = ttk.Frame(self.clone_tab)
        main.pack(fill="both", expand=True, padx=6, pady=6)
        main.columnconfigure(0, weight=0)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        form = ttk.LabelFrame(main, text="Pengaturan Clone")
        form.grid(row=0, column=0, sticky="nsw", padx=(0, 8), pady=4)

        self.vmrun_var = tk.StringVar()
        self.vmware_var = tk.StringVar()
        self.master_var = tk.StringVar()
        self.root_var = tk.StringVar()
        self.name_mode_var = tk.StringVar(value="auto")
        self.prefix_var = tk.StringVar()
        self.count_var = tk.IntVar(value=1)
        self.names_file_var = tk.StringVar()
        self.type_var = tk.StringVar(value="linked")
        self.start_var = tk.BooleanVar(value=False)
        self.nogui_var = tk.BooleanVar(value=True)
        self.open_ws_var = tk.BooleanVar(value=False)

        r = 0
        ttk.Label(form, text="Template VM (.vmx)").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.master_var, width=44).grid(row=r, column=1, sticky="we", **pad)
        ttk.Button(form, text="Browse", command=self.browse_master).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(form, text="Folder Output").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.root_var, width=44).grid(row=r, column=1, sticky="we", **pad)
        ttk.Button(form, text="Browse", command=self.browse_root).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(form, text="vmrun.exe").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.vmrun_var, width=44).grid(row=r, column=1, sticky="we", **pad)
        ttk.Button(form, text="Browse", command=self.browse_vmrun).grid(row=r, column=2, **pad)
        r += 1
        ttk.Label(form, text="vmware.exe (opsional)").grid(row=r, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.vmware_var, width=44).grid(row=r, column=1, sticky="we", **pad)
        ttk.Button(form, text="Browse", command=self.browse_vmware).grid(row=r, column=2, **pad)
        r += 1

        ttk.Label(form, text="Penamaan VM").grid(row=r, column=0, sticky="nw", **pad)
        namef = ttk.Frame(form)
        namef.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        ttk.Radiobutton(namef, text="Otomatis: prefix + nomor", variable=self.name_mode_var, value="auto").pack(anchor="w")
        autof = ttk.Frame(namef)
        autof.pack(anchor="w", fill="x")
        ttk.Label(autof, text="Prefix").pack(side="left")
        ttk.Entry(autof, textvariable=self.prefix_var, width=16).pack(side="left", padx=4)
        ttk.Label(autof, text="Jumlah").pack(side="left")
        ttk.Spinbox(autof, from_=1, to=500, textvariable=self.count_var, width=6).pack(side="left", padx=4)
        ttk.Label(autof, text="Mulai nomor").pack(side="left", padx=(8,0))
        self.start_num_var = tk.IntVar(value=1)
        ttk.Spinbox(autof, from_=1, to=99999, textvariable=self.start_num_var, width=7).pack(side="left", padx=4)
        ttk.Radiobutton(namef, text="Dari file daftar nama (.txt)", variable=self.name_mode_var, value="file").pack(anchor="w", pady=(4, 0))
        filef = ttk.Frame(namef)
        filef.pack(anchor="w", fill="x")
        ttk.Entry(filef, textvariable=self.names_file_var, width=34).pack(side="left")
        ttk.Button(filef, text="Pilih", command=self.browse_names_file).pack(side="left", padx=4)
        r += 1

        ttk.Label(form, text="Tipe Clone").grid(row=r, column=0, sticky="nw", **pad)
        typef = ttk.Frame(form)
        typef.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        ttk.Radiobutton(typef, text="Linked clone - cepat, hemat disk", variable=self.type_var, value="linked").pack(anchor="w")
        ttk.Radiobutton(typef, text="Full clone - independen, lebih besar", variable=self.type_var, value="full").pack(anchor="w")
        r += 1
        ttk.Checkbutton(form, text="Langsung nyalakan setelah clone", variable=self.start_var).grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        ttk.Checkbutton(form, text="Buka clone di VMware Workstation", variable=self.open_ws_var).grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        ttk.Checkbutton(form, text="Start tanpa jendela VM (nogui)", variable=self.nogui_var).grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        self.fix_mac_var = tk.BooleanVar(value=bool(self.cfg.get("fix_clone_mac_on_clone", True)))
        ttk.Checkbutton(form, text="Fix network clone (UUID baru + regenerate MAC) - cegah popup moved/copied & no internet", variable=self.fix_mac_var).grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        self.auto_install_earnapp_var = tk.BooleanVar(value=bool(self.cfg.get("auto_install_earnapp_after_clone", False)))
        ttk.Checkbutton(form, text="Auto install EarnApp setelah clone selesai (installer ada di Desktop guest)", variable=self.auto_install_earnapp_var).grid(row=r, column=1, columnspan=2, sticky="w", **pad)
        r += 1
        earnf = ttk.Frame(form)
        earnf.grid(row=r, column=1, columnspan=2, sticky="we", **pad)
        ttk.Label(earnf, text="Nama file installer").pack(side="left")
        self.earnapp_installer_name_var = tk.StringVar(value=str(self.cfg.get("earnapp_installer_name", "earnapp-setup-latetest.exe")))
        ttk.Entry(earnf, textvariable=self.earnapp_installer_name_var, width=24).pack(side="left", padx=4)
        ttk.Label(earnf, text="Argumen").pack(side="left")
        self.earnapp_installer_args_var = tk.StringVar(value=str(self.cfg.get("earnapp_installer_args", "")))
        ttk.Entry(earnf, textvariable=self.earnapp_installer_args_var, width=18).pack(side="left", padx=4)
        r += 1

        btns = ttk.Frame(form)
        btns.grid(row=r, column=0, columnspan=3, sticky="we", padx=8, pady=10)
        # Wrap-friendly button layout for small displays
        for i, (txt, cmd, st) in enumerate([
            ("SIMULASI", self.simulate_clone, "Blue.TButton"),
            ("CLONE", self.start_clone, "Accent.TButton"),
            ("FIX NETWORK CLONE", self.fix_selected_clone_network, "Blue.TButton"),
            ("HAPUS CLONE", self.remove_selected, "Warn.TButton"),
            ("Simpan Config", self.save_ui_config, "TButton"),
            ("Refresh", self.refresh_manifest, "TButton"),
        ]):
            btns.columnconfigure(i % 3, weight=1)
            ttk.Button(btns, text=txt, command=cmd, style=st).grid(row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)

        right = ttk.LabelFrame(main, text="Manifest / Daftar Clone")
        right.grid(row=0, column=1, sticky="nsew", pady=4)
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1)
        cols = ("created_at", "clone_name", "clone_type", "status", "clone_vmx")
        self.tree = ttk.Treeview(right, columns=cols, show="headings", selectmode="extended")
        for c, w in zip(cols, (150, 160, 80, 100, 420)):
            self.tree.heading(c, text=c)
            self.tree.column(c, width=w, anchor="w")
        y = ttk.Scrollbar(right, orient="vertical", command=self.tree.yview)
        x = ttk.Scrollbar(right, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        y.grid(row=0, column=1, sticky="ns")
        x.grid(row=1, column=0, sticky="ew")

    # ---------------- Power tab ----------------
    def _build_power_tab(self):
        main = ttk.Frame(self.power_tab)
        main.pack(fill="both", expand=True, padx=6, pady=6)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(4, weight=1)

        info = ttk.LabelFrame(main, text="Start Semua VM (kecuali yang dikecualikan)")
        info.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(info, text="Scan: inventory.vmls, clones-manifest.csv, extra VMX, scan folder. Klik kolom Kecualikan untuk toggle YA/kosong.").pack(anchor="w", padx=8, pady=4)

        ctrls = ttk.Frame(main)
        ctrls.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        for i, (txt, cmd) in enumerate([
            ("Refresh / Scan VM", self.refresh_vms),
            ("Tambah VMX", self.add_vmx),
            ("Scan Folder", self.scan_folder),
            ("Kecualikan Semua", lambda: self.set_all_excluded(True)),
            ("Batal Kecualikan Semua", lambda: self.set_all_excluded(False)),
            ("Simpan Config", self.save_ui_config),
        ]):
            ctrls.columnconfigure(i % 3, weight=1)
            ttk.Button(ctrls, text=txt, command=cmd).grid(row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)

        acts = ttk.Frame(main)
        acts.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        for i, (txt, cmd, st) in enumerate([
            ("START SEMUA (kecuali dikecualikan)", self.start_all_except_excluded, "Accent.TButton"),
            ("Start Terpilih", self.start_selected, "Blue.TButton"),
            ("SHUTDOWN SEMUA VM", self.shutdown_all_vms, "Warn.TButton"),
            ("Shutdown Terpilih", self.shutdown_selected_vms, "Warn.TButton"),
            ("Status Running", self.refresh_running_status, "TButton"),
            ("Cek EarnApp/Proxifier Terpilih", self.check_apps_selected, "TButton"),
            ("Backup Semua VM (terdaftar)", self.backup_all_vms, "Blue.TButton"),
            ("Buat Perintah OpenCode", self.create_opencode_command, "TButton"),
        ]):
            acts.columnconfigure(i % 3, weight=1)
            ttk.Button(acts, text=txt, command=cmd, style=st).grid(row=i // 3, column=i % 3, sticky="ew", padx=3, pady=3)

        stagger = ttk.LabelFrame(main, text="Jeda Start VM (anti overload)")
        stagger.grid(row=4, column=0, sticky="ew", pady=(0, 6))
        self.start_delay_var = tk.IntVar(value=int(self.cfg.get("start_vm_delay_sec", 20) or 20))
        self.start_wait_ready_var = tk.BooleanVar(value=bool(self.cfg.get("start_vm_wait_guest_ready", True)))
        self.start_ready_timeout_var = tk.IntVar(value=int(self.cfg.get("start_vm_ready_timeout_sec", 180) or 180))
        ttk.Label(stagger, text="Jeda antar VM (detik)").grid(row=0, column=0, sticky="w", padx=6, pady=4)
        ttk.Spinbox(stagger, from_=0, to=3600, textvariable=self.start_delay_var, width=8).grid(row=0, column=1, sticky="w", padx=4, pady=4)
        ttk.Checkbutton(stagger, text="Tunggu guest siap (Windows/VMware Tools) sebelum VM berikutnya", variable=self.start_wait_ready_var).grid(row=0, column=2, sticky="w", padx=8, pady=4)
        ttk.Label(stagger, text="Timeout tunggu (detik)").grid(row=0, column=3, sticky="w", padx=6, pady=4)
        ttk.Spinbox(stagger, from_=30, to=3600, textvariable=self.start_ready_timeout_var, width=8).grid(row=0, column=4, sticky="w", padx=4, pady=4)
        ttk.Label(stagger, text="Disarankan aktif agar VM berikutnya baru dinyalakan setelah Windows guest siap.", foreground="#666").grid(row=1, column=0, columnspan=5, sticky="w", padx=6, pady=(0,4))

        guestf = ttk.LabelFrame(main, text="Cek Aplikasi Guest (EarnApp setelah Proxifier)")
        guestf.grid(row=5, column=0, sticky="ew", pady=(0, 6))
        self.guest_check_var = tk.BooleanVar(value=bool(self.cfg.get("guest_check_enabled", False)))
        self.guest_user_var = tk.StringVar(value=str(self.cfg.get("guest_user", "")))
        self.guest_pass_var = tk.StringVar(value=str(self.cfg.get("guest_pass", "")))
        self.proxifier_proc_var = tk.StringVar(value=str(self.cfg.get("proxifier_proc", "Proxifier.exe")))
        self.proxifier_path_var = tk.StringVar(value=str(self.cfg.get("proxifier_path", "")))
        self.earnapp_proc_var = tk.StringVar(value=str(self.cfg.get("earnapp_proc", "earnapp.exe")))
        self.earnapp_path_var = tk.StringVar(value=str(self.cfg.get("earnapp_path", "")))
        self.guest_wait_var = tk.IntVar(value=int(self.cfg.get("guest_wait_sec", 45) or 45))
        self.guest_poll_var = tk.IntVar(value=int(self.cfg.get("guest_poll_sec", 5) or 5))
        self.guest_tries_var = tk.IntVar(value=int(self.cfg.get("guest_poll_tries", 24) or 24))

        ttk.Checkbutton(guestf, text="Setelah VM start, cek Proxifier lalu EarnApp di dalam guest (butuh VMware Tools + kredensial guest)", variable=self.guest_check_var).grid(row=0, column=0, columnspan=6, sticky="w", padx=6, pady=3)
        ttk.Label(guestf, text="Guest user").grid(row=1, column=0, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.guest_user_var, width=18).grid(row=1, column=1, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="Guest pass").grid(row=1, column=2, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.guest_pass_var, width=18, show="*").grid(row=1, column=3, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="Tunggu boot (detik)").grid(row=1, column=4, sticky="w", padx=6, pady=2)
        ttk.Spinbox(guestf, from_=5, to=600, textvariable=self.guest_wait_var, width=6).grid(row=1, column=5, sticky="w", padx=2, pady=2)

        ttk.Label(guestf, text="Proxifier proses").grid(row=2, column=0, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.proxifier_proc_var, width=18).grid(row=2, column=1, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="Proxifier path").grid(row=2, column=2, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.proxifier_path_var, width=36).grid(row=2, column=3, columnspan=3, sticky="we", padx=2, pady=2)

        ttk.Label(guestf, text="EarnApp proses").grid(row=3, column=0, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.earnapp_proc_var, width=18).grid(row=3, column=1, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="EarnApp path").grid(row=3, column=2, sticky="w", padx=6, pady=2)
        ttk.Entry(guestf, textvariable=self.earnapp_path_var, width=42).grid(row=3, column=3, columnspan=3, sticky="we", padx=2, pady=2)

        ttk.Label(guestf, text="Poll interval (detik)").grid(row=4, column=0, sticky="w", padx=6, pady=2)
        ttk.Spinbox(guestf, from_=2, to=120, textvariable=self.guest_poll_var, width=6).grid(row=4, column=1, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="Max percobaan").grid(row=4, column=2, sticky="w", padx=6, pady=2)
        ttk.Spinbox(guestf, from_=1, to=200, textvariable=self.guest_tries_var, width=6).grid(row=4, column=3, sticky="w", padx=2, pady=2)
        ttk.Label(guestf, text="Aturan: EarnApp dijalankan hanya setelah Proxifier terdeteksi running.", foreground="#555").grid(row=4, column=4, columnspan=2, sticky="w", padx=6, pady=2)
        guestf.columnconfigure(3, weight=1)

        listf = ttk.LabelFrame(main, text="Daftar VM")
        listf.grid(row=6, column=0, sticky="nsew")
        listf.rowconfigure(0, weight=1)
        listf.columnconfigure(0, weight=1)
        cols = ("exclude", "name", "status", "vmx")
        self.power_tree = ttk.Treeview(listf, columns=cols, show="headings", selectmode="extended")
        self.power_tree.heading("exclude", text="Kecualikan")
        self.power_tree.heading("name", text="Nama VM")
        self.power_tree.heading("status", text="Status")
        self.power_tree.heading("vmx", text="Path VMX")
        self.power_tree.column("exclude", width=90, anchor="center")
        self.power_tree.column("name", width=240, anchor="w")
        self.power_tree.column("status", width=100, anchor="center")
        self.power_tree.column("vmx", width=640, anchor="w")
        y = ttk.Scrollbar(listf, orient="vertical", command=self.power_tree.yview)
        x = ttk.Scrollbar(listf, orient="horizontal", command=self.power_tree.xview)
        self.power_tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        self.power_tree.grid(row=0, column=0, sticky="nsew")
        y.grid(row=0, column=1, sticky="ns")
        x.grid(row=1, column=0, sticky="ew")
        self.power_tree.bind("<Button-1>", self.on_power_tree_click)
        self.power_tree.tag_configure("excluded", foreground="#64748b")
        self.power_tree.tag_configure("running", foreground="#22c55e")
        self.power_tree.tag_configure("stopped", foreground="#cbd5e1")

    # ---------------- Shared/UI helpers ----------------
    def _load_cfg_to_ui(self):
        c = self.cfg
        self.vmrun_var.set(c.get("vmrun_path") or find_vmrun(c))
        self.vmware_var.set(c.get("vmware_path") or find_vmware(c))
        self.master_var.set(c.get("master_vmx", ""))
        self.root_var.set(c.get("clone_root", DEFAULT_CONFIG["clone_root"]))
        self.name_mode_var.set(c.get("name_mode", "auto"))
        self.prefix_var.set(c.get("name_prefix", "Clone"))
        self.count_var.set(int(c.get("clone_count", 1) or 1))
        if hasattr(self, "start_num_var"):
            self.start_num_var.set(int(c.get("name_start_number", 1) or 1))
        self.names_file_var.set(c.get("names_file", os.path.join(ROOT, "names.txt")))
        self.type_var.set(c.get("clone_type", "linked"))
        self.start_var.set(bool(c.get("start_after_clone", False)))
        self.nogui_var.set(bool(c.get("nogui", True)))
        self.open_ws_var.set(bool(c.get("open_in_workstation", False)))
        # guest vars exist after power tab build
        if hasattr(self, "fix_mac_var"):
            self.fix_mac_var.set(bool(c.get("fix_clone_mac_on_clone", True)))
        if hasattr(self, "auto_install_earnapp_var"):
            self.auto_install_earnapp_var.set(bool(c.get("auto_install_earnapp_after_clone", False)))
        if hasattr(self, "earnapp_installer_name_var"):
            self.earnapp_installer_name_var.set(str(c.get("earnapp_installer_name", "EarnApp_Installer.exe")))
        if hasattr(self, "earnapp_installer_args_var"):
            self.earnapp_installer_args_var.set(str(c.get("earnapp_installer_args", "")))
        if hasattr(self, "start_delay_var"):
            self.start_delay_var.set(int(c.get("start_vm_delay_sec", 20) or 20))
            self.start_wait_ready_var.set(bool(c.get("start_vm_wait_guest_ready", True)))
            self.start_ready_timeout_var.set(int(c.get("start_vm_ready_timeout_sec", 180) or 180))
        if hasattr(self, "guest_check_var"):
            self.guest_check_var.set(bool(c.get("guest_check_enabled", False)))
            self.guest_user_var.set(str(c.get("guest_user", "")))
            self.guest_pass_var.set(str(c.get("guest_pass", "")))
            self.proxifier_proc_var.set(str(c.get("proxifier_proc", "Proxifier.exe")))
            self.proxifier_path_var.set(str(c.get("proxifier_path", "")))
            self.earnapp_proc_var.set(str(c.get("earnapp_proc", "earnapp.exe")))
            self.earnapp_path_var.set(str(c.get("earnapp_path", "")))
            self.guest_wait_var.set(int(c.get("guest_wait_sec", 45) or 45))
            self.guest_poll_var.set(int(c.get("guest_poll_sec", 5) or 5))
            self.guest_tries_var.set(int(c.get("guest_poll_tries", 24) or 24))

        # deploy tab vars
        if hasattr(self, "deploy_ppx_var"):
            self.deploy_ppx_var.set(str(c.get("deploy_proxifier_profile_host", "")))
            self.deploy_proxifier_installer_var.set(str(c.get("deploy_proxifier_installer_host", "")))
            self.deploy_proxifier_dest_var.set(str(c.get("deploy_proxifier_dest_dir", r"C:\Program Files\Proxifier")))
            self.deploy_proxifier_args_var.set(str(c.get("deploy_proxifier_silent_args", "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /SP-")))
            self.deploy_earnapp_url_var.set(str(c.get("deploy_earnapp_url", "https://earnapp.com/dashboard/download/win")))
            self.deploy_earnapp_guest_var.set(str(c.get("deploy_earnapp_installer_guest", r"C:\Users\Public\Downloads\earnapp-setup.exe")))
            self.deploy_earnapp_args_var.set(str(c.get("deploy_earnapp_silent_args", "/S")))
            self.deploy_earnapp_autostart_var.set(bool(c.get("deploy_earnapp_autostart", True)))
            self.deploy_export_var.set(str(c.get("deploy_link_export_path", os.path.join(ROOT, "earnapp-links.csv"))))

    def ui_cfg(self) -> dict:
        cfg = dict(self.cfg)
        cfg.update({
            "vmrun_path": self.vmrun_var.get().strip(),
            "vmware_path": self.vmware_var.get().strip(),
            "master_vmx": self.master_var.get().strip(),
            "clone_root": self.root_var.get().strip(),
            "name_mode": self.name_mode_var.get().strip() or "auto",
            "name_prefix": self.prefix_var.get().strip() or "Clone",
            "clone_count": max(1, int(self.count_var.get() or 1)),
            "names_file": self.names_file_var.get().strip(),
            "clone_type": self.type_var.get().strip() or "linked",
            "start_after_clone": bool(self.start_var.get()),
            "nogui": bool(self.nogui_var.get()),
            "open_in_workstation": bool(self.open_ws_var.get()),
            "excluded_vmx": [v["vmx"] for v in self.vms if v.get("excluded")],
            "extra_vmx": list(cfg.get("extra_vmx") or []),
            "scan_dirs": list(cfg.get("scan_dirs") or []),
            "guest_check_enabled": bool(self.guest_check_var.get()) if hasattr(self, "guest_check_var") else bool(cfg.get("guest_check_enabled", False)),
            "fix_clone_mac_on_clone": bool(self.fix_mac_var.get()) if hasattr(self, "fix_mac_var") else bool(cfg.get("fix_clone_mac_on_clone", True)),
            "name_start_number": max(1, int(self.start_num_var.get() or 1)) if hasattr(self, "start_num_var") else int(cfg.get("name_start_number", 1) or 1),
            "auto_install_earnapp_after_clone": bool(self.auto_install_earnapp_var.get()) if hasattr(self, "auto_install_earnapp_var") else bool(cfg.get("auto_install_earnapp_after_clone", False)),
            "earnapp_installer_name": self.earnapp_installer_name_var.get().strip() or "EarnApp_Installer.exe" if hasattr(self, "earnapp_installer_name_var") else str(cfg.get("earnapp_installer_name", "EarnApp_Installer.exe")),
            "earnapp_installer_args": self.earnapp_installer_args_var.get().strip() if hasattr(self, "earnapp_installer_args_var") else str(cfg.get("earnapp_installer_args", "")),
            "start_vm_delay_sec": max(0, int(self.start_delay_var.get() or 0)) if hasattr(self, "start_delay_var") else int(cfg.get("start_vm_delay_sec", 20) or 20),
            "start_vm_wait_guest_ready": bool(self.start_wait_ready_var.get()) if hasattr(self, "start_wait_ready_var") else bool(cfg.get("start_vm_wait_guest_ready", True)),
            "start_vm_ready_timeout_sec": max(30, int(self.start_ready_timeout_var.get() or 180)) if hasattr(self, "start_ready_timeout_var") else int(cfg.get("start_vm_ready_timeout_sec", 180) or 180),
            "guest_user": self.guest_user_var.get().strip() if hasattr(self, "guest_user_var") else str(cfg.get("guest_user", "")),
            "guest_pass": self.guest_pass_var.get() if hasattr(self, "guest_pass_var") else str(cfg.get("guest_pass", "")),
            "proxifier_proc": self.proxifier_proc_var.get().strip() or "Proxifier.exe" if hasattr(self, "proxifier_proc_var") else str(cfg.get("proxifier_proc", "Proxifier.exe")),
            "proxifier_path": self.proxifier_path_var.get().strip() if hasattr(self, "proxifier_path_var") else str(cfg.get("proxifier_path", "")),
            "earnapp_proc": self.earnapp_proc_var.get().strip() or "earnapp.exe" if hasattr(self, "earnapp_proc_var") else str(cfg.get("earnapp_proc", "earnapp.exe")),
            "earnapp_path": self.earnapp_path_var.get().strip() if hasattr(self, "earnapp_path_var") else str(cfg.get("earnapp_path", "")),
            "guest_wait_sec": max(5, int(self.guest_wait_var.get() or 45)) if hasattr(self, "guest_wait_var") else int(cfg.get("guest_wait_sec", 45) or 45),
            "guest_poll_sec": max(2, int(self.guest_poll_var.get() or 5)) if hasattr(self, "guest_poll_var") else int(cfg.get("guest_poll_sec", 5) or 5),
            "guest_poll_tries": max(1, int(self.guest_tries_var.get() or 24)) if hasattr(self, "guest_tries_var") else int(cfg.get("guest_poll_tries", 24) or 24),
            "deploy_proxifier_profile_host": self.deploy_ppx_var.get().strip() if hasattr(self, "deploy_ppx_var") else str(cfg.get("deploy_proxifier_profile_host", "")),
            "deploy_proxifier_installer_host": self.deploy_proxifier_installer_var.get().strip() if hasattr(self, "deploy_proxifier_installer_var") else str(cfg.get("deploy_proxifier_installer_host", "")),
            "deploy_proxifier_dest_dir": self.deploy_proxifier_dest_var.get().strip() or r"C:\Program Files\Proxifier" if hasattr(self, "deploy_proxifier_dest_var") else str(cfg.get("deploy_proxifier_dest_dir", r"C:\Program Files\Proxifier")),
            "deploy_proxifier_silent_args": self.deploy_proxifier_args_var.get().strip() if hasattr(self, "deploy_proxifier_args_var") else str(cfg.get("deploy_proxifier_silent_args", "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /SP-")),
            "deploy_earnapp_url": self.deploy_earnapp_url_var.get().strip() if hasattr(self, "deploy_earnapp_url_var") else str(cfg.get("deploy_earnapp_url", "https://earnapp.com/dashboard/download/win")),
            "deploy_earnapp_installer_guest": self.deploy_earnapp_guest_var.get().strip() if hasattr(self, "deploy_earnapp_guest_var") else str(cfg.get("deploy_earnapp_installer_guest", r"C:\Users\Public\Downloads\earnapp-setup.exe")),
            "deploy_earnapp_silent_args": self.deploy_earnapp_args_var.get().strip() if hasattr(self, "deploy_earnapp_args_var") else str(cfg.get("deploy_earnapp_silent_args", "/S")),
            "deploy_earnapp_autostart": bool(self.deploy_earnapp_autostart_var.get()) if hasattr(self, "deploy_earnapp_autostart_var") else bool(cfg.get("deploy_earnapp_autostart", True)),
            "deploy_link_export_path": self.deploy_export_var.get().strip() if hasattr(self, "deploy_export_var") else str(cfg.get("deploy_link_export_path", os.path.join(ROOT, "earnapp-links.csv"))),
        })
        return cfg

    def save_ui_config(self):
        self.cfg.update(self.ui_cfg())
        save_config(self.cfg)
        self.log("Config disimpan.")

    def save_ui_config_quiet(self):
        self.cfg.update(self.ui_cfg())
        save_config(self.cfg)

    # Browse dialogs
    def browse_vmrun(self):
        p = filedialog.askopenfilename(title="Pilih vmrun.exe", filetypes=[("vmrun", "vmrun.exe"), ("All", "*.*")])
        if p: self.vmrun_var.set(p)
    def browse_master(self):
        p = filedialog.askopenfilename(title="Pilih Master VMX", filetypes=[("VMX", "*.vmx"), ("All", "*.*")])
        if p: self.master_var.set(p)
    def browse_root(self):
        p = filedialog.askdirectory(title="Pilih folder clone")
        if p: self.root_var.set(p)
    def browse_vmware(self):
        p = filedialog.askopenfilename(title="Pilih vmware.exe", filetypes=[("vmware", "vmware.exe"), ("All", "*.*")])
        if p: self.vmware_var.set(p)
    def browse_names_file(self):
        p = filedialog.askopenfilename(title="Pilih file daftar nama", filetypes=[("Text", "*.txt"), ("All", "*.*")])
        if p: self.names_file_var.set(p)

    def browse_ppx(self):
        p = filedialog.askopenfilename(title="Pilih Proxifier Profile (.ppx)", filetypes=[("Proxifier Profile", "*.ppx"), ("All", "*.*")])
        if p: self.deploy_ppx_var.set(p)

    def browse_proxifier_installer(self):
        p = filedialog.askopenfilename(title="Pilih installer Proxifier (.exe)", filetypes=[("Installer", "*.exe"), ("All", "*.*")])
        if p: self.deploy_proxifier_installer_var.set(p)

    def browse_export_links(self):
        p = filedialog.asksaveasfilename(title="Simpan export link", defaultextension=".csv", filetypes=[("CSV", "*.csv"), ("Text", "*.txt"), ("All", "*.*")])
        if p: self.deploy_export_var.set(p)

    # ---------------- Clone logic ----------------
    def refresh_manifest(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        ensure_manifest()
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    self.tree.insert("", "end", values=(
                        row.get("created_at", ""),
                        row.get("clone_name", ""),
                        row.get("clone_type", ""),
                        row.get("status", ""),
                        row.get("clone_vmx", ""),
                    ))
        except Exception as e:
            self.log(f"Gagal baca manifest: {e}")

    def _run_vmrun(self, vmrun: str, args: list[str], timeout=600) -> tuple[int, str]:
        cmd = [vmrun] + args
        self.log("$ " + " ".join(cmd))
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False)
            out = (p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")
            return p.returncode, out.strip()
        except Exception as e:
            return 1, str(e)

    def _planned_names(self, cfg: dict) -> list[str]:
        if cfg.get("name_mode") == "file":
            return load_names_file(cfg.get("names_file", ""))
        prefix = cfg.get("name_prefix") or "Clone"
        count = max(1, int(cfg.get("clone_count") or 1))
        start_num = max(1, int(cfg.get("name_start_number") or 1))
        existing = set()
        ensure_manifest()
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    existing.add(str(row.get("clone_name", "")))
        except Exception:
            pass
        # Also avoid colliding with existing folders/files in clone root.
        clone_root = str(cfg.get("clone_root") or "")
        out = []
        num = start_num
        attempts = 0
        max_attempts = count + 10000
        while len(out) < count and attempts < max_attempts:
            attempts += 1
            name = f"{prefix}-{num:02d}" if num < 100 else f"{prefix}-{num}"
            num += 1
            if name in existing:
                continue
            if clone_root:
                target_vmx = os.path.join(clone_root, name, f"{name}.vmx")
                target_dir = os.path.join(clone_root, name)
                if os.path.exists(target_vmx) or os.path.exists(target_dir):
                    # skip existing on disk too
                    continue
            out.append(name)
        return out

    def simulate_clone(self):
        cfg = self.ui_cfg()
        names = self._planned_names(cfg)
        if not names:
            messagebox.showwarning(APP_TITLE, "Tidak ada nama clone. Isi prefix/jumlah atau pilih file names.txt.")
            return
        self.log("=== SIMULASI CLONE ===")
        self.log(f"Template : {cfg.get('master_vmx','')}")
        self.log(f"Output   : {cfg.get('clone_root','')}")
        self.log(f"Tipe     : {cfg.get('clone_type','')}")
        self.log(f"Jumlah   : {len(names)} | Mulai nomor: {cfg.get('name_start_number',1)} (mode auto)")
        self.log(f"AutoFixNet: {bool(cfg.get('fix_clone_mac_on_clone', True))}")
        self.log(f"AutoInstallEarnApp: {bool(cfg.get('auto_install_earnapp_after_clone', False))} | installer={cfg.get('earnapp_installer_name','')} {cfg.get('earnapp_installer_args','')}")
        for n in names[:200]:
            self.log(f" - {n} -> {os.path.join(cfg.get('clone_root',''), n, n + '.vmx')}")
        if len(names) > 200:
            self.log(f"... dan {len(names)-200} lagi")
        self.log("=== AKHIR SIMULASI ===")

    def start_clone(self):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses clone masih berjalan.")
            return
        cfg = self.ui_cfg()
        self.cfg.update(cfg)
        save_config(self.cfg)
        vmrun = find_vmrun(cfg)
        master = cfg["master_vmx"]
        clone_root = cfg["clone_root"]
        clone_type = cfg["clone_type"]
        names = self._planned_names(cfg)
        if not vmrun:
            messagebox.showerror(APP_TITLE, "vmrun.exe tidak ditemukan. Isi path vmrun.exe.")
            return
        if not master or not os.path.isfile(master):
            messagebox.showerror(APP_TITLE, "Master VMX tidak valid.")
            return
        if not names:
            messagebox.showerror(APP_TITLE, "Daftar nama clone kosong.")
            return
        os.makedirs(clone_root, exist_ok=True)
        if not messagebox.askyesno(APP_TITLE, f"Buat {len(names)} clone dari:\n{master}\n\nTipe: {clone_type}\nFolder: {clone_root}"):
            return
        self.worker = threading.Thread(target=self._clone_worker, args=(cfg, vmrun, names), daemon=True)
        self.worker.start()

    def _clone_worker(self, cfg: dict, vmrun: str, names: list[str]):
        master = cfg["master_vmx"]
        clone_root = cfg["clone_root"]
        clone_type = "full" if cfg["clone_type"] == "full" else "linked"
        start_after = bool(cfg["start_after_clone"])
        nogui = bool(cfg["nogui"])
        open_ws = bool(cfg.get("open_in_workstation"))
        vmware = find_vmware(cfg)
        for name in names:
            target_dir = os.path.join(clone_root, name)
            target_vmx = os.path.join(target_dir, f"{name}.vmx")
            if os.path.exists(target_vmx):
                self.log(f"SKIP (sudah ada): {name}")
                append_manifest([dt.datetime.now().isoformat(timespec="seconds"), master, name, target_vmx, clone_type, "exists"])
                continue
            os.makedirs(target_dir, exist_ok=True)
            self.log(f"Membuat clone: {name} ({clone_type})")
            rc, out = self._run_vmrun(vmrun, ["clone", master, target_vmx, clone_type, f"-cloneName={name}"], timeout=1800)
            status = "ok" if rc == 0 else f"error:{rc}"
            if out: self.log(out)
            patch_note = ""
            if rc == 0 and bool(cfg.get("fix_clone_mac_on_clone", True)):
                try:
                    info = patch_vmx_for_cloned_vm(target_vmx, force_new_uuid=True, regenerate_mac=True)
                    patch_note = f";netfix(uuid=create,mac_regen,nics={','.join(info.get('nics') or []) or '-'})"
                    self.log(f"[{name}] Network fix diterapkan: UUID baru + MAC regenerate (menghindari popup moved/copied & konflik MAC).")
                except Exception as e:
                    patch_note = f";netfix_error={e}"
                    self.log(f"[{name}] WARNING: gagal patch VMX network fix: {e}")
            append_manifest([dt.datetime.now().isoformat(timespec="seconds"), master, name, target_vmx, clone_type, status + patch_note])
            # Auto install EarnApp (installer must already exist on guest Desktop)
            if rc == 0 and bool(cfg.get("auto_install_earnapp_after_clone")):
                # Ensure VM is running for guest operations
                gui_flag = "nogui" if nogui else "gui"
                start_flag_for_install = gui_flag if start_after else "nogui"
                was_started = False
                # Check running state
                running_now = norm_path(target_vmx) in self.get_running_vmx()
                if not running_now:
                    self.log(f"[{name}] Menyalakan VM sementara untuk auto-install EarnApp...")
                    rc_start, out_start = self._run_vmrun(vmrun, ["-T", "ws", "start", target_vmx, start_flag_for_install], timeout=300)
                    if out_start:
                        self.log(out_start[:300])
                    if rc_start == 0 or "already running" in (out_start or "").lower():
                        was_started = True
                        running_now = True
                    else:
                        self.log(f"[{name}] GAGAL start VM untuk auto-install EarnApp (rc={rc_start}).")
                if running_now:
                    self.log(f"[{name}] Menunggu boot guest ({int(cfg.get('guest_wait_sec', 45) or 45)}s) sebelum install EarnApp...")
                    time.sleep(max(5, int(cfg.get("guest_wait_sec", 45) or 45)))
                    self._guest_install_earnapp_from_desktop(vmrun, target_vmx, cfg, vm_label=name)
                    # stop if we started it only for install and user didn't ask to keep running
                    if was_started and not start_after:
                        rc_stop, out_stop = self._run_vmrun(vmrun, ["-T", "ws", "stop", target_vmx, "soft"], timeout=180)
                        if rc_stop != 0:
                            rc_stop, out_stop = self._run_vmrun(vmrun, ["-T", "ws", "stop", target_vmx, "hard"], timeout=120)
                        self.log(f"[{name}] VM dimatikan kembali setelah auto-install (start_after_clone=False). rc={rc_stop}")
            if rc == 0 and start_after:
                gui_flag = "nogui" if nogui else "gui"
                running_now = norm_path(target_vmx) in self.get_running_vmx()
                if running_now:
                    self.log(f"[{name}] VM sudah running.")
                    rc2, out2 = 0, "already running"
                else:
                    rc2, out2 = self._run_vmrun(vmrun, ["-T", "ws", "start", target_vmx, gui_flag], timeout=300)
                    self.log(out2 or f"start rc={rc2}")
                if (rc2 == 0 or running_now) and cfg.get("guest_check_enabled"):
                    self._guest_check_and_start_apps(vmrun, target_vmx, cfg, vm_label=name)
            if rc == 0 and open_ws and vmware:
                try:
                    subprocess.Popen([vmware, "-t", target_vmx], shell=False)
                    self.log(f"VMware dibuka untuk: {name}")
                except Exception as e:
                    self.log(f"Gagal buka VMware untuk {name}: {e}")
            self.log(f"Selesai: {name} -> {status}")
        self.log("Proses clone selesai.")
        self.after(0, self.refresh_manifest)
        self.after(0, self.refresh_vms)

    def fix_selected_clone_network(self):
        """Apply UUID/MAC fix to selected clone VMX files (safe, local file patch)."""
        sel = self.tree.selection()
        targets = []
        if sel:
            rows = [self.tree.item(i, "values") for i in sel]
            for r in rows:
                vmx = str(r[4] or "").strip()
                name = str(r[1] or vm_name(vmx)).strip()
                if vmx and os.path.isfile(vmx):
                    targets.append((name, vmx))
        if not targets:
            # fallback: let user pick VMX manually (useful for clones not in manifest)
            picked = filedialog.askopenfilenames(title="Pilih file VMX clone yang mau diperbaiki", filetypes=[("VMware VMX", "*.vmx"), ("All files", "*.*")])
            for vmx in picked or []:
                if vmx and os.path.isfile(vmx):
                    targets.append((vm_name(vmx), vmx))
        if not targets:
            messagebox.showinfo(APP_TITLE, "Pilih clone di tabel dulu, atau pilih file .vmx clone saat dialog muncul.")
            return
        if not messagebox.askyesno(APP_TITLE,
            "Patch VMX clone terpilih untuk memperbaiki masalah clone (popup moved/copied + MAC bentrok/stale)?\n\n"
            "Yang dilakukan:\n"
            "- set uuid.action = create (UUID baru saat boot berikutnya, tanpa popup)\n"
            "- regenerate MAC address (ethernet.addressType=generated)\n\n"
            "Pastikan VM clone sedang dimatikan dulu.\n\n"
            f"Jumlah VM: {len(targets)}"):
            return
        vmrun = find_vmrun(self.ui_cfg())
        ok = 0
        for name, vmx in targets:
            # best-effort stop if running (harmless if not running)
            if vmrun:
                rc, out = self._run_vmrun(vmrun, ["-T", "ws", "stop", vmx, "hard"], timeout=120)
                if rc == 0:
                    self.log(f"[{name}] VM dihentikan sebelum patch.")
                elif out and "not running" not in out.lower():
                    self.log(f"[{name}] Info stop: {out[:180]}")
            try:
                info = patch_vmx_for_cloned_vm(vmx, force_new_uuid=True, regenerate_mac=True)
                self.log(f"[{name}] FIX OK: uuid.action=create, MAC regenerated, NIC={','.join(info.get('nics') or []) or '-'}")
                ok += 1
            except Exception as e:
                self.log(f"[{name}] FIX GAGAL: {e}")
        messagebox.showinfo(APP_TITLE, f"Selesai fix network clone. Berhasil: {ok}/{len(targets)}\n\nLalu start VM clone-nya lagi dari VMware/VM Tools Suite.")

    def remove_selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(APP_TITLE, "Pilih clone di tabel dulu.")
            return
        rows = [self.tree.item(i, "values") for i in sel]
        names = [r[1] for r in rows]
        if not messagebox.askyesno(APP_TITLE, "Hapus clone terpilih dari manifest?\n\n" + "\n".join(names)):
            return
        delete_files = messagebox.askyesno(APP_TITLE, "Hapus juga file/folder VM clone dari disk? (Tindakan destruktif)")
        vmrun = find_vmrun(self.ui_cfg())
        for r in rows:
            vmx = str(r[4] or "").strip()
            name = str(r[1] or "").strip()
            if vmrun and vmx and os.path.isfile(vmx):
                rc, out = self._run_vmrun(vmrun, ["-T", "ws", "stop", vmx, "hard"], timeout=120)
                self.log(out or f"stop {name} rc={rc}")
            if delete_files and vmx:
                vmdir = os.path.dirname(vmx)
                try:
                    if vmrun and os.path.isfile(vmx):
                        rc, out = self._run_vmrun(vmrun, ["deleteVM", vmx], timeout=600)
                        self.log(out or f"deleteVM {name} rc={rc}")
                    if os.path.isdir(vmdir):
                        for root, dirs, files in os.walk(vmdir, topdown=False):
                            for fn in files:
                                try: os.remove(os.path.join(root, fn))
                                except Exception: pass
                            for dn in dirs:
                                try: os.rmdir(os.path.join(root, dn))
                                except Exception: pass
                        try: os.rmdir(vmdir)
                        except Exception: pass
                except Exception as e:
                    self.log(f"Gagal hapus {name}: {e}")
        selected_vmx = {str(r[4]) for r in rows}
        try:
            with open(MANIFEST_PATH, "r", encoding="utf-8-sig", newline="") as f:
                all_rows = list(csv.DictReader(f))
            with open(MANIFEST_PATH, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["created_at", "master_vmx", "clone_name", "clone_vmx", "clone_type", "status"])
                w.writeheader()
                for row in all_rows:
                    if str(row.get("clone_vmx", "")) not in selected_vmx:
                        w.writerow(row)
        except Exception as e:
            self.log(f"Gagal update manifest: {e}")
        self.refresh_manifest()
        self.refresh_vms()
        self.log("Penghapusan selesai.")

    # ---------------- Power logic ----------------
    def collect_vmx_paths(self) -> list[str]:
        allp = []
        allp.extend(parse_inventory_vmls())
        allp.extend(parse_manifest_vmx())
        master = str(self.cfg.get("master_vmx", "") or "").strip().strip('"')
        if master and os.path.isfile(master):
            allp.append(master)
        allp.extend(self.cfg.get("extra_vmx") or [])
        for d in self.cfg.get("scan_dirs") or []:
            d = str(d or "").strip().strip('"')
            if os.path.isdir(d):
                for root, _, files in os.walk(d):
                    for fn in files:
                        if fn.lower().endswith(".vmx"):
                            allp.append(os.path.join(root, fn))
        seen = set()
        out = []
        for p in allp:
            p = str(p).strip().strip('"')
            if not p.lower().endswith(".vmx") or not os.path.isfile(p):
                continue
            k = norm_path(p)
            if k in seen:
                continue
            seen.add(k)
            out.append(p)
        return out

    def get_running_vmx(self) -> set[str]:
        vmrun = find_vmrun(self.ui_cfg())
        if not vmrun:
            return set()
        try:
            p = subprocess.run([vmrun, "-T", "ws", "list"], capture_output=True, text=True, timeout=30, shell=False)
            out = (p.stdout or "") + "\n" + (p.stderr or "")
        except Exception as e:
            self.log(f"Gagal cek running VM: {e}")
            return set()
        running = set()
        for line in out.splitlines():
            line = line.strip().strip('"')
            if line.lower().endswith(".vmx"):
                running.add(norm_path(line))
        return running

    def refresh_vms(self):
        self.save_ui_config_quiet()
        paths = self.collect_vmx_paths()
        running = self.get_running_vmx()
        excluded_set = {norm_path(x) for x in (self.cfg.get("excluded_vmx") or [])}
        old_ex = {norm_path(v["vmx"]): bool(v.get("excluded")) for v in self.vms}
        self.vms = []
        for p in paths:
            k = norm_path(p)
            ex = old_ex.get(k, k in excluded_set)
            st = "Running" if k in running else "Stopped"
            self.vms.append({"vmx": p, "name": vm_name(p), "status": st, "excluded": ex})
        self.vms.sort(key=lambda x: (x["name"].lower(), x["vmx"].lower()))
        self.render_power_tree()
        self.log(f"Refresh VM: {len(self.vms)} ditemukan, {len(running)} running, {sum(1 for v in self.vms if v.get('excluded'))} dikecualikan.")

    def refresh_running_status(self):
        running = self.get_running_vmx()
        for v in self.vms:
            v["status"] = "Running" if norm_path(v["vmx"]) in running else "Stopped"
        self.render_power_tree()
        self.log(f"Status diperbarui. Running: {len(running)}")

    def render_power_tree(self):
        for i in self.power_tree.get_children():
            self.power_tree.delete(i)
        for v in self.vms:
            ex = "YA" if v.get("excluded") else ""
            tags = []
            if v.get("excluded"):
                tags.append("excluded")
            tags.append("running" if v["status"] == "Running" else "stopped")
            self.power_tree.insert("", "end", iid=norm_path(v["vmx"]), values=(ex, v["name"], v["status"], v["vmx"]), tags=tuple(tags))

    def on_power_tree_click(self, event):
        region = self.power_tree.identify("region", event.x, event.y)
        if region != "cell":
            return
        col = self.power_tree.identify_column(event.x)
        row = self.power_tree.identify_row(event.y)
        if not row or col != "#1":
            return
        for v in self.vms:
            if norm_path(v["vmx"]) == row:
                v["excluded"] = not bool(v.get("excluded"))
                break
        self.cfg["excluded_vmx"] = [v["vmx"] for v in self.vms if v.get("excluded")]
        save_config(self.cfg)
        self.render_power_tree()
        return "break"

    def set_all_excluded(self, val: bool):
        for v in self.vms:
            v["excluded"] = bool(val)
        self.cfg["excluded_vmx"] = [v["vmx"] for v in self.vms if v.get("excluded")]
        save_config(self.cfg)
        self.render_power_tree()

    def add_vmx(self):
        paths = filedialog.askopenfilenames(title="Pilih file VMX", filetypes=[("VMX", "*.vmx"), ("All", "*.*")])
        if not paths:
            return
        extra = list(self.cfg.get("extra_vmx") or [])
        added = 0
        for p in paths:
            if p and os.path.isfile(p) and p not in extra:
                extra.append(p)
                added += 1
        self.cfg["extra_vmx"] = extra
        save_config(self.cfg)
        self.log(f"Tambah VMX: {added}")
        self.refresh_vms()

    def scan_folder(self):
        folder = filedialog.askdirectory(title="Pilih folder untuk scan VMX")
        if not folder:
            return
        scan_dirs = list(self.cfg.get("scan_dirs") or [])
        if folder not in scan_dirs:
            scan_dirs.append(folder)
        self.cfg["scan_dirs"] = scan_dirs
        save_config(self.cfg)
        self.log(f"Scan folder ditambahkan: {folder}")
        self.refresh_vms()

    def _vmrun_power(self, args: list[str], timeout=240) -> tuple[int, str]:
        vmrun = find_vmrun(self.ui_cfg())
        if not vmrun:
            return 127, "vmrun.exe tidak ditemukan"
        cmd = [vmrun, "-T", "ws"] + args
        self.log("$ " + " ".join(cmd))
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False)
            out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
            return p.returncode, out
        except Exception as e:
            return 1, str(e)

    def start_all_except_excluded(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses start VM masih berjalan.")
            return
        targets = [v for v in self.vms if not v.get("excluded")]
        excluded = [v for v in self.vms if v.get("excluded")]
        if not self.vms:
            messagebox.showinfo(APP_TITLE, "Daftar VM kosong. Klik Refresh / Scan VM atau Tambah VMX.")
            return
        if not targets:
            messagebox.showinfo(APP_TITLE, "Tidak ada VM untuk dinyalakan (semua dikecualikan).")
            return
        cfg = self.ui_cfg()
        msg = f"Nyalakan {len(targets)} VM?\nDikecualikan: {len(excluded)} VM.\nMode: {'nogui' if cfg.get('nogui') else 'gui'}"
        if cfg.get("guest_check_enabled"):
            msg += "\n\nCek guest aktif: Proxifier harus running sebelum EarnApp dijalankan."
        if not messagebox.askyesno(APP_TITLE, msg):
            return
        self.power_worker = threading.Thread(target=self._start_worker, args=(targets, cfg), daemon=True)
        self.power_worker.start()

    def start_selected(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses start VM masih berjalan.")
            return
        sel = set(self.power_tree.selection())
        targets = [v for v in self.vms if norm_path(v["vmx"]) in sel]
        if not targets:
            messagebox.showinfo(APP_TITLE, "Pilih VM di tabel Power dulu.")
            return
        cfg = self.ui_cfg()
        self.power_worker = threading.Thread(target=self._start_worker, args=(targets, cfg), daemon=True)
        self.power_worker.start()

    def check_apps_selected(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses lain masih berjalan.")
            return
        sel = set(self.power_tree.selection())
        targets = [v for v in self.vms if norm_path(v["vmx"]) in sel]
        if not targets:
            messagebox.showinfo(APP_TITLE, "Pilih VM di tabel Power dulu.")
            return
        cfg = self.ui_cfg()
        if not cfg.get("guest_user"):
            messagebox.showwarning(APP_TITLE, "Isi Guest user/pass untuk cek aplikasi di dalam VM.")
            return
        self.power_worker = threading.Thread(target=self._guest_check_worker, args=(targets, cfg), daemon=True)
        self.power_worker.start()

    def shutdown_selected_vms(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses lain masih berjalan.")
            return
        sel = set(self.power_tree.selection())
        targets = [v for v in self.vms if norm_path(v["vmx"]) in sel]
        if not targets:
            messagebox.showinfo(APP_TITLE, "Pilih VM di tabel Power dulu.")
            return
        if not messagebox.askyesno(APP_TITLE, f"Shutdown {len(targets)} VM terpilih?\n\nAkan coba soft shutdown dulu, lalu hard jika gagal."):
            return
        self.power_worker = threading.Thread(target=self._shutdown_worker, args=(targets, self.ui_cfg()), daemon=True)
        self.power_worker.start()

    def shutdown_all_vms(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses lain masih berjalan.")
            return
        cfg = self.ui_cfg()
        running = self.get_running_vmx()
        targets = [v for v in self.vms if norm_path(v["vmx"]) in running]
        if not targets:
            messagebox.showinfo(APP_TITLE, "Tidak ada VM yang sedang running.")
            return
        if not messagebox.askyesno(APP_TITLE, f"Shutdown semua VM yang sedang running? ({len(targets)} VM)\n\nAkan coba soft shutdown dulu, lalu hard jika gagal."):
            return
        self.power_worker = threading.Thread(target=self._shutdown_worker, args=(targets, cfg), daemon=True)
        self.power_worker.start()

    def backup_all_vms(self):
        if self.power_worker and self.power_worker.is_alive():
            messagebox.showwarning(APP_TITLE, "Proses lain masih berjalan. Tunggu selesai sebelum backup.")
            return
        if not self.vms:
            messagebox.showinfo(APP_TITLE, "Daftar VM kosong. Klik Refresh / Scan VM dulu.")
            return
        cfg = self.ui_cfg()
        dest_root = filedialog.askdirectory(title="Pilih folder tujuan backup VM")
        if not dest_root:
            return
        # backup all registered VMs (manifest/inventory/extra/scan)
        targets = list(self.vms)
        if not messagebox.askyesno(APP_TITLE,
            f"Backup {len(targets)} VM terdaftar ke:\n{dest_root}\n\n"
            "Catatan:\n- VM yang running akan di-stop dulu (soft lalu hard) agar backup konsisten.\n- Backup berupa copy folder VM.\n- Proses bisa lama tergantung ukuran disk VM."):
            return
        self.power_worker = threading.Thread(target=self._backup_worker, args=(targets, cfg, dest_root), daemon=True)
        self.power_worker.start()

    def create_opencode_command(self):
        cfg = self.ui_cfg()
        self.cfg.update(cfg)
        save_config(self.cfg)
        excluded = [v["vmx"] for v in self.vms if v.get("excluded")]
        lines = []
        lines.append("Tugas untuk OpenCode (VMware Workstation):")
        lines.append("1. Nyalakan semua VM yang terdeteksi, kecuali VM di daftar excluded.")
        lines.append("2. Gunakan vmrun: vmrun -T ws start <vmx> " + ("nogui" if cfg.get("nogui", True) else "gui") + ".")
        lines.append("3. Untuk VM yang sudah running: skip.")
        if cfg.get("guest_check_enabled"):
            lines.append("4. Setelah VM start, cek guest via VMware Tools: Proxifier harus running dulu.")
            lines.append("5. Jika Proxifier belum running dan proxifier_path terisi, start Proxifier lalu tunggu sampai running.")
            lines.append("6. EarnApp hanya boleh dijalankan setelah Proxifier terdeteksi running.")
            lines.append("7. Jika EarnApp belum running dan earnapp_path terisi, start EarnApp.")
        lines.append("")
        lines.append(f"vmrun: {cfg.get('vmrun_path') or find_vmrun(cfg) or '(isi path vmrun.exe)'}")
        lines.append(f"nogui: {bool(cfg.get('nogui', True))}")
        lines.append(f"guest_check_enabled: {bool(cfg.get('guest_check_enabled', False))}")
        lines.append(f"proxifier_proc: {cfg.get('proxifier_proc', '')}")
        lines.append(f"proxifier_path: {cfg.get('proxifier_path', '')}")
        lines.append(f"earnapp_proc: {cfg.get('earnapp_proc', '')}")
        lines.append(f"earnapp_path: {cfg.get('earnapp_path', '')}")
        lines.append("")
        lines.append("EXCLUDED_VMX:")
        if excluded:
            for pth in excluded:
                lines.append(f"- {pth}")
        else:
            lines.append("- (tidak ada)")
        lines.append("")
        lines.append("VM_LIST:")
        for v in self.vms:
            mark = "EXCLUDE" if v.get("excluded") else "INCLUDE"
            lines.append(f"- [{mark}] {v.get('vmx')}")
        lines.append("")
        lines.append("Catatan: jangan tampilkan kredensial/password/log sensitif; laporkan status singkat per VM.")
        text = "\n".join(lines)
        win = tk.Toplevel(self)
        win.title("Perintah untuk OpenCode")
        win.geometry("900x560")
        txt = tk.Text(win, wrap="word")
        txt.pack(fill="both", expand=True, padx=8, pady=8)
        txt.insert("1.0", text)
        txt.focus_set()

        def copy_cmd():
            win.clipboard_clear()
            win.clipboard_append(text)
            self.log("Perintah OpenCode disalin ke clipboard.")

        btnf = ttk.Frame(win)
        btnf.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(btnf, text="Copy", command=copy_cmd).pack(side="left")
        ttk.Button(btnf, text="Tutup", command=win.destroy).pack(side="left", padx=6)
        self.log("Perintah OpenCode dibuat.")

    def _start_worker(self, targets: list[dict], cfg: dict):
        vmrun = find_vmrun(cfg)
        gui_flag = "nogui" if cfg.get("nogui", True) else "gui"
        delay_sec = max(0, int(cfg.get("start_vm_delay_sec", 20) or 0))
        wait_ready = bool(cfg.get("start_vm_wait_guest_ready", True))
        ready_timeout = max(30, int(cfg.get("start_vm_ready_timeout_sec", 180) or 180))
        poll_sec = max(2, int(cfg.get("guest_poll_sec", 5) or 5))
        guest_user = str(cfg.get("guest_user", "") or "").strip()
        guest_pass = str(cfg.get("guest_pass", "") or "")
        ok = skip = fail = 0
        started_or_running = []
        started_now: list[dict] = []

        def _wait_between(vmx: str, vname: str, idx: int, total: int):
            # Don't wait after the last VM.
            if idx >= total - 1:
                return
            if wait_ready:
                if vmrun and guest_user:
                    tries = max(1, int((ready_timeout + poll_sec - 1) // poll_sec))
                    self.log(f"[{vname}] Menunggu guest/Windows siap sebelum VM berikutnya (timeout {ready_timeout}s)...")
                    ready = self._wait_for_guest_ready(vmrun, vmx, guest_user, guest_pass, tries, poll_sec, vname)
                    if ready:
                        self.log(f"[{vname}] Guest siap.")
                    else:
                        self.log(f"[{vname}] Guest belum terdeteksi siap sampai timeout; lanjut jeda/VM berikutnya.")
                else:
                    self.log(f"[{vname}] Opsi tunggu guest aktif, tapi guest user/vmrun belum tersedia. Pakai jeda waktu saja.")
            if delay_sec > 0:
                self.log(f"Jeda {delay_sec}s sebelum menyalakan VM berikutnya (anti overload)...")
                time.sleep(delay_sec)

        # Start sequentially with stagger/wait to avoid system overload.
        for i, v in enumerate(targets):
            if v.get("status") == "Running":
                self.log(f"SKIP sudah running: {v['name']}")
                skip += 1
                started_or_running.append(v)
                continue
            rc, out = self._vmrun_power(["start", v["vmx"], gui_flag], timeout=240)
            if out:
                self.log(out)
            started_this = False
            if rc == 0:
                ok += 1
                v["status"] = "Running"
                self.log(f"OK start: {v['name']}")
                started_or_running.append(v)
                started_now.append(v)
                started_this = True
            else:
                if "already running" in (out or "").lower():
                    skip += 1
                    v["status"] = "Running"
                    self.log(f"SKIP already running: {v['name']}")
                    started_or_running.append(v)
                else:
                    fail += 1
                    self.log(f"GAGAL start: {v['name']} (rc={rc})")

            # Only stagger after a VM we actually started now (to reduce overload).
            if started_this:
                _wait_between(v["vmx"], v["name"], i, len(targets))

        self.log(f"Selesai start. OK={ok}, SKIP={skip}, GAGAL={fail}, TOTAL={len(targets)}")
        self.after(0, self.render_power_tree)
        self.after(0, self.refresh_running_status)

        if cfg.get("guest_check_enabled") and vmrun and started_or_running:
            self.log("Mulai cek guest: Proxifier -> EarnApp (EarnApp hanya setelah Proxifier running).")
            for v in started_or_running:
                self._guest_check_and_start_apps(vmrun, v["vmx"], cfg, vm_label=v["name"])
            self.log("Cek guest selesai.")

    def _shutdown_worker(self, targets: list[dict], cfg: dict):
        ok = fail = skip = 0
        for v in targets:
            name = v.get("name") or vm_name(v.get("vmx",""))
            vmx = v.get("vmx", "")
            running = self.get_running_vmx()
            if norm_path(vmx) not in running:
                self.log(f"SKIP (sudah mati): {name}")
                skip += 1
                continue
            self.log(f"[{name}] Shutdown soft...")
            rc, out = self._vmrun_power(["stop", vmx, "soft"], timeout=180)
            if out:
                self.log(out[:300])
            if rc != 0:
                self.log(f"[{name}] Soft shutdown gagal (rc={rc}), coba hard stop...")
                rc2, out2 = self._vmrun_power(["stop", vmx, "hard"], timeout=120)
                if out2:
                    self.log(out2[:300])
                if rc2 == 0:
                    ok += 1
                    self.log(f"[{name}] Hard stop OK.")
                else:
                    fail += 1
                    self.log(f"[{name}] GAGAL shutdown (soft rc={rc}, hard rc={rc2}).")
            else:
                # wait a bit and confirm
                time.sleep(3)
                running2 = self.get_running_vmx()
                if norm_path(vmx) in running2:
                    self.log(f"[{name}] Masih running setelah soft stop, coba hard stop...")
                    rc2, out2 = self._vmrun_power(["stop", vmx, "hard"], timeout=120)
                    if out2:
                        self.log(out2[:300])
                    if rc2 == 0:
                        ok += 1
                        self.log(f"[{name}] Hard stop OK.")
                    else:
                        fail += 1
                        self.log(f"[{name}] GAGAL shutdown final (rc={rc2}).")
                else:
                    ok += 1
                    self.log(f"[{name}] Shutdown soft OK.")
        self.log(f"Selesai shutdown. OK={ok}, SKIP={skip}, GAGAL={fail}, TOTAL={len(targets)}")
        self.after(0, self.refresh_running_status)

    def _backup_worker(self, targets: list[dict], cfg: dict, dest_root: str):
        import shutil
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_root = os.path.join(dest_root, f"VM-Backup-{stamp}")
        os.makedirs(backup_root, exist_ok=True)
        self.log(f"=== BACKUP VM DIMULAI ===")
        self.log(f"Tujuan: {backup_root}")
        ok = fail = 0
        for i, v in enumerate(targets, start=1):
            name = v.get("name") or vm_name(v.get("vmx", ""))
            vmx = str(v.get("vmx") or "")
            vmdir = os.path.dirname(vmx)
            self.log(f"[{i}/{len(targets)}] Backup {name}")
            if not vmx or not os.path.isdir(vmdir):
                self.log(f"[{name}] SKIP: folder VM tidak ditemukan ({vmdir})")
                fail += 1
                continue
            # stop if running
            running = self.get_running_vmx()
            if norm_path(vmx) in running:
                self.log(f"[{name}] VM running -> stop dulu sebelum backup...")
                rc, out = self._vmrun_power(["stop", vmx, "soft"], timeout=180)
                if out: self.log(out[:200])
                time.sleep(3)
                running = self.get_running_vmx()
                if norm_path(vmx) in running:
                    rc2, out2 = self._vmrun_power(["stop", vmx, "hard"], timeout=120)
                    if out2: self.log(out2[:200])
                    time.sleep(2)
                    running = self.get_running_vmx()
                    if norm_path(vmx) in running:
                        self.log(f"[{name}] GAGAL stop VM, backup dibatalkan untuk VM ini.")
                        fail += 1
                        continue
            dest = os.path.join(backup_root, name)
            try:
                if os.path.exists(dest):
                    # avoid overwrite
                    n = 2
                    base = dest
                    while os.path.exists(dest):
                        dest = f"{base}_{n}"
                        n += 1
                shutil.copytree(vmdir, dest)
                self.log(f"[{name}] OK backup -> {dest}")
                ok += 1
            except Exception as e:
                self.log(f"[{name}] GAGAL backup: {e}")
                fail += 1
        self.log(f"=== BACKUP SELESAI. OK={ok}, GAGAL={fail}, TOTAL={len(targets)} ===")
        self.after(0, self.refresh_running_status)

    def _guest_check_worker(self, targets: list[dict], cfg: dict):
        vmrun = find_vmrun(cfg)
        if not vmrun:
            self.log("vmrun.exe tidak ditemukan untuk cek guest.")
            return
        for v in targets:
            self._guest_check_and_start_apps(vmrun, v["vmx"], cfg, vm_label=v["name"])
        self.log("Cek guest terpilih selesai.")

    # ---------------- Guest app check ----------------
    def _vmrun_guest(self, vmrun: str, vmx: str, user: str, pwd: str, args: list[str], timeout=60) -> tuple[int, str]:
        cmd = [vmrun, "-T", "ws", "-gu", user, "-gp", pwd] + args
        # Log command but redact password
        safe = []
        skip_next = False
        for a in cmd:
            if skip_next:
                safe.append("***")
                skip_next = False
            elif a == "-gp":
                safe.append(a)
                skip_next = True
            else:
                safe.append(a)
        self.log("$ " + " ".join(safe))
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False)
            out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
            return p.returncode, out
        except Exception as e:
            return 1, str(e)

    def _guest_process_running(self, vmrun: str, vmx: str, user: str, pwd: str, proc_name: str) -> tuple[bool, str]:
        rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, ["listProcessesInGuest", vmx], timeout=60)
        if rc != 0:
            return False, out
        target = proc_name.lower().strip()
        for line in out.splitlines():
            # format: pid, owner, cmd
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                cmd = parts[2].lower()
                base = os.path.basename(cmd.replace('"', '')).lower()
                if target == base or target == cmd or cmd.endswith("\\" + target) or cmd.endswith("/" + target):
                    return True, line.strip()
            else:
                low = line.lower()
                if target and target in low:
                    return True, line.strip()
        return False, out

    def _guest_start_program(self, vmrun: str, vmx: str, user: str, pwd: str, prog_path: str, *prog_args: str, timeout: int = 120) -> tuple[int, str]:
        # -activeWindow -interactive helps GUI apps in user session
        cmd = ["-activeWindow", "-interactive", "runProgramInGuest", vmx, prog_path]
        cmd.extend([a for a in prog_args if str(a).strip() != ""])
        rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, cmd, timeout=timeout)
        return rc, out

    def _guest_start_program_via_cmd(self, vmrun: str, vmx: str, user: str, pwd: str, prog_path: str, timeout: int = 120) -> tuple[int, str]:
        # Fallback for some GUI apps / paths with spaces; uses PowerShell Start-Process
        safe = prog_path.replace("'", "''")
        ps = f"Start-Process -FilePath '{safe}' -ErrorAction Stop | Out-Null; 'STARTED'"
        return self._guest_run_powershell(vmrun, vmx, user, pwd, ps, timeout=timeout)

    def _guest_run_powershell(self, vmrun: str, vmx: str, user: str, pwd: str, ps_script: str, timeout: int = 180) -> tuple[int, str]:
        """Run PowerShell inside guest and capture output via a temp file.

        vmrun runProgramInGuest does not return stdout, so we redirect output to a
        guest temp file then copy it back to host.
        """
        import base64
        import tempfile
        guest_out = r"C:\Windows\Temp\vmtools_ps_out.txt"
        host_out = os.path.join(tempfile.gettempdir(), f"vmtools_ps_out_{os.getpid()}_{int(time.time()*1000)}.txt")
        try:
            if os.path.exists(host_out):
                os.remove(host_out)
        except Exception:
            pass

        # Wrap script to always write output to a known file.
        wrapped = (
            "$ErrorActionPreference='Continue'; "
            f"$__out='{guest_out}'; "
            "try { "
            # run the user script and capture all streams
            f"$__r = & {{ {ps_script} }} 2>&1 | Out-String; "
            "$__r | Out-File -FilePath $__out -Encoding UTF8; "
            "} catch { "
            "(\"ERROR|\" + $_.Exception.Message) | Out-File -FilePath $__out -Encoding UTF8; "
            "}"
        )
        enc = base64.b64encode(wrapped.encode("utf-16-le")).decode("ascii")

        rc, out = self._vmrun_guest(
            vmrun, vmx, user, pwd,
            ["-activeWindow", "-interactive", "runProgramInGuest", vmx,
             r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
             "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
            timeout=timeout,
        )
        text = ""
        try:
            time.sleep(2)
            rc_cp, out_cp = self._vmrun_guest(vmrun, vmx, user, pwd, ["CopyFileFromGuestToHost", vmx, guest_out, host_out], timeout=60)
            if rc_cp == 0 and os.path.isfile(host_out):
                with open(host_out, "r", encoding="utf-8-sig", errors="ignore") as f:
                    text = f.read().strip()
            else:
                text = (out or "").strip()
                if not text:
                    text = f"(no output; run rc={rc}, copy rc={rc_cp}) {(out_cp or '')[:200]}".strip()
        except Exception as e:
            text = (out or "").strip() or f"(failed to read guest output: {e})"
        finally:
            try:
                if os.path.exists(host_out):
                    os.remove(host_out)
            except Exception:
                pass
        return rc, text

    def _wait_for_guest_ready(self, vmrun: str, vmx: str, user: str, pwd: str, tries: int, poll_sec: int, label: str) -> bool:
        for i in range(max(1, tries)):
            rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, ["listProcessesInGuest", vmx], timeout=60)
            if rc == 0:
                return True
            self.log(f"[{label}] Guest belum siap ({i+1}/{max(1,tries)}): {str(out)[:180]}")
            time.sleep(max(1, poll_sec))
        return False

    def _guest_install_earnapp_from_desktop(self, vmrun: str, vmx: str, cfg: dict, vm_label: str = "") -> bool:
        """Auto-install EarnApp inside guest using installer already present on guest Desktop.

        - Read-only/local automation only; no account pairing/linking and no fake UUID generation.
        - Requires guest credentials and VMware Tools.
        """
        label = vm_label or vm_name(vmx)
        user = str(cfg.get("guest_user", "") or "").strip()
        pwd = str(cfg.get("guest_pass", "") or "")
        if not user:
            self.log(f"[{label}] Auto-install EarnApp skip: guest user kosong (isi guest user/pass).")
            return False
        installer_name = str(cfg.get("earnapp_installer_name", "EarnApp_Installer.exe") or "EarnApp_Installer.exe").strip()
        installer_args = str(cfg.get("earnapp_installer_args", "") or "").strip()
        poll_sec = max(2, int(cfg.get("guest_poll_sec", 5) or 5))
        tries = max(1, int(cfg.get("guest_poll_tries", 24) or 24))
        wait_sec = max(5, int(cfg.get("guest_wait_sec", 45) or 45))

        self.log(f"[{label}] Auto-install EarnApp: menunggu guest siap...")
        if not self._wait_for_guest_ready(vmrun, vmx, user, pwd, tries, poll_sec, label):
            self.log(f"[{label}] GAGAL auto-install EarnApp: guest tidak siap / VMware Tools/kredensial bermasalah.")
            return False

        # Find installer on Desktop(s) and run it. Also detect if EarnApp already installed.
        ps = r"""
$ErrorActionPreference='SilentlyContinue'
$name = $env:EA_INSTALLER_NAME
$args = $env:EA_INSTALLER_ARGS
$desktop = [Environment]::GetFolderPath('Desktop')
$candidates = @()
if ($desktop) { $candidates += $desktop }
$candidates += 'C:\Users\Public\Desktop'
$candidates += 'C:\Users\Administrator\Desktop'
# also scan user profile desktops
$candidates += (Get-ChildItem 'C:\Users' -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'Desktop' })
$candidates = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique

$paths = @()
foreach ($d in $candidates) {
  if ($name) { $paths += (Join-Path $d $name) }
  $paths += (Get-ChildItem -Path $d -Filter '*earnapp*setup*.exe' -File -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
  $paths += (Get-ChildItem -Path $d -Filter '*earnapp*.exe' -File -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
}
$paths = $paths | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique

$existing = @(
  "$env:ProgramFiles\EarnApp\EarnApp.exe",
  "${env:ProgramFiles(x86)}\EarnApp\EarnApp.exe",
  "$env:LOCALAPPDATA\Programs\EarnApp\EarnApp.exe",
  "$env:LOCALAPPDATA\EarnApp\EarnApp.exe"
) | Where-Object { $_ -and (Test-Path $_) }
if ($existing.Count -gt 0) {
  Write-Output "ALREADY_INSTALLED|$($existing[0])"
  exit 0
}
if (-not $paths -or $paths.Count -eq 0) {
  Write-Output "NOT_FOUND|desktop=$desktop;name=$name"
  exit 2
}
$installer = $paths[0]
try {
  if ($args) { Start-Process -FilePath $installer -ArgumentList $args -WorkingDirectory (Split-Path $installer) -PassThru | Out-Null }
  else { Start-Process -FilePath $installer -WorkingDirectory (Split-Path $installer) -PassThru | Out-Null }
  Write-Output "STARTED|$installer"
  exit 0
} catch {
  Write-Output "ERROR|$($_.Exception.Message)"
  exit 1
}
"""
        safe_name = installer_name.replace("'", "''")
        safe_args = installer_args.replace("'", "''")
        wrapped = f"$env:EA_INSTALLER_NAME='{safe_name}'; $env:EA_INSTALLER_ARGS='{safe_args}'; {ps}"
        rc, out = self._guest_run_powershell(vmrun, vmx, user, pwd, wrapped, timeout=180)
        lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
        msg = lines[-1] if lines else f"rc={rc}"
        self.log(f"[{label}] EarnApp installer: {msg}")

        if msg.startswith("ALREADY_INSTALLED|"):
            exe = msg.split('|',1)[1].strip()
            self.log(f"[{label}] EarnApp sudah terpasang: {exe}")
            # try to start it if not running
            earn_proc = str(cfg.get("earnapp_proc", "earnapp.exe") or "earnapp.exe")
            running, detail = self._guest_process_running(vmrun, vmx, user, pwd, earn_proc)
            if running:
                self.log(f"[{label}] EarnApp sudah running: {detail[:160]}")
            else:
                self.log(f"[{label}] Mencoba menjalankan EarnApp yang sudah terpasang...")
                rc_s, out_s = self._guest_start_program(vmrun, vmx, user, pwd, exe)
                self.log(f"[{label}] start EarnApp rc={rc_s} {(out_s or '')[:200]}")
                if rc_s != 0:
                    rc_s2, out_s2 = self._guest_start_program_via_cmd(vmrun, vmx, user, pwd, exe)
                    self.log(f"[{label}] fallback start EarnApp rc={rc_s2} {(out_s2 or '')[:200]}")
            return True
        if msg.startswith("NOT_FOUND|"):
            self.log(f"[{label}] Installer EarnApp tidak ditemukan di Desktop guest. Cari nama: {installer_name} (atau file *earnapp*setup*.exe).")
            if out:
                self.log(f"[{label}] Detail: {(out or '')[:400]}")
            return False
        if not msg.startswith("STARTED|"):
            self.log(f"[{label}] Gagal memulai installer EarnApp. rc={rc} output: {(out or '')[:500]}")
            return False

        # Poll for installed executable/process
        earn_proc = str(cfg.get("earnapp_proc", "earnapp.exe") or "earnapp.exe")
        for i in range(max(6, tries)):
            time.sleep(poll_sec)
            rc2, out2 = self._guest_run_powershell(vmrun, vmx, user, pwd,
                r"$p=@('$env:ProgramFiles\EarnApp\EarnApp.exe',\"${env:ProgramFiles(x86)}\EarnApp\EarnApp.exe\",'$env:LOCALAPPDATA\Programs\EarnApp\EarnApp.exe','$env:LOCALAPPDATA\EarnApp\EarnApp.exe') | Where-Object { $_ -and (Test-Path $_) }; if($p){'FOUND|'+$p[0]} else {'NO'}",
                timeout=120)
            if (out2 or "").strip().startswith("FOUND|"):
                exe = (out2 or "").strip().split('|',1)[1].strip()
                self.log(f"[{label}] EarnApp terdeteksi terpasang: {exe}")
                earn_proc = str(cfg.get("earnapp_proc", "earnapp.exe") or "earnapp.exe")
                running, detail = self._guest_process_running(vmrun, vmx, user, pwd, earn_proc)
                if not running:
                    self.log(f"[{label}] Mencoba start EarnApp setelah install...")
                    rc_s, out_s = self._guest_start_program(vmrun, vmx, user, pwd, exe)
                    self.log(f"[{label}] start EarnApp rc={rc_s} {(out_s or '')[:200]}")
                    if rc_s != 0:
                        rc_s2, out_s2 = self._guest_start_program_via_cmd(vmrun, vmx, user, pwd, exe)
                        self.log(f"[{label}] fallback start EarnApp rc={rc_s2} {(out_s2 or '')[:200]}")
                else:
                    self.log(f"[{label}] EarnApp sudah running: {detail[:160]}")
                return True
            running, detail = self._guest_process_running(vmrun, vmx, user, pwd, earn_proc)
            if running:
                self.log(f"[{label}] EarnApp process terdeteksi setelah install: {detail[:160]}")
                return True
            self.log(f"[{label}] Menunggu instalasi EarnApp selesai ({i+1}/{max(6,tries)})...")
        self.log(f"[{label}] WARNING: Installer dijalankan, tapi EarnApp belum terdeteksi terpasang (mungkin installer butuh klik Next manual / UAC).")
        return False

    def _guest_check_and_start_apps(self, vmrun: str, vmx: str, cfg: dict, vm_label: str = ""):
        label = vm_label or vm_name(vmx)
        user = str(cfg.get("guest_user", "") or "").strip()
        pwd = str(cfg.get("guest_pass", "") or "")
        if not user:
            self.log(f"[{label}] Guest check skip: guest user kosong.")
            return
        prox_proc = str(cfg.get("proxifier_proc", "Proxifier.exe") or "Proxifier.exe").strip()
        prox_path = str(cfg.get("proxifier_path", "") or "").strip().strip('"')
        earn_proc = str(cfg.get("earnapp_proc", "earnapp.exe") or "earnapp.exe").strip()
        earn_path = str(cfg.get("earnapp_path", "") or "").strip().strip('"')
        wait_sec = max(5, int(cfg.get("guest_wait_sec", 45) or 45))
        poll_sec = max(2, int(cfg.get("guest_poll_sec", 5) or 5))
        tries = max(1, int(cfg.get("guest_poll_tries", 24) or 24))

        self.log(f"[{label}] Tunggu {wait_sec}s sebelum cek guest apps...")
        time.sleep(wait_sec)

        # Wait for VMware Tools / guest auth
        ready = False
        for i in range(tries):
            rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, ["listProcessesInGuest", vmx], timeout=60)
            if rc == 0:
                ready = True
                break
            self.log(f"[{label}] Guest belum siap ({i+1}/{tries}): {out[:180]}")
            time.sleep(poll_sec)
        if not ready:
            self.log(f"[{label}] GAGAL: guest tidak siap / kredensial/VMware Tools bermasalah.")
            return

        # 1) Proxifier must be running first
        prox_running, detail = self._guest_process_running(vmrun, vmx, user, pwd, prox_proc)
        if prox_running:
            self.log(f"[{label}] Proxifier sudah running: {detail[:160]}")
        else:
            if prox_path:
                self.log(f"[{label}] Proxifier belum running, mencoba start: {prox_path}")
                rc, out = self._guest_start_program(vmrun, vmx, user, pwd, prox_path)
                self.log(f"[{label}] start Proxifier rc={rc} {(out or '')[:200]}")
                if rc != 0:
                    self.log(f"[{label}] Fallback start Proxifier via PowerShell Start-Process...")
                    rc2, out2 = self._guest_start_program_via_cmd(vmrun, vmx, user, pwd, prox_path)
                    self.log(f"[{label}] fallback Proxifier rc={rc2} {(out2 or '')[:200]}")
                # wait for proxifier
                for i in range(tries):
                    time.sleep(poll_sec)
                    prox_running, detail = self._guest_process_running(vmrun, vmx, user, pwd, prox_proc)
                    if prox_running:
                        self.log(f"[{label}] Proxifier terdeteksi running: {detail[:160]}")
                        break
                    self.log(f"[{label}] Menunggu Proxifier ({i+1}/{tries})...")
            else:
                self.log(f"[{label}] Proxifier belum running dan path kosong. Tidak bisa auto-start Proxifier.")

        if not prox_running:
            self.log(f"[{label}] STOP: EarnApp tidak dijalankan karena Proxifier belum terdeteksi running.")
            return

        # 2) EarnApp only after Proxifier running
        earn_running, detail = self._guest_process_running(vmrun, vmx, user, pwd, earn_proc)
        if earn_running:
            self.log(f"[{label}] EarnApp sudah running: {detail[:160]}")
            return
        if not earn_path:
            self.log(f"[{label}] EarnApp belum running dan path kosong. Isi 'EarnApp path' untuk auto-start.")
            return
        self.log(f"[{label}] EarnApp belum running, Proxifier sudah running -> start EarnApp: {earn_path}")
        rc, out = self._guest_start_program(vmrun, vmx, user, pwd, earn_path)
        self.log(f"[{label}] start EarnApp rc={rc} {(out or '')[:300]}")
        if rc != 0:
            self.log(f"[{label}] Fallback start EarnApp via PowerShell Start-Process...")
            rc2, out2 = self._guest_start_program_via_cmd(vmrun, vmx, user, pwd, earn_path)
            self.log(f"[{label}] fallback EarnApp rc={rc2} {(out2 or '')[:300]}")
        for i in range(max(3, tries // 2)):
            time.sleep(poll_sec)
            earn_running, detail = self._guest_process_running(vmrun, vmx, user, pwd, earn_proc)
            if earn_running:
                self.log(f"[{label}] EarnApp terdeteksi running: {detail[:160]}")
                return
            self.log(f"[{label}] Menunggu EarnApp ({i+1}/{max(3, tries//2)})...")
        self.log(f"[{label}] WARNING: EarnApp belum terdeteksi running setelah start. Cek path/proses/EarnApp terinstall/UAC.")

    # ---------------- Deploy / UUID tab ----------------
    def _build_deploy_tab(self):
        main = ttk.Frame(self.deploy_tab)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        info = ttk.LabelFrame(main, text="One-Click Deploy (Guest Windows VM)")
        info.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        ttk.Label(info, text="Deploy Proxifier + profile .ppx + EarnApp ke VM terpilih (vmrun guest). Aman: tidak auto-pair/link akun. UUID hanya dibaca read-only dari instalasi EarnApp resmi.", wraplength=980, justify="left").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        form = ttk.LabelFrame(main, text="Input")
        form.grid(row=1, column=0, sticky="ew", padx=8, pady=6)
        form.columnconfigure(1, weight=1); form.columnconfigure(4, weight=1)
        self.deploy_ppx_var = tk.StringVar(value=str(self.cfg.get("deploy_proxifier_profile_host", "")))
        self.deploy_proxifier_installer_var = tk.StringVar(value=str(self.cfg.get("deploy_proxifier_installer_host", "")))
        self.deploy_proxifier_dest_var = tk.StringVar(value=str(self.cfg.get("deploy_proxifier_dest_dir", r"C:\Program Files\Proxifier")))
        self.deploy_proxifier_args_var = tk.StringVar(value=str(self.cfg.get("deploy_proxifier_silent_args", "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /SP-")))
        self.deploy_earnapp_url_var = tk.StringVar(value=str(self.cfg.get("deploy_earnapp_url", "https://earnapp.com/dashboard/download/win")))
        self.deploy_earnapp_guest_var = tk.StringVar(value=str(self.cfg.get("deploy_earnapp_installer_guest", r"C:\Users\Public\Downloads\earnapp-setup.exe")))
        self.deploy_earnapp_args_var = tk.StringVar(value=str(self.cfg.get("deploy_earnapp_silent_args", "/S")))
        self.deploy_earnapp_autostart_var = tk.BooleanVar(value=bool(self.cfg.get("deploy_earnapp_autostart", True)))
        self.deploy_export_var = tk.StringVar(value=str(self.cfg.get("deploy_link_export_path", os.path.join(ROOT, "earnapp-links.csv"))))
        pad = {"padx": 6, "pady": 4}
        ttk.Label(form, text="Profile Proxifier (.ppx) di host").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_ppx_var).grid(row=0, column=1, columnspan=4, sticky="ew", **pad)
        ttk.Button(form, text="Browse", command=self.browse_ppx).grid(row=0, column=5, sticky="w", **pad)
        ttk.Label(form, text="Installer Proxifier.exe (opsional)").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_proxifier_installer_var).grid(row=1, column=1, columnspan=4, sticky="ew", **pad)
        ttk.Button(form, text="Browse", command=self.browse_proxifier_installer).grid(row=1, column=5, sticky="w", **pad)
        ttk.Label(form, text="Silent args Proxifier").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_proxifier_args_var).grid(row=2, column=1, columnspan=2, sticky="ew", **pad)
        ttk.Label(form, text="Dest dir guest").grid(row=2, column=3, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_proxifier_dest_var).grid(row=2, column=4, columnspan=2, sticky="ew", **pad)
        ttk.Label(form, text="EarnApp download URL").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_earnapp_url_var).grid(row=3, column=1, columnspan=4, sticky="ew", **pad)
        ttk.Label(form, text="EarnApp installer path (guest)").grid(row=4, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_earnapp_guest_var).grid(row=4, column=1, columnspan=2, sticky="ew", **pad)
        ttk.Label(form, text="Args").grid(row=4, column=3, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_earnapp_args_var, width=12).grid(row=4, column=4, sticky="w", **pad)
        ttk.Checkbutton(form, text="Auto-start EarnApp setelah deploy", variable=self.deploy_earnapp_autostart_var).grid(row=4, column=5, sticky="w", **pad)
        ttk.Label(form, text="Export UUID/link CSV").grid(row=5, column=0, sticky="w", **pad)
        ttk.Entry(form, textvariable=self.deploy_export_var).grid(row=5, column=1, columnspan=4, sticky="ew", **pad)
        ttk.Button(form, text="Browse", command=self.browse_export_links).grid(row=5, column=5, sticky="w", **pad)
        actions = ttk.Frame(main); actions.grid(row=2, column=0, sticky="ew", padx=8, pady=6)
        for i in range(6): actions.columnconfigure(i, weight=1)
        ttk.Button(actions, text="Gunakan VM terpilih (Power tab)", command=self.select_deploy_from_power).grid(row=0, column=0, sticky="ew", padx=4, pady=3)
        ttk.Button(actions, text="Deploy Proxifier+EarnApp (Terpilih)", command=self.deploy_selected_vms).grid(row=0, column=1, sticky="ew", padx=4, pady=3)
        ttk.Button(actions, text="Cek Status + UUID (Terpilih)", command=self.collect_uuid_selected).grid(row=0, column=2, sticky="ew", padx=4, pady=3)
        ttk.Button(actions, text="Deploy + Cek UUID (Terpilih)", command=self.deploy_and_collect_selected).grid(row=0, column=3, sticky="ew", padx=4, pady=3)
        ttk.Button(actions, text="Export CSV", command=self.export_uuid_rows).grid(row=0, column=4, sticky="ew", padx=4, pady=3)
        ttk.Button(actions, text="Copy Link Terpilih", command=self.copy_selected_uuid_link).grid(row=0, column=5, sticky="ew", padx=4, pady=3)
        listf = ttk.LabelFrame(main, text="Hasil Deploy / UUID (pilih VM di Power tab dulu)")
        listf.grid(row=3, column=0, sticky="nsew", padx=8, pady=6)
        main.rowconfigure(3, weight=1); listf.rowconfigure(0, weight=1); listf.columnconfigure(0, weight=1)
        cols = ("vm", "proxifier", "earnapp", "uuid", "link", "status")
        self.deploy_tree = ttk.Treeview(listf, columns=cols, show="headings", selectmode="extended", height=10)
        for c, w in [("vm",180),("proxifier",90),("earnapp",90),("uuid",260),("link",360),("status",220)]:
            self.deploy_tree.heading(c, text=c.upper()); self.deploy_tree.column(c, width=w, anchor="w")
        y = ttk.Scrollbar(listf, orient="vertical", command=self.deploy_tree.yview)
        x = ttk.Scrollbar(listf, orient="horizontal", command=self.deploy_tree.xview)
        self.deploy_tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        self.deploy_tree.grid(row=0, column=0, sticky="nsew"); y.grid(row=0, column=1, sticky="ns"); x.grid(row=1, column=0, sticky="ew")
        self.deploy_rows = {}
        ttk.Label(main, text="Catatan: deploy butuh VMware Tools + guest user/pass (isi di tab Power). EarnApp linking ke akun tetap manual (buka link).", foreground="#93c5fd").grid(row=4, column=0, sticky="w", padx=10, pady=(0,8))

    def select_deploy_from_power(self):
        targets = self._selected_vm_records(only_power=False)
        if not targets:
            targets = [v for v in self.vms if not v.get("excluded")]
        if not targets:
            messagebox.showinfo("Deploy", "Belum ada VM. Scan VM dulu di tab Power."); return
        for v in targets:
            key = norm_path(v["vmx"])
            self.deploy_rows[key] = {"vm": v["name"], "vmx": v["vmx"], "proxifier":"", "earnapp":"", "uuid":"", "link":"", "status":"Siap"}
        self._refresh_deploy_tree(); self.log(f"Deploy target: {len(targets)} VM.")

    def _refresh_deploy_tree(self):
        if not hasattr(self, "deploy_tree"): return
        for i in self.deploy_tree.get_children(): self.deploy_tree.delete(i)
        for key, row in self.deploy_rows.items():
            self.deploy_tree.insert("", "end", iid=key, values=(row.get("vm",""), row.get("proxifier",""), row.get("earnapp",""), row.get("uuid",""), row.get("link",""), row.get("status","")))

    def _set_deploy_row(self, vmx, **updates):
        key = norm_path(vmx)
        row = self.deploy_rows.get(key) or {"vm": vm_name(vmx), "vmx": vmx, "proxifier":"", "earnapp":"", "uuid":"", "link":"", "status":""}
        row.update(updates); self.deploy_rows[key] = row
        def ui(): self._refresh_deploy_tree()
        self.after(0, ui)

    def _ensure_guest_creds(self, cfg):
        user = str(cfg.get("guest_user", "") or "").strip(); pwd = str(cfg.get("guest_pass", "") or "")
        if not user:
            messagebox.showwarning("Guest credential", "Isi guest user/pass di tab Power / Start VMs dulu (butuh VMware Tools)."); return None
        return user, pwd

    def _ps_quote(self, s: str) -> str:
        return "'" + str(s).replace("'", "''") + "'"

    def _guest_deploy_one(self, vmrun: str, vmx: str, cfg: dict):
        label = vm_name(vmx)
        creds = self._ensure_guest_creds(cfg)
        if not creds: return
        user, pwd = creds
        self._set_deploy_row(vmx, vm=label, status="Menunggu guest siap...")
        if not self._wait_for_guest_ready(vmrun, vmx, user, pwd, max(3, int(cfg.get("guest_poll_tries", 24) or 24)), max(2,int(cfg.get("guest_poll_sec",5) or 5)), label):
            self._set_deploy_row(vmx, status="Guest tidak siap / kredensial salah / VMware Tools off"); return

        ppx_host = str(cfg.get("deploy_proxifier_profile_host", "") or "").strip()
        prox_installer = str(cfg.get("deploy_proxifier_installer_host", "") or "").strip()
        prox_args = str(cfg.get("deploy_proxifier_silent_args", "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /SP-") or "")
        if ppx_host and os.path.isfile(ppx_host):
            guest_ppx = r"C:\Windows\Temp\BC.ppx"
            self._set_deploy_row(vmx, proxifier="copy profile", status="Copy profile .ppx ke guest...")
            rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, ["CopyFileFromHostToGuest", vmx, ppx_host, guest_ppx], timeout=120)
            self.log(f"[{label}] copy ppx rc={rc} {(out or '')[:180]}")
            if rc == 0:
                ps = r'''
 = "C:\Windows\Temp\BC.ppx"
 = @("C:\ProgramData\Proxifier\Default.ppx","C:\Users\Administrator\AppData\Roaming\Proxifier4\Profiles\Default.ppx","C:\Users\Administrator\AppData\Roaming\Proxifier\Profiles\Default.ppx")
foreach( in ){ New-Item -ItemType Directory -Force -Path (Split-Path  -Parent) | Out-Null; Copy-Item   -Force; "COPIED|" }
 = @("C:\Program Files\Proxifier\Proxifier.exe","C:\Program Files (x86)\Proxifier\Proxifier.exe")
 =  | Where-Object { Test-Path  } | Select-Object -First 1
if(){ try { Start-Process -FilePath  -ArgumentList ('"' +  + '" silent-load') -ErrorAction Stop | Out-Null; "LOADED|" } catch { try { Start-Process -FilePath  -ErrorAction Stop | Out-Null; "STARTED|" } catch { "START_FAIL|" + .Exception.Message } } } else { "NO_EXE" }
'''
                rc2, out2 = self._guest_run_powershell(vmrun, vmx, user, pwd, ps, timeout=180)
                self.log(f"[{label}] deploy ppx rc={rc2} {(out2 or '')[:220]}")
                self._set_deploy_row(vmx, proxifier="profile OK" if rc2 == 0 else f"profile rc={rc2}")
            else:
                self._set_deploy_row(vmx, proxifier="copy gagal")
        else:
            self._set_deploy_row(vmx, proxifier="skip (ppx kosong)")

        if prox_installer and os.path.isfile(prox_installer):
            guest_inst = r"C:\Windows\Temp\ProxifierSetup.exe"
            self._set_deploy_row(vmx, status="Copy installer Proxifier ke guest...")
            rc, out = self._vmrun_guest(vmrun, vmx, user, pwd, ["CopyFileFromHostToGuest", vmx, prox_installer, guest_inst], timeout=300)
            self.log(f"[{label}] copy proxifier installer rc={rc} {(out or '')[:180]}")
            if rc == 0:
                ps = " = 'C:\\Windows\\Temp\\ProxifierSetup.exe'\n = Start-Process -FilePath  -ArgumentList " + self._ps_quote(prox_args) + " -Wait -PassThru\n\"EXIT|\" + .ExitCode\n"
                rc2, out2 = self._guest_run_powershell(vmrun, vmx, user, pwd, ps, timeout=600)
                self.log(f"[{label}] install proxifier rc={rc2} {(out2 or '')[:200]}")
                prev = self.deploy_rows.get(norm_path(vmx),{}).get('proxifier','')
                self._set_deploy_row(vmx, proxifier=(prev + " +install").strip())

        ea_url = str(cfg.get("deploy_earnapp_url", "https://earnapp.com/dashboard/download/win") or "https://earnapp.com/dashboard/download/win")
        ea_guest = str(cfg.get("deploy_earnapp_installer_guest", r"C:\Users\Public\Downloads\earnapp-setup.exe") or r"C:\Users\Public\Downloads\earnapp-setup.exe")
        ea_args = str(cfg.get("deploy_earnapp_silent_args", "/S") or "/S")
        autostart = bool(cfg.get("deploy_earnapp_autostart", True))
        self._set_deploy_row(vmx, status="Cek/Install EarnApp...")
        ps = "Continue='SilentlyContinue'\n"
        ps += " = " + self._ps_quote(ea_url) + "\n"
        ps += " = " + self._ps_quote(ea_guest) + "\n"
        ps += r'$cands = @($env:ProgramFiles\EarnApp\earnapp.exe, ${env:ProgramFiles(x86)}\EarnApp\earnapp.exe, $env:LOCALAPPDATA\Programs\EarnApp\earnapp.exe, $env:LOCALAPPDATA\EarnApp\earnapp.exe)' + "\n"
        ps += " =  | Where-Object { Test-Path  } | Select-Object -First 1\n"
        ps += "if(-not ){ try { New-Item -ItemType Directory -Force -Path (Split-Path  -Parent) | Out-Null; Invoke-WebRequest -Uri  -OutFile  -UseBasicParsing; \"DOWNLOADED|\";  = Start-Process -FilePath  -ArgumentList " + self._ps_quote(ea_args) + " -Wait -PassThru; \"EXIT|\" + .ExitCode } catch { \"DL_FAIL|\" + .Exception.Message };  =  | Where-Object { Test-Path  } | Select-Object -First 1 }\n"
        ps += "if(){ \"FOUND|\" } else { \"NOT_FOUND\" }\n"
        rc, out = self._guest_run_powershell(vmrun, vmx, user, pwd, ps, timeout=900)
        self.log(f"[{label}] earnapp install rc={rc} {(out or '')[:260]}")
        earn_found = None
        for line in (out or "").splitlines():
            if line.strip().startswith("FOUND|"): earn_found = line.strip().split("|",1)[1].strip()
        if earn_found:
            self._set_deploy_row(vmx, earnapp="installed")
            if autostart:
                ps2 = " = " + self._ps_quote(earn_found) + "\n"
                ps2 += " = Get-Process -Name earnapp -ErrorAction SilentlyContinue\n"
                ps2 += "if(-not ){ try { Start-Process -FilePath  -ErrorAction Stop | Out-Null; \"STARTED\" } catch { \"START_FAIL|\" + .Exception.Message } } else { \"ALREADY_RUNNING\" }\n"
                rc2, out2 = self._guest_run_powershell(vmrun, vmx, user, pwd, ps2, timeout=120)
                self.log(f"[{label}] earnapp start rc={rc2} {(out2 or '')[:180]}")
        else:
            self._set_deploy_row(vmx, earnapp="download/install gagal" if "DL_FAIL|" in (out or "") else "belum terdeteksi")

        self._set_deploy_row(vmx, status="Ambil status/UUID...")
        self._collect_uuid_one(vmrun, vmx, cfg)

    def _collect_uuid_one(self, vmrun: str, vmx: str, cfg: dict):
        label = vm_name(vmx)
        creds = self._ensure_guest_creds(cfg)
        if not creds: return
        user, pwd = creds
        ps = r'''
 = @(Get-Process -Name Proxifier -ErrorAction SilentlyContinue).Count
 = @(Get-Process -Name earnapp -ErrorAction SilentlyContinue).Count
"PROX|" + 
"EARN|" + 
 = @()
foreach( in @(C:\Users\Administrator\AppData\Roaming,C:\Users\Administrator\AppData\Local,C:\ProgramData)){
  if( -and (Test-Path )){
    Get-ChildItem -Path (Join-Path  'EarnApp*') -Recurse -File -ErrorAction SilentlyContinue |
      Where-Object { .Length -lt 5MB -and .Extension -in '.json','.txt','.log','.conf','.xml','.settings','.ini' } |
      ForEach-Object {  += .FullName }
  }
}
=; =
foreach( in ( | Select-Object -Unique)){
  try {
     = Get-Content -Path  -Raw -ErrorAction Stop
     = [regex]::Match(,'(?i)(sdk-node-[a-f0-9]{32})')
    if(-not .Success){  = [regex]::Match(,'(?i)\b([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})\b') }
    if(.Success){ =.Groups[1].Value; =; break }
  } catch {}
}
if(){ "UUID|"; "SRC|" } else { "UUID|" }
'''
        rc, out = self._guest_run_powershell(vmrun, vmx, user, pwd, ps, timeout=240)
        prox = earn = uuid = ""
        for line in (out or "").splitlines():
            line=line.strip()
            if line.startswith("PROX|"): prox = "running" if line.split("|",1)[1].strip() not in ("0","") else "stopped"
            elif line.startswith("EARN|"): earn = "running" if line.split("|",1)[1].strip() not in ("0","") else "stopped"
            elif line.startswith("UUID|"): uuid = line.split("|",1)[1].strip()
        link = f"https://earnapp.com/dashboard/link/{uuid}" if uuid else ""
        status = "OK" if uuid else "UUID belum ditemukan (pastikan EarnApp sudah terinstall/login resmi)"
        if rc != 0 and not (prox or earn or uuid):
            status = f"Gagal baca guest (rc={rc})"
        self._set_deploy_row(vmx, vm=label, proxifier=prox or self.deploy_rows.get(norm_path(vmx),{}).get('proxifier',''), earnapp=earn or self.deploy_rows.get(norm_path(vmx),{}).get('earnapp',''), uuid=uuid, link=link, status=status)
        self.log(f"[{label}] status prox={prox or '-'} earn={earn or '-'} uuid={(uuid[:12]+'...') if uuid else '-'}")

    def deploy_selected_vms(self):
        self.save_ui_config_quiet(); cfg = self.ui_cfg()
        if not self._ensure_guest_creds(cfg): return
        targets = self._selected_vm_records(only_power=False)
        if not targets:
            messagebox.showinfo("Deploy", "Pilih VM di tab Power / Start VMs dulu (boleh multi-select)."); return
        vmrun = self._get_vmrun()
        if not vmrun: return
        self.select_deploy_from_power()
        def work():
            for v in targets:
                try: self._guest_deploy_one(vmrun, v["vmx"], cfg)
                except Exception as e: self._set_deploy_row(v["vmx"], status=f"ERROR: {e}")
            self.log("Deploy selesai.")
        threading.Thread(target=work, daemon=True).start()

    def collect_uuid_selected(self):
        self.save_ui_config_quiet(); cfg = self.ui_cfg()
        if not self._ensure_guest_creds(cfg): return
        targets = self._selected_vm_records(only_power=False)
        if not targets:
            messagebox.showinfo("UUID", "Pilih VM di tab Power / Start VMs dulu."); return
        vmrun = self._get_vmrun()
        if not vmrun: return
        self.select_deploy_from_power()
        def work():
            for v in targets:
                try:
                    self._set_deploy_row(v["vmx"], status="Ambil status/UUID...")
                    self._collect_uuid_one(vmrun, v["vmx"], cfg)
                except Exception as e: self._set_deploy_row(v["vmx"], status=f"ERROR: {e}")
            self.log("Ambil UUID selesai.")
        threading.Thread(target=work, daemon=True).start()

    def deploy_and_collect_selected(self):
        self.deploy_selected_vms()

    def export_uuid_rows(self):
        if not getattr(self, 'deploy_rows', None):
            messagebox.showinfo("Export", "Belum ada data. Jalankan Deploy / Cek UUID dulu."); return
        path = self.deploy_export_var.get().strip() or os.path.join(ROOT, "earnapp-links.csv")
        os.makedirs(os.path.dirname(path) or ROOT, exist_ok=True)
        rows = list(self.deploy_rows.values())
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["vm","vmx","proxifier","earnapp","uuid","link","status"])
            w.writeheader()
            for r in rows: w.writerow({k:r.get(k,"") for k in w.fieldnames})
        self.log(f"Export UUID/link: {path}"); messagebox.showinfo("Export", f"Disimpan: {path}")

    def copy_selected_uuid_link(self):
        sel = None
        if hasattr(self, 'deploy_tree'):
            items = self.deploy_tree.selection()
            if items: sel = self.deploy_rows.get(items[0])
        if not sel:
            messagebox.showinfo("Copy", "Pilih baris hasil dulu di tabel Deploy/UUID."); return
        link = sel.get('link') or (f"https://earnapp.com/dashboard/link/{sel.get('uuid')}" if sel.get('uuid') else "")
        if not link:
            messagebox.showinfo("Copy", "UUID/link belum ada untuk baris ini."); return
        self.clipboard_clear(); self.clipboard_append(link); self.log(f"Link disalin: {link}")

if __name__ == "__main__":
    ensure_manifest()
    app = App()
    app.mainloop()


