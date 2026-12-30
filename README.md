# 表格图片 OCR CLI

将有竖线网格、首列为期间标签的表格截图切成单元格，在本机使用 RapidOCR 识别，输出可编辑的 Excel、CSV 和可追溯的 JSON。支持 PNG、JPG、WebP 等 Pillow 可读取的静态图片。

## 当前图片的结果

本节记录本地示例。原图、识别结果、单图纠错文件及虚拟环境保留在本地，不提交到 GitHub；克隆仓库后请先按下文安装，再提供自己的图片。

`outputs/commodity/table.xlsx` 包含两个工作表：

- **原表**：保留三层表头、分组合并、原始行序及各格小数位数。
- **数据**：单行表头，可筛选、排序及继续计算。

本图有 **27 列、31 行数据**，其中包括 22 个月度、6 个季度、2 个半年和 1 个年度期间。数值以 Excel 数字保存，原来的空白不填零。期间列保留原标签，避免将月度、季度、半年和年度混成同一种日期。

`corrections/1000128556.json` 保存本图人工核对的 17 个数值单元格和 11 个表头备注。原始 OCR 将 `AA5` 的 `1.20` 识别成 `1:20`，已对照图片修正；其余 16 个低置信度值核对后保留。固定品种表头在配置中校正；含报价人和日期的备注逐图识别，当前图的核对内容仅保存在纠错文件。这个文件由图片 SHA256 限定，不能用于其他图片。

## 运行

本目录已经安装 `.venv` 和命令入口。PowerShell 下处理相似的同类报价图：

```powershell
./table-ocr.ps1 "C:/path/新图片.png" --layout ./profiles/commodity.json -o ./outputs/new-table
```

也可以使用安装好的命令：

```powershell
./.venv/Scripts/table-ocr.exe "C:/path/新图片.png" --layout profiles/commodity.json -o outputs/new-table
```

批量处理：

```powershell
./table-ocr.ps1 a.png b.png --layout profiles/commodity.json -o outputs/batch
```

批量结果按图片文件名分目录保存。已存在结果时拒绝覆盖；确实要重跑时加 `--overwrite`。不要在一个批次里传入同名的不同图片。

重现本次经过核对的结果：

```powershell
./table-ocr.ps1 ".codex-attachments/e179c0c9-25ee-4b2e-8e94-03356f2fffaa/88096a92-a115-4777-a179-fa182b683f40/1000128556.png" --layout profiles/commodity.json --corrections corrections/1000128556.json -o outputs/commodity --overwrite --preview
```

## 在其他电脑安装

需要 Python 3.10 或更高版本：

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -e .
```

OCR 使用 [RapidOCR 的本地 Python 接口](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/usage/)；依赖安装需要网络。当前锁定 RapidOCR 3.10.1，其默认检测和识别模型随安装包提供。本次运行使用包内模型，未将图片发送到外部 OCR 服务。更换模型或版本时可能需要额外下载模型。

Excel 优先使用可用的 Codex Artifact Tool；其他电脑没有此运行时也可直接运行，自动使用 Python 标准库的 OOXML 导出器。两种方式都会生成两个工作表；便携导出器提供基本样式、数字格式、合并表头、筛选和冻结窗格。`--preview` 仅在 Artifact Tool 可用时生成预览。

可以用 `--xlsx-engine stdlib` 强制便携导出，或用 `--xlsx-engine artifact` 要求使用 Artifact Tool。后者需在 CLI 目录将 `node_modules` 链接到运行时包目录，并设置 `TABLE_OCR_NODE` 和 `TABLE_OCR_NODE_MODULES`；当前电脑已配置。

## 切分与识别过程

1. 读取 EXIF 方向，检测连续竖线和灰色网格线投影，确定列边界。
2. 识别首列的月、季、半年及年度标签，按标签中心求行边界。相邻标签间距异常时停止，避免悄悄漏行。
3. 输出按列分块的大图、每个单元格原图和网格覆盖图。
4. 单元格去除边缘网格线、放大四倍、增加白边，逐格识别。低置信度或不符合数字格式的格子再进行二值化识别。
5. 保留原始 OCR 文本、置信度、候选识别、坐标、空白与小数位。两次识别不一致或置信度低时列入复核清单；不凭邻行公式补齐数字。
6. 应用明确指定的表头和图片专用纠错，导出 Excel、CSV 和审计资料。

输出目录内容：

| 文件 | 用途 |
| --- | --- |
| `table.xlsx` | 可编辑的 Excel |
| `table.csv` | UTF-8 BOM 编码的单行表头数据 |
| `table.json` | 全部值、原始识别、坐标、精度和纠错记录 |
| `report.json` | 行列数、数字格数、空白数、复核数及耗时 |
| `review.csv` / `review.json` | 尚需人工复核的单元格 |
| `grid.png` | 切分边界覆盖图 |
| `tiles/` | 每六列一块的大图 |
| `cells/A1.png` 等 | 原始单元格切片，命名对应“原表”Excel 坐标 |
| `layout.json` | 本次实际使用的行列边界 |
| `source.*` | 原始图片副本 |

CSV 不携带 Excel 的数字格式，末尾的零以 Excel / JSON 的小数位记录为准。源图片与 JSON 保留原始识别证据。

## 适用范围与自定义

`profiles/commodity.json` 只规定这类图的 27 列语义、固定品种表头和合并关系；行列边界每次重新检测，第三层报价备注重新 OCR，可以用于同一列结构、期间行数有所变化的类似截图。不要将这个配置用于列顺序不同的表格。

其他首列同样为期间的有网格表格，可不传配置并指定表头行数：

```powershell
./table-ocr.ps1 other.png --header-rows 1 -o outputs/other
```

自动模式对多行或跨列文字的表头支持有限；应在配置中明确 `columns`、`header_values` 和 `merges`。配置示例见 `profiles/commodity.json`。

首列不是期间，或自动切分失败时，可以在 JSON 中明确给出 `x_edges`、`y_edges`、`header_rows`，例如：

```json
{
  "header_rows": 1,
  "x_edges": [0, 100, 200],
  "y_edges": [0, 30, 60, 90],
  "columns": ["项目", "数值"]
}
```

若提供 `reference_size: [原宽, 原高]`，边界会按当前图片尺寸同比例缩放。必须同时提供完整 `x_edges` 和 `y_edges`。输出的 `layout.json` 可以用作同一布局的起点；**行数或裁切位置改变时必须重新检测边界**。

数字列默认为首列以外的数据列。程序面向正向、清晰的网格截图，不承诺处理任意拍照倾斜、无框表格或跨行合并的数据区。新图即使复核清单为空，也仍应抽查关键数字。

## 验证

```powershell
./.venv/Scripts/python.exe -m unittest discover -s tests -v
```

集成验证使用本图检查实际网格检测、31 个期间、空白与零、负号、三位小数、已纠正的数值及 XLSX 写出后的单元格类型。复核记录和配置均可继续编辑并通过 CLI 重跑。
