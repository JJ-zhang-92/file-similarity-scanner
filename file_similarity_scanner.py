"""
File Similarity Scanner v1.0
按文件名相似度自动找出所有硬盘中的相似文件组
Portable Windows GUI .exe — 无需安装 Python，双击即用
"""
import os
import sys
import string
import ctypes
import threading
import time
import difflib
import json
import csv
from collections import defaultdict
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

SKIP_DIRS = {
    "$Recycle.Bin", "System Volume Information", "Recovery",
    "MSOCache", "Config.Msi", "Windows.old", "node_modules",
    ".git", ".svn", "__pycache__", ".idea", ".vscode"
}
SLIDING_WINDOW = 80
MIN_NAME_LEN = 3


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


# ------------------------------------------------------------
# Union-Find for clustering similar filenames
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
# File Scanner — 多盘遍历，收集文件路径
# ------------------------------------------------------------
class FileScanner:
    def __init__(self):
        self.entries = []
        self.scanning = False
        self.lock = threading.Lock()
        self.total_files = 0

    def scan(self, drives, ext_filter, progress_cb, done_cb):
        self.entries = []
        self.scanning = True
        self.total_files = 0

        exts = None
        if ext_filter.strip():
            exts = {e.strip().lower() for e in ext_filter.split(",") if e.strip()}

        def worker():
            total = len(drives)
            for idx, dp in enumerate(drives):
                if not self.scanning:
                    break
                progress_cb(f"扫描 {dp} ({idx+1}/{total})", int(idx / total * 100))
                self._walk(dp, dp, exts)
            if self.scanning:
                progress_cb(f"扫描完成 — 共 {self.total_files:,} 个文件", 100)
                done_cb(self.entries)

        threading.Thread(target=worker, daemon=True).start()

    def _walk(self, root_dir, drive_letter, exts):
        try:
            for entry in os.scandir(root_dir):
                if not self.scanning:
                    return
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if not should_skip_dir(entry.name):
                            self._walk(entry.path, drive_letter, exts)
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
# Matcher — 文件名相似度匹配 + 聚类
# ------------------------------------------------------------
class SimilarityMatcher:
    def __init__(self):
        self.running = False

    def find_groups(self, entries, threshold, progress_cb, done_cb):
        self.running = True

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
                if len(group) < 2:
                    continue
                group.sort(key=lambda x: x[1].lower())
                n = len(group)
                for i in range(n):
                    fname_i = group[i][1].lower()
                    len_i = len(fname_i)
                    for j in range(i + 1, min(i + SLIDING_WINDOW, n)):
                        fname_j = group[j][1].lower()
                        len_j = len(fname_j)
                        if min(len_i, len_j) / max(len_i, len_j) < threshold:
                            continue
                        ratio = difflib.SequenceMatcher(None, fname_i, fname_j).ratio()
                        pair_count += 1
                        if ratio >= threshold:
                            uf.union(group[i][0], group[j][0])
                processed += 1
                if total_groups > 0:
                    progress_cb(f"比对中... {processed}/{total_groups} 组", int(processed / total_groups * 100))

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

    def stop(self):
        self.running = False


