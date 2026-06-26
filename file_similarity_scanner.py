"""
File Similarity Scanner v2.1
按文件名相似度自动找出所有硬盘中的相似文件组
支持 Everything 秒级扫描 + 本机遍历两种模式，可暂停/继续/部分导出
Portable Windows GUI .exe — 无网络依赖，双击即用
"""
import os
import sys
import string
import ctypes
import threading
import time
import difflib
import csv
import subprocess
from collections import defaultdict
from abc import ABC, abstractmethod
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

SKIP_DIRS = {
    "$Recycle.Bin", "System Volume Information", "Recovery",
    "MSOCache", "Config.Msi", "Windows.old", "node_modules",
    ".git", ".svn", "__pycache__", ".idea", ".vscode"
}
BIGRAM_OVERLAP_MIN = 0.2
MIN_NAME_LEN = 2


# ------------------------------------------------------------
# Utility
# ------------------------------------------------------------
def get_available_drives():
    drives = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for letter in string.ascii_uppercase:
        if bitmask & 1:
            dp = f"{letter}:\\"
            try:
                dt = ctypes.windll.kernel32.GetDriveTypeW(dp)
                if dt in (2, 3, 4):
                    label = {2: "U盘", 3: "本地", 4: "网络"}.get(dt, "")
                    drives.append((dp, label))
            except Exception:
                pass
        bitmask >>= 1
    return drives


def should_skip_dir(dirname):
    return dirname.startswith(".") or dirname in SKIP_DIRS


def find_es_exe():
    """Detect es.exe from bundled file or Everything installation. Returns full path or None."""
    candidates = []

    if getattr(sys, 'frozen', False):
        bundled = os.path.join(sys._MEIPASS, 'es.exe')
        candidates.append(bundled)

    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'es.exe'))

    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for subkey in (r"Software\voidtools\Everything",
                           r"Software\WOW6432Node\voidtools\Everything",
                           r"Software\voidtools\Everything 1.5a",
                           r"Software\WOW6432Node\voidtools\Everything 1.5a"):
                try:
                    key = winreg.OpenKey(root, subkey)
                    install_path, _ = winreg.QueryValueEx(key, "")
                    winreg.CloseKey(key)
                    if install_path:
                        candidates.append(os.path.join(install_path, "es.exe"))
                except OSError:
                    pass
    except Exception:
        pass

    for env_var in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)",
                    "ProgramData", "APPDATA"):
        base = os.environ.get(env_var, "")
        if not base:
            continue
        if env_var == "LOCALAPPDATA":
            candidates.append(os.path.join(base, r"Microsoft\WindowsApps\es.exe"))
        elif env_var == "APPDATA":
            candidates.append(os.path.join(base, "Everything", "es.exe"))
        elif env_var == "ProgramData":
            candidates.append(os.path.join(base, "Everything", "es.exe"))
        else:
            candidates.append(os.path.join(base, "Everything", "es.exe"))

    for home_path in (os.environ.get("USERPROFILE", ""), os.environ.get("HOMEDRIVE", "") + os.environ.get("HOMEPATH", "")):
        if home_path:
            candidates.append(os.path.join(home_path, "scoop", "shims", "es.exe"))
            candidates.append(os.path.join(home_path, "scoop", "apps", "everything", "current", "es.exe"))
            candidates.append(os.path.join(home_path, "Everything", "es.exe"))

    for p in os.environ.get("PATH", "").split(";"):
        p = p.strip()
        if p:
            candidates.append(os.path.join(p, "es.exe"))

    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def find_everything_exe():
    """Detect Everything.exe path. Returns full path or None."""
    candidates = []
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for subkey in (r"Software\voidtools\Everything",
                           r"Software\WOW6432Node\voidtools\Everything",
                           r"Software\voidtools\Everything 1.5a",
                           r"Software\WOW6432Node\voidtools\Everything 1.5a"):
                try:
                    key = winreg.OpenKey(root, subkey)
                    install_path, _ = winreg.QueryValueEx(key, "")
                    winreg.CloseKey(key)
                    if install_path:
                        candidates.append(install_path)
                except OSError:
                    pass
    except Exception:
        pass

    for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA"):
        base = os.environ.get(env_var, "")
        if not base:
            continue
        if env_var == "APPDATA":
            candidates.append(os.path.join(base, "Everything"))
        elif env_var == "ProgramData":
            candidates.append(os.path.join(base, "Everything"))
        else:
            candidates.append(os.path.join(base, "Everything"))

    for home_path in (os.environ.get("USERPROFILE", ""),
                      os.environ.get("HOMEDRIVE", "") + os.environ.get("HOMEPATH", "")):
        if home_path:
            candidates.append(os.path.join(home_path, "scoop", "apps", "everything", "current"))
            candidates.append(os.path.join(home_path, "Everything"))

    for d in candidates:
        p = os.path.join(d, "Everything.exe")
        if os.path.isfile(p):
            return p
    return None


def get_everything_version(es_exe_path):
    """Get Everything version string via es.exe.
    Returns (version_string, message) if running, None if not."""
    if not es_exe_path or not os.path.isfile(es_exe_path):
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    try:
        r = subprocess.run([es_exe_path, "-get-everything-version"],
                           capture_output=True, text=True, timeout=5, startupinfo=si)
        output = (r.stdout.strip() + " " + r.stderr.strip()).strip()
        if r.returncode == 0 and output:
            return output
        if output and "not running" not in output.lower():
            return output
    except Exception:
        pass
    return None


