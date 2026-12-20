# SUBMISSION.md

## 好任务

本 Skill 面向「科研绘图·规范导出与文件检查」中的**按期刊规范导出并实测校验 matplotlib 图稿**这一子任务。

- 适用对象与场景：已有提供 `make_figure()` 的 matplotlib 作图脚本，需要按给定技术要求导出 TIFF/PDF/EPS，并给出可复核的文件实测报告。
- 典型输入：一份 12 字段的要求 JSON + 一个返回 `matplotlib.figure.Figure` 的 `.py` 脚本。
- 期望产出：严格按 `file_name` 命名的图文件、真实实测的 `preflight.json`、平台约定的 `result.json`。
- 明确不处理：不新建科学图、不重设计科研内容、不做数据分析、不转换非 matplotlib 文件。
- 任务价值：预览正常并不能证明成品合规。轴外内容裁切、转曲缺字、Alpha 重复拼合、旋转位图 dpi 误判、字体未嵌入、物理尺寸或线宽不达标等问题，必须通过对最终文件的结构与渲染复核才能发现。

## 好作品

入口 `SKILL.md` 与唯一运行时脚本 `export_artwork.py` 同目录打包。外部只调用一次：

```bash
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

脚本内部按以下顺序处理：

1. **解析与载入**：读取 12 字段（兼容 UTF-8 BOM），验证安全单文件名；用 `importlib` 调用 `make_figure()`，每个案例在独立进程中运行。
2. **保持纵横比配置**：根据原始有效图幅计算最终页面；高度受限时缩小工作宽度，不直接压扁高图。实例化刻度、网格和图例后，抬升 Line2D、标记、集合、Patch、注释箭头和刻度描边。
3. **完整中间稿**：显式遍历所有可见 artist 的 window extents 求边界，避免 `bbox_inches="tight"` 漏掉轴外转曲路径。`fonts="outline"` 使用原布局逐行转曲，冻结图例和注释几何，覆盖刻度、科学计数偏移、表格与旋转带框文字。
4. **固定页面导出**：TIFF 由 Agg 正常合成后在最终像素页仅拼合一次 Alpha，精确写入 RGB/CMYK/Grayscale、dpi 与 LZW/raw（LZW 使用 predictor 2）；PDF 以 Form XObject 等比重排，保留矢量、可编辑文字和字体程序；EPS 保留原始内容，仅外加平移与等比 CTM，屏蔽中间稿 `showpage`，最终仅一页。
5. **规范保持修复**：等比缩放造成线宽不足时，从原脚本重新生成并反向补偿，最多三个候选。PDF/EPS 位图按原始像素预算限制采样。`transparency_allowed=false` 时，Patch/Collection 的有效 Alpha 只应用一次；PDF 后端残余 `/SMask` 在最终文件中按蒙版拼合，保持 xref、显示矩阵和有效 dpi，并用 PNG predictor 优化流大小。
6. **发布与回读**：候选在输出目录内的临时工作区生成，最终图原子发布；对发布路径重新实测后原子写入 `preflight.json` 与 `result.json`。有效调用完成并写出报告时退出 0，合规性由 `all_pass` 表达。

所有 `measured` 来自最终文件，未舍入原始量用于 pass 判定。无法量测或无法达到的要求记为失败，不照抄要求、不用插值制造原生分辨率、不把非零退出当作预检结论。

## 好效果

按 v2 公开契约自建样例，在 Python 3.12.14 / matplotlib 3.11.2 / Pillow 12.3.0 / NumPy 2.5.3 / PyMuPDF 1.26.6 环境中连续完成 **3 轮完整验收，每轮 49/49 通过**：

- **9 个主回归**：TIFF RGB+LZW、CMYK+raw、Grayscale+LZW、允许透明的 RGBA；PDF embed/outline/允许透明；EPS embed/outline。
- **6 个独立复核**：1.0 pt 最小线宽、1200 dpi TIFF、柱状图、半透明散点、内嵌位图 PDF/TIFF；用 fitz/Pillow 重读并交叉验证尺寸、字体、线宽、透明度与 dpi。
- **23 个对抗与负例**：复杂数学文字、图例标题、表格、多行/旋转/带框注释、RGBA 软蒙版、细标记与误差棒、干扰性 rcParams、直接构造 `Figure`、深色背景、主动栅格化矢量、旋转高分辨率位图、50% 红色精确拼合、低分辨率 PDF/EPS 和超文件大小负例。负例按预期生成真实文件并判对应检查失败。
- **7 个固定页面专项**：轴外图例与注释在 PDF embed/outline、TIFF、EPS 中完整收纳；高纵横比 PDF/TIFF 的正方形实测保持比例，EPS 同步检查双 BoundingBox 与等比 CTM。轴外 PDF/EPS 用例实际触发第二候选线宽补偿。
- **4 个安全/失败报告用例**：目录穿越、缺字段、作图脚本异常、合法含空格文件名。恶意文件名未在输出目录外创建文件，异常路径留下结构化失败结果。
- **成品级视觉复核**：复杂文字与注释的 embed/outline PDF 渲染对照确认文字、图例、箭头和边界完整；outline PDF 实测无字体、无可提取文字。轴外内容和高图另做渲染对照。当前环境无 PostScript 渲染器，EPS 采用资源、双 BoundingBox、CTM 与图像矩阵的结构核验，不声称完成 EPS 像素级渲染对照。

三份完整轮次日志分别为 `tests/final_v4_round_1.log`、`tests/final_v4_round_2.log`、`tests/final_v4_round_3.log`（测试工作区记录，不放入五文件运行时提交包）。所有报告均来自实际本地运行结果。