# ------------------------------------------------------------
# GUI Application
# ------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("文件名相似度扫描器")
        self.geometry("1024x680")
        self.minsize(800, 500)

        self.scanner = FileScanner()
        self.matcher = SimilarityMatcher()
        self.drive_vars = {}
        self.results = []
        self.scan_in_progress = False

        self._build_ui()
        self._refresh_drives()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ----- UI construction -----
    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")

        # -- Top control frame --
        ctrl = ttk.Frame(self, padding=10)
        ctrl.pack(fill=tk.X)

        ttk.Label(ctrl, text="盘符选择:", font=("", 10, "bold")).grid(row=0, column=0, sticky=tk.W, pady=(0, 5))
        self.drive_frame = ttk.Frame(ctrl)
        self.drive_frame.grid(row=1, column=0, columnspan=4, sticky=tk.W, pady=(0, 8))

        ttk.Label(ctrl, text="扩展名过滤 (逗号分隔, 空=全部):").grid(row=2, column=0, sticky=tk.W)
        self.ext_entry = ttk.Entry(ctrl, width=40)
        self.ext_entry.grid(row=2, column=1, sticky=tk.W, padx=5)
        self.ext_entry.insert(0, "")

        ttk.Label(ctrl, text="相似度阈值:").grid(row=3, column=0, sticky=tk.W, pady=(8, 0))
        self.threshold_var = tk.IntVar(value=70)
        self.threshold_scale = ttk.Scale(ctrl, from_=50, to=95, variable=self.threshold_var,
                                          orient=tk.HORIZONTAL, length=200,
                                          command=lambda v: self._update_threshold_label())
        self.threshold_scale.grid(row=3, column=1, sticky=tk.W, padx=5, pady=(8, 0))
        self.threshold_label = ttk.Label(ctrl, text="70%", width=5)
        self.threshold_label.grid(row=3, column=2, sticky=tk.W, pady=(8, 0))

        btn_frame = ttk.Frame(ctrl)
        btn_frame.grid(row=4, column=0, columnspan=4, pady=(12, 0), sticky=tk.W)
        self.scan_btn = ttk.Button(btn_frame, text="开始扫描", command=self._start_scan)
        self.scan_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.stop_btn = ttk.Button(btn_frame, text="停止", command=self._stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.export_btn = ttk.Button(btn_frame, text="导出 CSV", command=self._export_csv, state=tk.DISABLED)
        self.export_btn.pack(side=tk.LEFT)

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
        self._build_context_menu(result_header)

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

        # -- Context menu --
        self.ctx_menu = tk.Menu(self, tearoff=0)
        self.ctx_menu.add_command(label="打开所在文件夹", command=self._open_folder)
        self.ctx_menu.add_command(label="复制文件路径", command=self._copy_path)
        self.tree.bind("<Button-3>", self._on_right_click)

        # -- Bottom hint --
        hint = ttk.Frame(self, padding=(10, 6))
        hint.pack(fill=tk.X, side=tk.BOTTOM)
        ttk.Label(hint, text="双击文件 → 打开所在文件夹  |  右键 → 更多操作  |  按住Ctrl多选").pack(side=tk.LEFT)

    def _build_context_menu(self, parent):
        pass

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
        self._set_ui_state(scanning=True)

        self.tree.delete(*self.tree.get_children())
        self.results = []
        self.result_count_var.set("结果 (扫描中...)")

        ext_filter = self.ext_entry.get()
        self.scanner.scan(selected, ext_filter, self._on_progress, self._on_scan_done)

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
        threshold = self.threshold_var.get() / 100.0
        self.matcher.find_groups(entries, threshold, self._on_progress, self._on_match_done)

    def _on_match_done(self, groups):
        self.after(0, lambda: self._finish_scan(groups))

    def _finish_scan(self, groups):
        self.results = groups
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
                                         text=f"● {common}...  相似度 {avg_sim:.0%}  ({len(group)} 个文件)",
                                         values=("", ""),
                                         open=True)
            for fname, fpath in sorted(group, key=lambda x: x[1]):
                self.tree.insert(group_id, tk.END, text=fname, values=(fname, fpath))

        self.result_count_var.set(f"结果 ({len(groups)} 组)")
        self._set_ui_state(scanning=False)

    def _stop(self):
        self.scanner.stop()
        self.matcher.stop()
        self.scan_in_progress = False
        self._set_ui_state(scanning=False)
        self.status_var.set("已停止")

    def _set_ui_state(self, scanning):
        self.scan_btn.config(state=tk.DISABLED if scanning else tk.NORMAL)
        self.stop_btn.config(state=tk.NORMAL if scanning else tk.DISABLED)
        self.export_btn.config(state=tk.DISABLED if scanning else (tk.NORMAL if self.results else tk.DISABLED))
        if not scanning:
            self.export_btn.config(state=tk.NORMAL if self.results else tk.DISABLED)

    # ----- Export -----
    def _export_csv(self):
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

    # ----- Tree interactions -----
    def _on_tree_double_click(self, event):
        item = self.tree.focus()
        if not item:
            return
        values = self.tree.item(item, "values")
        if values and values[1]:
            path = values[1]
            self._open_file_location(path)

    def _on_right_click(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.ctx_menu.post(event.x_root, event.y_root)

    def _open_folder(self):
        sel = self.tree.selection()
        for item in sel:
            values = self.tree.item(item, "values")
            if values and values[1]:
                self._open_file_location(values[1])

    def _copy_path(self):
        sel = self.tree.selection()
        paths = []
        for item in sel:
            values = self.tree.item(item, "values")
            if values and values[1]:
                paths.append(values[1])
        if paths:
            self.clipboard_clear()
            self.clipboard_append("\n".join(paths))
            self.status_var.set(f"已复制 {len(paths)} 个路径")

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