def test_everything_running(es_exe_path):
    """Quickly test if Everything is actually running via es.exe IPC."""
    if not es_exe_path or not os.path.isfile(es_exe_path):
        return False
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    try:
        r = subprocess.run([es_exe_path, "-get-total-size", "*"],
                           capture_output=True, text=True, timeout=5, startupinfo=si)
        return r.returncode == 0
    except Exception:
        return False


def send_to_recycle_bin(filepaths):
    """Send files to Windows Recycle Bin. Returns True on success."""
    if not filepaths:
        return False
    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_bool),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]
    FO_DELETE = 3
    FOF_ALLOWUNDO = 0x40
    FOF_SILENT = 0x4
    FOF_NOCONFIRMATION = 0x10

    paths = '\0'.join(filepaths) + '\0\0'
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = paths
    op.fFlags = FOF_ALLOWUNDO | FOF_SILENT | FOF_NOCONFIRMATION

    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return result == 0 and not op.fAnyOperationsAborted


# ------------------------------------------------------------
# Union-Find
# ------------------------------------------------------------
class UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, x, y):
        px, py = self.find(x), self.find(y)
        if px == py:
            return
        if self.rank[px] < self.rank[py]:
            self.parent[px] = py
        elif self.rank[px] > self.rank[py]:
            self.parent[py] = px
        else:
            self.parent[py] = px
            self.rank[px] += 1


# ------------------------------------------------------------
# FileProvider — abstract base
# ------------------------------------------------------------
class FileProvider(ABC):
    def __init__(self):
        self._paused = threading.Event()
        self._paused.set()

    @abstractmethod
    def scan(self, drives, ext_filter, progress_cb, done_cb):
        ...

    @abstractmethod
    def stop(self):
        ...

    def pause(self):
        self._paused.clear()

    def resume(self):
        self._paused.set()

    def _check_pause(self):
        self._paused.wait()

    @property
    @abstractmethod
    def name(self):
        ...

    def open_in_provider(self, filepath):
        pass


# ------------------------------------------------------------
# NativeProvider — os.scandir recursive walk
# ------------------------------------------------------------
class NativeProvider(FileProvider):
    def __init__(self):
        super().__init__()
        self.entries = []
        self.scanning = False
        self.lock = threading.Lock()
        self.total_files = 0

    @property
    def name(self):
        return "本机遍历"

    def scan(self, drives, ext_filter, progress_cb, done_cb):
        self.entries = []
        self.scanning = True
        self.total_files = 0
        self._paused.set()

        exts = None
        if ext_filter.strip():
            exts = {e.strip().lower() for e in ext_filter.split(",") if e.strip()}

        def worker():
            total = len(drives)
            for idx, dp in enumerate(drives):
                if not self.scanning:
                    break
                progress_cb(f"扫描 {dp} ({idx+1}/{total})", int(idx / total * 100))
                self._walk(dp, exts)
            if self.scanning:
                progress_cb(f"扫描完成 — 共 {self.total_files:,} 个文件", 100)
                done_cb(self.entries)

        threading.Thread(target=worker, daemon=True).start()

    def _walk(self, root_dir, exts):
        try:
            for entry in os.scandir(root_dir):
                if not self.scanning:
                    return
                self._check_pause()
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not should_skip_dir(entry.name):
                            self._walk(entry.path, exts)
                    elif entry.is_file(follow_symlinks=False):
                        fname = entry.name
                        _, ext = os.path.splitext(fname)
                        ext = ext.lower()
                        if exts and ext not in exts:
                            continue
                        if len(fname) >= MIN_NAME_LEN:
                            with self.lock:
                                self.entries.append((fname, entry.path, ext))
                                self.total_files += 1
                except (PermissionError, OSError):
                    pass
        except (PermissionError, OSError):
            pass

    def stop(self):
        self.scanning = False


