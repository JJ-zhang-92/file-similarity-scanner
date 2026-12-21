# File Similarity Scanner

按文件名模糊相似度扫描所有硬盘，自动聚类相似文件组。内置 Everything 秒级扫描引擎。

## 前置条件

- **Windows 10/11**
- **[Everything](https://www.voidtools.com/) 已安装并运行** — 仅需 Everything 本体，es.exe 已内置在 EXE 中
- 未安装或未运行 Everything 时自动降级为本机 `os.scandir()` 遍历

## 特性

- **Everything 秒级扫描** — 直读 NTFS MFT 索引，全盘文件列表毫秒级返回，比 `os.scandir()` 快数百倍
- **Bigram 模糊匹配** — 字符二元组索引预过滤 + `difflib.SequenceMatcher`，中文文件名同样精准
- **暂停 / 继续** — 扫描中可随时暂停，已扫描部分可立即导出部分 CSV 结果
- **CSV 导入导出** — 导出扫描结果，关闭后重新载入无需重扫
- **文件操作** — 右键菜单：打开文件、打开文件夹、删除到回收站、在 Everything 中定位
- **单文件便携** — 打包为独立 EXE，无网络依赖，不收集任何数据

## 界面

```
┌──────────────────────────────────────────────────────────────────┐
│  文件名相似度扫描器                                                │
├──────────────────────────────────────────────────────────────────┤
│  扫描方式: [Everything ▼]  (✔ 内置 es.exe)                       │
│  Everything: ✅ 已连接 (1.5.0.1415b)                              │
│  盘符: ☑ C:  ☑ D:  ☑ E:    [全选] [取消]                       │
│  扩展名过滤: [                           ] 空=全部                │
│  相似度阈值: [============|==============]  60%                  │
│  [开始扫描] [暂停] [继续] [停止] │ [导出CSV] [导入CSV]           │
├──────────────────────────────────────────────────────────────────┤
│  状态: ✅ 完成 — 12,345 个文件 → 156 个相似组 (用时 2.3s)       │
│  [████████████████████████████████████████]                       │
│  结果 (156 组)                                                    │
│  ● 报告...  相似度 92%  (3 个文件)                               │
│    ├─ 报告v1.docx                                                │
│    ├─ 报告终稿.docx                                               │
│    └─ ☆ 年度报告.docx  (文件已不存在)                             │
│  ● 财务月报...  相似度 78%  (2 个文件)                           │
│    ├─ ...                                                       │
└──────────────────────────────────────────────────────────────────┘
```

## 使用方式

### 直接运行 EXE

1. 确保 Everything 已安装并在后台运行
2. 从 [Releases](../../releases) 下载 `FileSimilarityScanner.exe`
3. 双击运行，Everything 状态行确认连接后点击「开始扫描」

### 从源码运行

```bash
# es.exe 需与源码同目录（或从 voidtools.com 下载）
pip install -r requirements.txt   # 可选，仅打包时需要 pyinstaller
python file_similarity_scanner.py
```

### 打包为 EXE

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --add-binary "es.exe;." --add-data "LICENSE-es.txt;." --name "FileSimilarityScanner" file_similarity_scanner.py
```

## 算法

1. **Everything MFT 查询** — 通过内置 es.exe 查询 NTFS 主文件表，毫秒级获取全盘文件列表
2. **扩展名分组 + Bigram 索引** — 同一扩展名文件按字符二元组建倒排索引，仅对共享 ≥20% bigram 的文件对运行 difflib
3. **difflib + 并查集聚类** — `SequenceMatcher.ratio()` 计算精确相似度，UnionFind 将相似度 ≥ 阈值的文件归入同一组

## CSV 格式

```
组号,平均相似度,文件数,文件名,路径
1,92.00%,3,报告v1.docx,D:\docs\报告v1.docx
1,92.00%,3,报告终稿.docx,D:\docs\报告终稿.docx
1,92.00%,3,年度报告.docx,D:\docs\年度报告.docx
```

导出/导入使用相同格式，导入时自动检查文件是否存在，不存在的文件灰色标记。

## 技术栈

- Python 3.13 + tkinter（GUI）
- difflib（文本相似度）
- es.exe（Everything 命令行接口，[MIT 许可](LICENSE-es.txt)）
- ctypes（回收站删除 / 驱动器检测）
- threading.Event（暂停/继续控制）
- PyInstaller（打包单文件 EXE）

## License

本项目原创代码采用 [MITNC-1.0 (MIT + NO CLAUDE)](LICENSE)。

随附的 [es.exe 1.1.0.30](https://github.com/voidtools/es/tree/1.1.0.30) 由 voidtools 提供，沿用 [MIT 许可证](LICENSE-es.txt)。分发含 es.exe 的版本时，请在发布包中一并附上 LICENSE-es.txt。
