# 表格图片 OCR CLI

在本机使用 RapidOCR 切分并识别表格截图，输出可编辑的 Excel、CSV 和可追溯的 JSON。支持首列为期间的单表，也支持一张图里并排、上下排列的多个表格。

## 多区能源报价图

按下文安装后，在项目目录运行

```powershell
./table-ocr.ps1 "报价.jpg" -o outputs/board
```

CLI 会自动匹配内置模板（`templates.py` + `profiles/*.json`），无需每次手动传入 `--layout`：

- `profiles/energy-board.json`：多区能源报价长图（8 张工作表，通过宽高比与红色分隔线快速匹配）
- `profiles/commodity.json`：27 列标准 LPG/MOPJ 报价表
- `profiles/bz-quote.json`：8 列 BZ/MOPJ/PX 美金报价表
- `profiles/ecb-naphtha-curve.json` / `ecb-naphtha-curve-b.json`、`ecb-lpg-wide.json`、`ecb-naphtha-spread.json`、`ecb-enmore-lpg.json`：ECB-煜驰 各类石脑油与 LPG 报价表
- `profiles/ginga-pg-pdh-3stack.json`、`ginga-cfr-window.json`：Ginga 3 段式汇总小表与无竖线交易窗口表
- `profiles/fis-crude-efs.json`、`fis-fuel-oil-board.json`、`fis-products-2x2.json`、`fis-gasoil-3stack.json`、`fis-nwe-mopj.json`：FIS 各类原油、燃料油、成品油与石脑油报价表
- `profiles/yitong-bz-morning.json`、`yitong-bz-evening.json`：易通纯苯早报/晚报（支持动态行高聚类）

未匹配任何模板时走通用期间单表流程。显式传入 `--layout` 会优先使用指定配置。

同版式图片可以整体缩放。若位置相同、仅分隔线颜色不同，可明确指定配置。裁边、加白边或增删行列会使切分位置偏移，请先调整配置并对照 `grid.png`。

```powershell
./table-ocr.ps1 "报价.jpg" --layout profiles/energy-board.json -o outputs/board-check
```

多区模式生成一份 `table.xlsx`。每区保留各自的行列位置，合并单元格只识别一次。按分区编号输出 `01.csv`、`tiles/01.png` 和 `cells/01/A1.png` 等文件。CSV 只在合并范围的左上角存值。分区、文件名和原图坐标见 `table.json` 的 `sheets`。低置信度和两次读数不一致的单元格列在 `review.csv` 中。

### 自定义多区模板

在 `reference_size` 填写完整图片的宽、高。每个区域独立指定 Excel 工作表名和行列边界。所有边界都是相对于整张图左上角的像素坐标，最后一条边界不计入裁切范围。下例在一张图里定义两张并排的表。

```json
{
  "reference_size": [400, 90],
  "regions": [
    {"name":"报价", "x_edges":[0,100,200], "y_edges":[0,30,60,90],
     "headers":["A1:B1"], "merges":["A1:B1"], "numbers":["B2:B3"]},
    {"name":"汇率", "x_edges":[220,310,400], "y_edges":[30,60,90],
     "numbers":["B1:B2"]}
  ]
}
```

`numbers` 仅标识需要转成数字的区域，其他内容按文本保存，适合合约代码和月份组合。每个合并区以左上角的类型为准。`headers` 控制表头样式。模板不含当天报价。纠错文件使用 `report.json` 中的 `source_sha256`，`cells` 的键为 `工作表名!地址`，例如 `{"报价!B2":{"value":"-1.20"}}`。用字符串填写数字可保留末尾零。通过 `--corrections` 指定该文件。

## 单表模式与本地示例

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

## 安装

需要 Python 3.10 或更高版本：

```powershell
python -m venv .venv
./.venv/Scripts/python.exe -m pip install -e .
```

OCR 使用 [RapidOCR 的本地 Python 接口](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/usage/)；依赖安装需要网络。当前锁定 RapidOCR 3.10.1，其默认检测和识别模型随安装包提供。本次运行使用包内模型，未将图片发送到外部 OCR 服务。更换模型或版本时可能需要额外下载模型。

Excel 优先使用可用的 Codex Artifact Tool。其他电脑可直接使用 Python 标准库的 OOXML 导出器。单表模式生成原表和数据两张工作表，多区模式每区一张。便携导出器保留基本样式、数字格式和合并关系。`--preview` 仅在 Artifact Tool 可用时生成预览。

可以用 `--xlsx-engine stdlib` 强制便携导出，或用 `--xlsx-engine artifact` 要求使用 Artifact Tool。后者需在 CLI 目录将 `node_modules` 链接到运行时包目录，并设置 `TABLE_OCR_NODE` 和 `TABLE_OCR_NODE_MODULES`；当前电脑已配置。

## 单表切分与识别过程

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