# ------------------------------------------------------------
# EverythingProvider — es.exe MFT query
# ------------------------------------------------------------
class EverythingProvider(FileProvider):
    def __init__(self, es_exe_path):
        super().__init__()
        self.es_path = es_exe_path
        self.scanning = False
        self._process = None
        self._everything_exe = find_everything_exe()

    @property
    def name(self):
        return "Everything"

    def scan(self, drives, ext_filter, progress_cb, done_cb):
        self.scanning = True
        self._paused.set()

        def worker():
            entries = []
            try:
                if ext_filter.strip():
                    exts = {e.strip().lower().lstrip(".") for e in ext_filter.split(",") if e.strip()}
                    query = "ext:" + ";".join(sorted(exts)) if exts else "*"
                else:
                    query = "*"

                drive_prefixes = tuple(d.upper() for d in drives) if drives else ()

                progress_cb("Everything 查询中...", 10)

                cmd = [self.es_path, "-csv", "-no-header", "-full-path-and-name", query]

                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE

                progress_cb("Everything 读取索引...", 30)
                self._process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    startupinfo=startupinfo,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )

                progress_cb("Everything 解析结果...", 50)
                line_count = 0
                for line in self._process.stdout:
                    if not self.scanning:
                        self._process.terminate()
                        done_cb([])
                        return
                    self._check_pause()
                    line = line.strip().strip('"')
                    if line:
                        if drive_prefixes and not line.upper().startswith(drive_prefixes):
                            continue
                        fname = os.path.basename(line)
                        _, ext = os.path.splitext(fname)
                        ext = ext.lower()
                        if len(fname) >= MIN_NAME_LEN:
                            entries.append((fname, line, ext))
                            line_count += 1
                            if line_count % 50000 == 0:
                                progress_cb(f"Everything 已读取 {line_count:,} 个文件...", 60)

                self._process.wait()
                rc = self._process.returncode
                self._process = None

                if rc == 8:
                    progress_cb("Everything 未运行 — 请先启动 Everything", 0)
                    done_cb([])
                    return
                if rc != 0 and rc is not None:
                    progress_cb(f"es.exe 返回错误码 {rc}", 0)
                    done_cb([])
                    return

                progress_cb(f"Everything 扫描完成 — 共 {len(entries):,} 个文件", 100)
                done_cb(entries)

            except FileNotFoundError:
                progress_cb("未找到 es.exe — 请安装 Everything", 0)
                done_cb([])
            except Exception as e:
                progress_cb(f"Everything 查询失败: {e}", 0)
                done_cb([])

        threading.Thread(target=worker, daemon=True).start()

    def stop(self):
        self.scanning = False
        if self._process and self._process.poll() is None:
            try:
                self._process.terminate()
            except Exception:
                pass

    def open_in_provider(self, filepath):
        if self._everything_exe and os.path.isfile(self._everything_exe):
            parent = os.path.dirname(filepath)
            try:
                subprocess.Popen(
                    [self._everything_exe, "-s", f'parent:"{parent}"'],
                    startupinfo=self._hidden_startupinfo(),
                )
            except Exception:
                os.startfile(os.path.dirname(filepath))
        else:
            os.startfile(os.path.dirname(filepath))

    @staticmethod
    def _hidden_startupinfo():
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_SHOWNORMAL
        return si


# ------------------------------------------------------------
# FileScanner — delegates to active provider
# ------------------------------------------------------------
class FileScanner:
    def __init__(self):
        self.providers = {}
        self._detect_providers()
        self.active_provider = None
        if "Everything" in self.providers:
            self.active_provider = "Everything"
        elif "本机遍历" in self.providers:
            self.active_provider = "本机遍历"

    def _detect_providers(self):
        self.providers["本机遍历"] = NativeProvider()
        es_path = find_es_exe()
        if es_path:
            self.providers["Everything"] = EverythingProvider(es_path)

    def get_provider_names(self):
        return list(self.providers.keys())

    def get_provider_description(self):
        name = self.active_provider
        if name == "Everything" and self.active_provider in self.providers:
            return (name, f"es.exe: {find_es_exe()}")
        return (name, "")

    def set_provider(self, name):
        if name in self.providers:
            self.active_provider = name

    def provider_supports(self, feature):
        if self.active_provider not in self.providers:
            return False
        p = self.providers[self.active_provider]
        return feature == "open_in_provider" and isinstance(p, EverythingProvider)

    def scan(self, drives, ext_filter, progress_cb, done_cb):
        if self.active_provider not in self.providers:
            done_cb([])
            return
        provider = self.providers[self.active_provider]
        provider.scan(drives, ext_filter, progress_cb, done_cb)

    def stop(self):
        for p in self.providers.values():
            p.stop()

    def pause(self):
        for p in self.providers.values():
            p.pause()

    def resume(self):
        for p in self.providers.values():
            p.resume()

    def open_in_provider(self, filepath):
        if self.active_provider in self.providers:
            self.providers[self.active_provider].open_in_provider(filepath)


# ------------------------------------------------------------
# SimilarityMatcher
# ------------------------------------------------------------
class SimilarityMatcher:
    def __init__(self):
        self.running = False
        self._paused = threading.Event()
        self._paused.set()

    def pause(self):
        self._paused.clear()

    def resume(self):
        self._paused.set()

    def _check_pause(self):
        self._paused.wait()

    def stop(self):
        self.running = False

    @staticmethod
    def _bigrams(name):
        stem, _ = os.path.splitext(name)
        return {stem[i:i+2] for i in range(len(stem) - 1)} if len(stem) >= 2 else set()

    @staticmethod
    def _match_group(group, uf, threshold):
        """Bigram-index based matching. Returns pair count."""
        n = len(group)
        if n < 2:
            return 0

        bigram_to_indices = defaultdict(list)
        file_bigrams = []
        for pos, (idx, fname, _fpath) in enumerate(group):
            bg = SimilarityMatcher._bigrams(fname.lower())
            file_bigrams.append(bg)
            for b in bg:
                bigram_to_indices[b].append(pos)

        pairs = 0
        for pos_i in range(n):
            idx_i = group[pos_i][0]
            bg_i = file_bigrams[pos_i]
            if not bg_i:
                continue
            co_counts = defaultdict(int)
            for b in bg_i:
                for pos_j in bigram_to_indices.get(b, ()):
                    if pos_j != pos_i:
                        co_counts[pos_j] += 1

            for pos_j, shared in co_counts.items():
                if pos_j < pos_i:
                    continue
                len_j = len(file_bigrams[pos_j])
                overlap_i = shared / len(bg_i) if bg_i else 0
                overlap_j = shared / len_j if len_j else 0
                if overlap_i < BIGRAM_OVERLAP_MIN or overlap_j < BIGRAM_OVERLAP_MIN:
                    continue
                idx_j = group[pos_j][0]
                fname_i = group[pos_i][1].lower()
                fname_j = group[pos_j][1].lower()
                ratio = difflib.SequenceMatcher(None, fname_i, fname_j).ratio()
                pairs += 1
                if ratio >= threshold:
                    uf.union(idx_i, idx_j)

        return pairs

    def find_groups(self, entries, threshold, progress_cb, done_cb):
        self.running = True
        self._paused.set()

        def worker():
            if not entries:
                done_cb([])
                return
            progress_cb("分组中...", 0)

            by_ext = defaultdict(list)
            for i, (fname, fpath, ext) in enumerate(entries):
                by_ext[ext].append((i, fname, fpath))

            total_groups = sum(1 for g in by_ext.values() if len(g) >= 2)
            processed = 0
            uf = UnionFind(len(entries))
            pair_count = 0

            for ext, group in by_ext.items():
                if not self.running:
                    done_cb([])
                    return
                self._check_pause()
                if len(group) < 2:
                    continue

                pair_count += self._match_group(group, uf, threshold)

                processed += 1
                if total_groups > 0:
                    pct = int(processed / total_groups * 100)
                    progress_cb(f"比对中... {processed}/{total_groups} 组", pct)

            progress_cb("聚类中...", 95)
            clusters = defaultdict(list)
            for i, (fname, fpath, _ext) in enumerate(entries):
                root = uf.find(i)
                clusters[root].append((fname, fpath))

            result = []
            for group in clusters.values():
                if len(group) >= 2:
                    avg_sim = self._avg_similarity(group)
                    result.append((avg_sim, group))
            result.sort(key=lambda x: x[0], reverse=True)

            progress_cb(f"完成 — {len(result):,} 个相似组, {pair_count:,} 次比对", 100)
            done_cb(result)

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _avg_similarity(group):
        fnames = [f[0].lower() for f in group]
        total = 0
        k = 0
        for i in range(len(fnames)):
            for j in range(i + 1, len(fnames)):
                total += difflib.SequenceMatcher(None, fnames[i], fnames[j]).ratio()
                k += 1
        return total / k if k > 0 else 1.0


# ------------------------------------------------------------
# GUI Application
# ------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("文件名相似度扫描器")
        self.geometry("1024x700")
        self.minsize(800, 520)

        self.scanner = FileScanner()
        self.matcher = SimilarityMatcher()
        self.drive_vars = {}
        self.results = []
        self.scan_in_progress = False
        self.paused = False
        self.imported_from_csv = False
        self._scan_start_time = 0
        self._scan_entries = []
        self._match_entries = None
        self._partial_result = None

        self._build_ui()
        self._refresh_drives()
        self._check_everything_status()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ----- UI construction -----
    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")

        # -- Top control frame --
        ctrl = ttk.Frame(self, padding=10)
        ctrl.pack(fill=tk.X)

        # Provider selector + status
        provider_frame = ttk.Frame(ctrl)
        provider_frame.grid(row=0, column=0, columnspan=4, sticky=tk.W, pady=(0, 2))
        ttk.Label(provider_frame, text="扫描方式:", font=("", 9, "bold")).pack(side=tk.LEFT)
        self.provider_var = tk.StringVar()
        provider_names = self.scanner.get_provider_names()
        self.provider_combo = ttk.Combobox(provider_frame, textvariable=self.provider_var,
                                            values=provider_names, state="readonly", width=14)
        self.provider_combo.pack(side=tk.LEFT, padx=5)
        if provider_names:
            self.provider_var.set(self.scanner.active_provider)
        self.provider_combo.bind("<<ComboboxSelected>>", self._on_provider_change)
        self.provider_hint = ttk.Label(provider_frame, text="", foreground="gray")
        self.provider_hint.pack(side=tk.LEFT, padx=10)
        self._update_provider_hint()

        # Everything status line
        self.everything_status_var = tk.StringVar(value="Everything: 检测中...")
        self.everything_status_label = ttk.Label(ctrl, textvariable=self.everything_status_var,
                                                  font=("", 8))
        self.everything_status_label.grid(row=1, column=0, columnspan=4, sticky=tk.W, pady=(0, 6))

        ttk.Label(ctrl, text="盘符选择:", font=("", 10, "bold")).grid(row=2, column=0, sticky=tk.W, pady=(0, 5))
        self.drive_frame = ttk.Frame(ctrl)
        self.drive_frame.grid(row=3, column=0, columnspan=4, sticky=tk.W, pady=(0, 8))

        ttk.Label(ctrl, text="扩展名过滤 (逗号分隔, 空=全部):").grid(row=4, column=0, sticky=tk.W)
        self.ext_entry = ttk.Entry(ctrl, width=40)
        self.ext_entry.grid(row=4, column=1, sticky=tk.W, padx=5)

        ttk.Label(ctrl, text="相似度阈值:").grid(row=5, column=0, sticky=tk.W, pady=(8, 0))
        self.threshold_var = tk.IntVar(value=60)
        self.threshold_scale = ttk.Scale(ctrl, from_=50, to=95, variable=self.threshold_var,
                                          orient=tk.HORIZONTAL, length=200,
                                          command=lambda v: self._update_threshold_label())
        self.threshold_scale.grid(row=5, column=1, sticky=tk.W, padx=5, pady=(8, 0))
        self.threshold_label = ttk.Label(ctrl, text="60%", width=5)
        self.threshold_label.grid(row=5, column=2, sticky=tk.W, pady=(8, 0))

        btn_frame = ttk.Frame(ctrl)
        btn_frame.grid(row=6, column=0, columnspan=4, pady=(12, 0), sticky=tk.W)
        self.scan_btn = ttk.Button(btn_frame, text="开始扫描", command=self._start_scan)
        self.scan_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.pause_btn = ttk.Button(btn_frame, text="暂停", command=self._pause, state=tk.DISABLED)
        self.pause_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.resume_btn = ttk.Button(btn_frame, text="继续", command=self._resume, state=tk.DISABLED)
        self.resume_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.stop_btn = ttk.Button(btn_frame, text="停止", command=self._stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Separator(btn_frame, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=4)
        self.export_btn = ttk.Button(btn_frame, text="导出 CSV", command=self._export_csv, state=tk.DISABLED)
        self.export_btn.pack(side=tk.LEFT, padx=(6, 6))
        self.import_btn = ttk.Button(btn_frame, text="导入 CSV", command=self._import_csv)
        self.import_btn.pack(side=tk.LEFT)

        # -- Status bar --
        status_frame = ttk.Frame(self, padding=(10, 0))
        status_frame.pack(fill=tk.X)
        self.status_var = tk.StringVar(value="就绪 — 选择盘符后点击「开始扫描」")
        self.status_label = ttk.Label(status_frame, textvariable=self.status_var)
        self.status_label.pack(anchor=tk.W)
        self.progress = ttk.Progressbar(status_frame, mode="determinate")
        self.progress.pack(fill=tk.X, pady=(2, 8))

        # -- Results area --
        result_header = ttk.Frame(self, padding=(10, 0))
        result_header.pack(fill=tk.X)
        self.result_count_var = tk.StringVar(value="结果 (0 组)")
        ttk.Label(result_header, textvariable=self.result_count_var, font=("", 10, "bold")).pack(side=tk.LEFT)

        tree_frame = ttk.Frame(self, padding=(10, 0))
        tree_frame.pack(fill=tk.BOTH, expand=True)

        columns = ("filename", "path")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="文件名")
        self.tree.heading("filename", text="文件名")
        self.tree.heading("path", text="路径")
        self.tree.column("#0", width=280, minwidth=150)
        self.tree.column("path", width=520, minwidth=200)
        self.tree.column("filename", width=0, stretch=False)

        vsb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", self._on_tree_double_click)

        # -- Tag for missing files --
        self.tree.tag_configure("missing", foreground="gray")

        # -- Context menu --
        self.ctx_menu = tk.Menu(self, tearoff=0)
        self.ctx_menu.add_command(label="打开文件", command=self._open_file)
        self.ctx_menu.add_command(label="打开所在文件夹", command=self._open_folder)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="复制文件路径", command=self._copy_path)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="删除文件 (移到回收站)", command=self._delete_files)
        self.ctx_menu.add_separator()
        self.ctx_menu.add_command(label="在 Everything 中查看", command=self._open_in_everything)
        self.tree.bind("<Button-3>", self._on_right_click)

        # -- Bottom hint --
        hint = ttk.Frame(self, padding=(10, 6))
        hint.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(hint, text="双击 → 打开文件  |  右键 → 更多操作  |  Ctrl/Shift 多选  |  暂停后可导出部分结果").pack(side=tk.LEFT)

    # ----- Everything status -----
    def _check_everything_status(self):
        """Async check Everything connectivity."""
        def worker():
            es_path = find_es_exe()
            if not es_path:
                self.after(0, lambda: self.everything_status_var.set(
                    "Everything: \u274c es.exe \u4e22\u5931"))
                return
            ver = get_everything_version(es_path)
            if ver:
                self.after(0, lambda: self.everything_status_var.set(
                    f"Everything: \u2705 \u5df2\u8fde\u63a5 ({ver})"))
                return
            if test_everything_running(es_path):
                self.after(0, lambda: self.everything_status_var.set(
                    "Everything: \u2705 \u5df2\u8fde\u63a5"))
            else:
                self.after(0, lambda: self.everything_status_var.set(
                    "Everything: \u274c \u672a\u8fd0\u884c \u2014 \u8bf7\u5148\u542f\u52a8 Everything"))

        threading.Thread(target=worker, daemon=True).start()

    # ----- Provider hint -----
    def _update_provider_hint(self):
        name = self.scanner.active_provider
        if name == "Everything":
            self.provider_hint.config(text="(\u2714 \u5185\u7f6e es.exe)", foreground="green")
        else:
            if "Everything" in self.scanner.get_provider_names():
                self.provider_hint.config(
                    text="\u2139 \u53ef\u5207\u6362\u4e3a Everything \u79d2\u7ea7\u626b\u63cf", foreground="gray")
            else:
                self.provider_hint.config(
                    text="\u2139 \u5185\u7f6e es.exe \u5df2\u5c31\u4f4d \u2014 \u542f\u52a8 Everything \u5373\u53ef\u52a0\u901f", foreground="gray")

    def _on_provider_change(self, event):
        new_provider = self.provider_var.get()
        self.scanner.set_provider(new_provider)
        self._update_provider_hint()

    # ----- Drive checkboxes -----
    def _refresh_drives(self):
        for w in self.drive_frame.winfo_children():
            w.destroy()
        self.drive_vars.clear()
        drives = get_available_drives()
        for dp, label in drives:
            var = tk.BooleanVar(value=(label == "本地"))
            self.drive_vars[dp] = var
            text = f"{dp} ({label})" if label else dp
            cb = ttk.Checkbutton(self.drive_frame, text=text, variable=var)
            cb.pack(side=tk.LEFT, padx=(0, 12))

        sel_frame = ttk.Frame(self.drive_frame)
        sel_frame.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(sel_frame, text="全选", command=self._select_all_drives).pack(side=tk.LEFT, padx=2)
        ttk.Button(sel_frame, text="取消", command=self._deselect_all_drives).pack(side=tk.LEFT, padx=2)

    def _select_all_drives(self):
        for v in self.drive_vars.values():
            v.set(True)

    def _deselect_all_drives(self):
        for v in self.drive_vars.values():
            v.set(False)

    # ----- Threshold label -----
    def _update_threshold_label(self):
        self.threshold_label.config(text=f"{self.threshold_var.get()}%")

    # ----- Scan lifecycle -----
    def _start_scan(self):
        selected = [dp for dp, var in self.drive_vars.items() if var.get()]
        if not selected:
            messagebox.showwarning("提示", "请至少选择一个盘符")
            return
        if self.scan_in_progress:
            return
        self.scan_in_progress = True
        self.paused = False
        self.imported_from_csv = False
        self._scan_start_time = time.time()
        self._scan_entries = []
        self._match_entries = None
        self._partial_result = None
        self._set_ui_state(scanning=True, paused=False)

        self.tree.delete(*self.tree.get_children())
        self.results = []
        self.result_count_var.set("结果 (扫描中...)")

        ext_filter = self.ext_entry.get()
        self.scanner.scan(selected, ext_filter, self._on_progress, self._on_scan_done)

    def _pause(self):
        self.paused = True
        self.scanner.pause()
        self.matcher.pause()
        elapsed = time.time() - self._scan_start_time
        if self._match_entries is not None:
            n = len(self._match_entries)
            self.status_var.set(f"\u23f8 已暂停 — 匹配中, 已扫描 {n:,} 个文件 (用时 {elapsed:.1f}s)")
        else:
            n = self._scan_entries_count()
            self.status_var.set(f"\u23f8 已暂停 — 已扫描 {n:,} 个文件 (用时 {elapsed:.1f}s)")
        self._set_ui_state(scanning=True, paused=True)

    def _resume(self):
        self.paused = False
        self.scanner.resume()
        self.matcher.resume()
        self._scan_start_time = time.time() - (time.time() - self._scan_start_time)
        self.status_var.set("\u25b6 继续扫描...")
        self._set_ui_state(scanning=True, paused=False)

    def _stop(self):
        self.scanner.stop()
        self.matcher.stop()
        self.scan_in_progress = False
        self.paused = False
        self._set_ui_state(scanning=False, paused=False)
        self.status_var.set("已停止")

    def _scan_entries_count(self):
        """Get current count of scanned entries from active provider."""
        name = self.scanner.active_provider
        if name in self.scanner.providers:
            p = self.scanner.providers[name]
            if hasattr(p, 'total_files'):
                return p.total_files
            if hasattr(p, 'entries'):
                return len(p.entries)
        return 0

    def _on_progress(self, msg, pct):
        self.after(0, lambda: self._update_progress(msg, pct))

    def _update_progress(self, msg, pct):
        self.status_var.set(msg)
        if pct is not None:
            self.progress["value"] = pct

    def _on_scan_done(self, entries):
        if not entries:
            self.after(0, lambda: self._finish_scan([]))
            return
        self._match_entries = entries
        threshold = self.threshold_var.get() / 100.0
        self.matcher.find_groups(entries, threshold, self._on_progress, self._on_match_done)

    def _on_match_done(self, groups):
        self.after(0, lambda: self._finish_scan(groups))

    def _finish_scan(self, groups):
        self.results = groups
        self._populate_tree(groups)
        elapsed = time.time() - self._scan_start_time
        if self._match_entries is not None:
            n = len(self._match_entries)
            self.status_var.set(
                f"\u2705 完成 — {n:,} 个文件 \u2192 {len(groups)} 个相似组 (用时 {elapsed:.1f}s)")
        else:
            self.status_var.set(
                f"\u2705 完成 — {len(groups)} 个相似组 (用时 {elapsed:.1f}s)")
        self.result_count_var.set(f"结果 ({len(groups)} 组)")
        self.scan_in_progress = False
        self.paused = False
        self._set_ui_state(scanning=False, paused=False)

    def _populate_tree(self, groups):
        self.tree.delete(*self.tree.get_children())

        for avg_sim, group in groups:
            fnames = [f[0] for f in group]
            common = os.path.commonprefix(fnames) if len(fnames) > 1 else fnames[0]
            if not common and len(fnames) > 1:
                a, b = sorted(fnames, key=len)[:2]
                sm = difflib.SequenceMatcher(None, a, b)
                match = sm.find_longest_match(0, len(a), 0, len(b))
                common = a[match.a:match.a + match.size] if match.size >= 2 else fnames[0][:8]
            if not common:
                common = fnames[0][:8]

            group_id = self.tree.insert("", tk.END,
                                         text=f"\u25cf {common}...  相似度 {avg_sim:.0%}  ({len(group)} 个文件)",
                                         values=("", ""),
                                         open=True)
            for fname, fpath in sorted(group, key=lambda x: x[1]):
                exists = os.path.isfile(fpath)
                display_name = fname if exists else f"\u2606 {fname}  (文件已不存在)"
                self.tree.insert(group_id, tk.END,
                                  text=display_name,
                                  values=(fname, fpath),
                                  tags=() if exists else ("missing",))

    def _set_ui_state(self, scanning, paused=False):
        if scanning and not paused:
            self.scan_btn.config(state=tk.DISABLED)
            self.pause_btn.config(state=tk.NORMAL)
            self.resume_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)
            self.export_btn.config(state=tk.DISABLED)
            self.import_btn.config(state=tk.DISABLED)
        elif scanning and paused:
            self.scan_btn.config(state=tk.DISABLED)
            self.pause_btn.config(state=tk.DISABLED)
            self.resume_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.NORMAL)
            self.export_btn.config(state=tk.NORMAL)
            self.import_btn.config(state=tk.DISABLED)
        else:
            self.scan_btn.config(state=tk.NORMAL)
            self.pause_btn.config(state=tk.DISABLED)
            self.resume_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.DISABLED)
            has_results = bool(self.results)
            self.export_btn.config(state=tk.NORMAL if has_results else tk.DISABLED)
            self.import_btn.config(state=tk.NORMAL)

    # ----- Export CSV -----
    def _export_csv(self):
        # In paused state, we export partial results from current scan entries
        if self.paused and self._match_entries is not None:
            self._export_partial_csv()
            return
        if not self.results:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                             filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")],
                                             initialfile="相似文件结果.csv")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["组号", "平均相似度", "文件数", "文件名", "路径"])
                for gi, (avg_sim, group) in enumerate(self.results, 1):
                    for fname, fpath in group:
                        w.writerow([gi, f"{avg_sim:.2%}", len(group), fname, fpath])
            messagebox.showinfo("导出完成", f"已导出 {len(self.results)} 组到:\n{path}")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    def _export_partial_csv(self):
        """Run quick match on partial scan results and export."""
        if not self._match_entries:
            messagebox.showinfo("提示", "暂无已扫描的文件数据")
            return

        path = filedialog.asksaveasfilename(defaultextension=".csv",
                                             filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")],
                                             initialfile="相似文件结果_部分.csv")
        if not path:
            return

        self.status_var.set("正在生成部分结果...")
        self.progress["value"] = 0

        # Run matching synchronously on partial data
        threshold = self.threshold_var.get() / 100.0
        by_ext = defaultdict(list)
        for i, (fname, fpath, ext) in enumerate(self._match_entries):
            by_ext[ext].append((i, fname, fpath))

        uf = UnionFind(len(self._match_entries))
        total_groups = sum(1 for g in by_ext.values() if len(g) >= 2)
        processed = 0

        for ext, group in by_ext.items():
            if len(group) < 2:
                continue
            group = list(group)

            bigram_to_indices = defaultdict(list)
            file_bigrams = []
            for pos, (idx, fname, _fpath) in enumerate(group):
                stem, _ = os.path.splitext(fname.lower())
                bg = {stem[i:i+2] for i in range(len(stem) - 1)} if len(stem) >= 2 else set()
                file_bigrams.append(bg)
                for b in bg:
                    bigram_to_indices[b].append(pos)

            for pos_i in range(len(group)):
                bg_i = file_bigrams[pos_i]
                if not bg_i:
                    continue
                co_counts = defaultdict(int)
                for b in bg_i:
                    for pos_j in bigram_to_indices.get(b, ()):
                        if pos_j != pos_i:
                            co_counts[pos_j] += 1
                min_shared = max(1, int(len(bg_i) * BIGRAM_OVERLAP_MIN))
                for pos_j, shared in co_counts.items():
                    if pos_j < pos_i:
                        continue
                    overlap_i = shared / len(bg_i) if bg_i else 0
                    overlap_j = shared / len(file_bigrams[pos_j]) if file_bigrams[pos_j] else 0
                    if overlap_i < BIGRAM_OVERLAP_MIN or overlap_j < BIGRAM_OVERLAP_MIN:
                        continue
                    fni = group[pos_i][1].lower()
                    fnj = group[pos_j][1].lower()
                    r = difflib.SequenceMatcher(None, fni, fnj).ratio()
                    if r >= threshold:
                        uf.union(group[pos_i][0], group[pos_j][0])

            processed += 1
            if total_groups > 0:
                self.progress["value"] = int(processed / total_groups * 100)

        clusters = defaultdict(list)
        for i, (fname, fpath, _ext) in enumerate(self._match_entries):
            root = uf.find(i)
            clusters[root].append((fname, fpath))

        result = []
        for group in clusters.values():
            if len(group) >= 2:
                fnames = [f[0].lower() for f in group]
                total = 0
                k = 0
                for i in range(len(fnames)):
                    for j in range(i + 1, len(fnames)):
                        total += difflib.SequenceMatcher(None, fnames[i], fnames[j]).ratio()
                        k += 1
                avg_sim = total / k if k > 0 else 1.0
                result.append((avg_sim, group))
        result.sort(key=lambda x: x[0], reverse=True)

        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(["组号", "平均相似度", "文件数", "文件名", "路径"])
                for gi, (avg_sim, group) in enumerate(result, 1):
                    for fname, fpath in group:
                        w.writerow([gi, f"{avg_sim:.2%}", len(group), fname, fpath])
            self.status_var.set(f"\u23f8 部分结果已导出 — {len(result)} 组 (共 {len(self._match_entries):,} 个文件)")
            messagebox.showinfo("导出完成",
                                 f"已导出 {len(result)} 个相似组 ({len(self._match_entries):,} 个文件) 到:\n{path}")
        except Exception as e:
            messagebox.showerror("导出失败", str(e))

    # ----- Import CSV -----
    def _import_csv(self):
        path = filedialog.askopenfilename(
            filetypes=[("CSV文件", "*.csv"), ("所有文件", "*.*")],
            title="导入相似文件结果")
        if not path:
            return
        try:
            groups_dict = {}
            missing_count = 0
            total_files = 0
            with open(path, "r", encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                header = next(reader, None)
                if not header:
                    messagebox.showerror("导入失败", "CSV 文件为空")
                    return
                for row in reader:
                    if len(row) < 5:
                        continue
                    try:
                        group_id = int(row[0])
                    except ValueError:
                        continue
                    avg_sim_str = row[1].replace("%", "")
                    try:
                        avg_sim = float(avg_sim_str)
                    except ValueError:
                        avg_sim = 0.0
                    fname = row[3].strip()
                    fpath = row[4].strip()
                    if not fname or not fpath:
                        continue

                    if group_id not in groups_dict:
                        groups_dict[group_id] = (avg_sim / 100.0 if avg_sim > 1 else avg_sim, [])
                    groups_dict[group_id][1].append((fname, fpath))
                    total_files += 1
                    if not os.path.isfile(fpath):
                        missing_count += 1

            if not groups_dict:
                messagebox.showwarning("导入结果", "未找到有效数据")
                return

            self.results = [(sim, group) for sim, group in groups_dict.values() if len(group) >= 2]
            self.results.sort(key=lambda x: x[0], reverse=True)
            self.imported_from_csv = True

            self._populate_tree(self.results)

            self.result_count_var.set(f"结果 ({len(self.results)} 组)")
            msg = f"已导入 {len(self.results)} 组, 共 {total_files} 个文件"
            if missing_count > 0:
                msg += f"\n{missing_count} 个文件已不存在 (灰色标记)"
                self.status_var.set(f"已导入 {len(self.results)} 组, {missing_count} 个文件已不存在")
            else:
                self.status_var.set(f"已导入 {len(self.results)} 组")
            self._set_ui_state(scanning=False, paused=False)
            messagebox.showinfo("导入完成", msg)

        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    # ----- Tree interactions -----
    def _on_tree_double_click(self, event):
        item = self.tree.focus()
        if not item:
            return
        values = self.tree.item(item, "values")
        if values and values[1]:
            self._open_file_location(values[1])

    def _on_right_click(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            if self.scanner.provider_supports("open_in_provider"):
                self.ctx_menu.entryconfig("在 Everything 中查看", state=tk.NORMAL)
            else:
                self.ctx_menu.entryconfig("在 Everything 中查看", state=tk.DISABLED)
            self.ctx_menu.post(event.x_root, event.y_root)

    def _get_selected_paths(self):
        sel = self.tree.selection()
        paths = []
        for item in sel:
            values = self.tree.item(item, "values")
            if values and values[1]:
                paths.append(values[1])
        return paths

    def _open_file(self):
        for filepath in self._get_selected_paths():
            if os.path.isfile(filepath):
                try:
                    os.startfile(filepath)
                except Exception:
                    pass
            else:
                messagebox.showwarning("文件不存在", f"文件不存在:\n{filepath}")

    def _open_folder(self):
        for filepath in self._get_selected_paths():
            self._open_file_location(filepath)

    def _copy_path(self):
        paths = self._get_selected_paths()
        if paths:
            self.clipboard_clear()
            self.clipboard_append("\n".join(paths))
            self.status_var.set(f"已复制 {len(paths)} 个路径")

    def _delete_files(self):
        paths = self._get_selected_paths()
        if not paths:
            return
        existing = [p for p in paths if os.path.isfile(p)]
        if not existing:
            messagebox.showinfo("提示", "所选文件均不存在")
            return

        msg = f"确定要将 {len(existing)} 个文件移到回收站吗？\n\n"
        msg += "\n".join(f"  \u00b7 {os.path.basename(p)}" for p in existing[:10])
        if len(existing) > 10:
            msg += f"\n  ... 等共 {len(existing)} 个文件"

        if not messagebox.askyesno("确认删除", msg):
            return

        success = send_to_recycle_bin(existing)
        if success:
            self.status_var.set(f"已删除 {len(existing)} 个文件到回收站")
        else:
            messagebox.showerror("删除失败", "部分文件删除失败，请检查文件是否被占用")

    def _open_in_everything(self):
        for filepath in self._get_selected_paths():
            self.scanner.open_in_provider(filepath)

    @staticmethod
    def _open_file_location(filepath):
        try:
            os.startfile(os.path.dirname(filepath))
            os.system(f'explorer /select,"{filepath}"')
        except Exception:
            pass

    def _on_close(self):
        if self.scan_in_progress:
            self.scanner.stop()
            self.matcher.stop()
        self.destroy()


# ------------------------------------------------------------
# Entry point
# ------------------------------------------------------------
if __name__ == "__main__":
    app = App()
    app.mainloop()
