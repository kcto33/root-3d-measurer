# Root 3D Measurer CLI 命令参考手册

`root-measurer` 是 **Root 3D Measurer（根系三维测量器）** 的离线命令行入口，亦可直接通过 `python -m root_measurer` 调用。全部计算、可视化查看、增量形态与表型分析均在本机运行，不依赖外部网络、GPU 或云服务。

---

## 1. 通用约定

### 启动与版本检查

```powershell
root-measurer --version
root-measurer --help
root-measurer <subcommand> --help
# 等价调用
python -m root_measurer --help
```

### 核心行为原则

- **原输入只读**：输入原生实体、三维体素文件（`.npy` / `.npz` / `.tif`）与三角网格（`.ply`）均不会被原地修改。
- **结果不可覆写**：每次 `measure` / `batch` 在工作区 `results/model_delivery_local/` 下自动分配新的 `run001`、`run002`… 目录；`import-volume`、`export`、`morphology`、`phenotype` 遇到已存在目标路径均拒绝覆盖。
- **工作区边界**：工作区（`--workspace`）必须是空目录或已有 `ROOT_MEASURER_WORKSPACE.json` 的目录，且不可位于已安装的 Python 包目录内部。
- **输出格式控制**：
  - 支持 `--format {json,text}` 与 `--pretty`（缩进 JSON）。
  - 面向脚本与流水线的计算类命令（`measure`、`batch`、`import-volume`、`export`、`demo`、`length`、`radius`、`score`、`morphology`、`phenotype`）默认输出紧凑单行 JSON，便于管道解析；传入 `--format text` 可查看可读中文摘要。
  - 面向人工巡检的命令（`list`、`inspect`）默认输出对齐文本摘要与表格；传入 `--format json`（可配 `--pretty`）可输出结构化 JSON。
- **退出码**：
  - `0`：命令成功执行完成。
  - `1`：参数校验失败、源哈希不匹配、输出已存在或受监督测量过程阻塞/失败（错误原因输出至 `stderr`）。
  - `2`：命令行语法错误或缺少必填参数（由 `argparse` 返回）。

---

## 2. 子命令速查表

| 子命令 | 类别 | 一句话说明 | 默认输出 |
| --- | --- | --- | --- |
| `gui` | 工作台 | 启动本机浏览器测量工作台（仅监听 `127.0.0.1`） | 打印访问 URL |
| `view` | 查看器 | 以只读本地网页模式查看单份测量交付结果 | 打印访问 URL |
| `demo` | 示例 | 现场生成可复现小型合成实体及参考图 | JSON |
| `import-volume` | 导入 | 将 `.npy`/`.npz`/`.tif` 三维体素转为 SHA 绑定原生实体包 | JSON |
| `measure` | 测量 | 测量原生实体、三维体素或闭合 PLY 网格 | JSON |
| `batch` | 批量 | 顺序测量 JSON 清单或多个直接路径，保留全部失败与分母 | 进度 JSONL / 摘要 |
| `list` | 巡检 | 列出工作区内全部单模型测量结果与历史批次 | 可读表格（`text`） |
| `inspect` | 巡检 | 只读检查工作区、结果、批次、实体、体素或 PLY 元数据 | 可读摘要（`text`） |
| `export` | 导出 | 校验 SHA 绑定后导出单份结果的 CSV 或 JSON | JSON |
| `morphology` | 形态 | 对已有测量增量计算 17 项植物形态指标与 10 层深度分布 | JSON |
| `phenotype` | 表型 | 增量计算直径/空间分布与可人工确认根轴性状（7 个文件） | JSON |
| `length` | 查询 | 计算显式指定单段或多段有序根段的三维弧长 | JSON |
| `radius` | 查询 | 在连续轴位置现场计算原实体连通截面等效半径 | JSON |
| `score` | 评分 | 使用独立 `reference_graph.json` 计算精度评分并写 sidecar | JSON |

---

## 3. 子命令详细说明

### 3.1 `gui` — 启动本地浏览器工作台

启动本机多线程 HTTP 工作台，提供单模型测量、混合批量管理、3D 结果查看器、形态/表型标注和交互式 CLI 命令生成器。

**语法**

```powershell
root-measurer gui [--workspace DIR] [--input PATH ...] [--port PORT] [--open-browser]
```

**参数**

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--workspace` | Path | `runs/default` | 外部可写工作区目录 |
| `--input` | Path（可重复） | `[]` | 启动时预注册的模型路径（实体目录/JSON、体素或 PLY） |
| `--port` | int | `0` | 监听端口；`0` 表示由操作系统自动分配空闲端口 |
| `--open-browser` | flag | `False` | 启动后自动打开系统默认浏览器 |

**示例**

```powershell
root-measurer gui --workspace runs/lab_workspace --input runs/demo_inputs/straight --open-browser
```

---

### 3.2 `view` — 只读查看单份测量结果

直接为单份测量交付启动只读本地 3D 查看器（`POST` 禁用，不可修改数据），支持 3D 视口、沿线半径图、参数表、形态方向切换与只读表型查看。

**语法**

```powershell
root-measurer view <target> [--port PORT] [--open-browser]
```

**参数**

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `target` | Path（必填） | — | 运行目录（如 `run001`）、`*_delivery.json`、`*_measurement.json` 或交付前缀 |
| `--port` | int | `0` | 监听端口（仅绑定 `127.0.0.1`） |
| `--open-browser` | flag | `False` | 自动打开浏览器 |

**示例**

```powershell
root-measurer view runs/default/results/model_delivery_local/run001 --open-browser
```

---

### 3.3 `demo` — 生成可复现合成演示实体

无需下载外部数据集，本地生成小型原生实体包与独立 `reference_graph.json`（仅用于功能演示与回归，不是独立精度验收集）。

**语法**

```powershell
root-measurer demo --output <dir> [--case {straight,curve,branching_y,loop}] [--format {json,text}] [--pretty]
```

**参数**

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--output` | Path（必填） | — | 演示输出根目录（会在其下创建 `<case>` 子目录） |
| `--case` | choice | `straight` | 合成几何类型：`straight`（直根）、`curve`（弯根）、`branching_y`（Y 形分叉）、`loop`（含闭环） |

**示例**

```powershell
root-measurer demo --output runs/demo_inputs --case branching_y --pretty
```

---

### 3.4 `import-volume` — 三维体素转原生实体包

将三维 `.npy`、`.npz` 或 3D `.tif`/`.tiff`（含 OME-TIFF）体素数组转换为 SHA-256 绑定的原生实体包，便于复用与批量测量。此命令仅执行格式转换，不启动测量监督器。

**语法**

```powershell
root-measurer import-volume <source> --output <dir> [体素选项] [--label NAME] [--format {json,text}] [--pretty]
```

**体素选项（`import-volume` 使用短前缀）**

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `--pitch` | float | `None` | 等距体素边长；当 OME-TIFF/NPZ/元数据已给出间距时可省略 |
| `--spacing SX SY SZ` | 3×float | `None` | 源体素 XYZ 三轴间距（与 `--pitch` 互斥） |
| `--axis-order` | `auto\|xyz\|zyx` | `auto` | 数组存储轴序；普通 TIFF 堆栈默认按 `zyx` 解析 |
| `--threshold` | float | `0.0` | 前景阈值（严格大于该值作为前景）；指定 `--labels` 时忽略 |
| `--labels L [L ...]` | int 列表 | `None` | 仅提取指定整数分割标签的并集 |
| `--unit` | `mm\|cm\|m\|um\|nm` | `None` | 源坐标单位；声明后自动换算为毫米并写入包内标定 |
| `--array-key` | str | `None` | 多数组 `.npz` 中指定的三维数组键名 |
| `--metadata` | Path | `None` | 外部采集元数据 JSON（含 `spacing`、`axis_order`、`unit`、`origin`） |
| `--resample-pitch` | float | `None` | 显式等距最近邻重采样目标间距（各向异性体素**必填**） |
| `--label` | str | `None` | 写入 `entity_prediction.json` 的自定义名称 |

**示例**

```powershell
# 等距 CT 体素（ZYX 堆栈，0.05 mm）
root-measurer import-volume root_ct.tif --output runs/ct_solid --pitch 0.05 --axis-order zyx --unit mm --labels 1

# 各向异性体素显式重采样
root-measurer import-volume root_ct.npy --output runs/ct_iso --spacing 0.05 0.05 0.20 --axis-order zyx --unit mm --labels 1 2 --resample-pitch 0.05
```

---

### 3.5 `measure` — 单模型自动测量

在受监督的独立工作进程树中测量原生实体、三维体素或闭合三角网格 PLY，自动记录耗时、内存预算、进度日志、交付表与 3D 边界缓存。

**语法**

```powershell
root-measurer measure <model> [--workspace DIR] [--scale-mm FLOAT] [--max-memory-mb INT]
                      [--section-workers INT] [--vertical-axis {x,y,z}] [--down-sign {-1,1}]
                      [--voxel-* ...] [--mesh-target-pitch FLOAT] [--mesh-target-reason TEXT]
                      [--format {json,text}] [--pretty]
```

**关键参数**

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `model` | Path（必填） | — | 原生实体目录/`entity_prediction.json`、三维体素或闭合 `.ply` |
| `--workspace` | Path | `runs/default` | 结果写入的工作区目录 |
| `--scale-mm` | float | `None` | 每模型单位对应的毫米数；显式指定时优先于体素内嵌单位 |
| `--max-memory-mb` | int | `8192` | 工作进程树（含并行截面子进程）内存上限（MiB） |
| `--section-workers` | int | `1` | 独立截面查询进程数（`>=1`；结果与单进程严格一致） |
| `--vertical-axis` | `x\|y\|z` | `z` | 形态指标竖直坐标轴 |
| `--down-sign` | `-1\|1` | `-1` | 竖直轴向下方向符号（`-1` 负方向向下，`1` 正方向向下） |
| `--voxel-*` | 同上 | — | 直接测量体素时的参数，与 `import-volume` 一一对应（前缀为 `--voxel-`） |
| `--mesh-target-pitch` | float | `None` | PLY 网格派生轴的目标格距（模型单位） |
| `--mesh-target-reason` | str | `""` | PLY 目标格距依据说明（不得引用真值轴或半径） |

**示例**

```powershell
# 测量原生实体并打印可读摘要
root-measurer measure runs/demo_inputs/straight --workspace runs/default --scale-mm 100 --section-workers 2 --format text

# 直接测量各向异性三维体素（自动在受监督进程内转换与测量）
root-measurer measure root_ct.npy --workspace runs/ct_ws --voxel-spacing 0.05 0.05 0.20 --voxel-axis-order zyx --voxel-unit mm --voxel-labels 1 --voxel-resample-pitch 0.05 --section-workers 4
```

---

### 3.6 `batch` — 混合格式批量测量

顺序测量多个样本，支持混合原生实体、体素和 PLY。单样本失败不会中断后续样本，最终导出 `batch_summary.json`、`batch_summary.csv` 和保留完整分母与缺项行的 `batch_parameters.csv`。

**语法**

```powershell
# 方式 A：传入 JSON 清单文件
root-measurer batch <manifest.json> [--workspace DIR] [默认选项...] [--format {json,text}]

# 方式 B：直接传入多个模型路径（自动在 workspace/snapshot/batch_requests/ 留档）
root-measurer batch <path1> <path2> [path3 ...] [--workspace DIR] [默认选项...] [--format {json,text}]
```

**参数优先级**

`清单中逐样本设置` > `清单顶层 defaults` > `命令行默认参数` > `内置默认值`

**JSON 清单示例（`inputs.json`）**

```json
{
  "defaults": {
    "section_workers": 2,
    "vertical_axis": "z",
    "down_sign": -1
  },
  "inputs": [
    "demo_inputs/straight",
    {
      "id": "ct_label1",
      "path": "root_ct.tif",
      "voxel_spacing": [0.05, 0.05, 0.20],
      "voxel_axis_order": "zyx",
      "voxel_unit": "mm",
      "voxel_labels": [1],
      "voxel_resample_pitch": 0.05
    },
    {
      "id": "mesh_case",
      "path": "root.ply",
      "mesh_target_pitch": 0.05,
      "mesh_target_reason": "输入最小特征尺度"
    }
  ]
}
```

**示例**

```powershell
# 使用 JSON 清单
root-measurer batch runs/inputs.json --workspace runs/batch_ws --format text

# 直接传入多个体素文件共享参数
root-measurer batch sample_01.npy sample_02.npy --workspace runs/batch_ws --voxel-pitch 0.05 --voxel-unit mm --section-workers 2 --format text
```

---

### 3.7 `list` — 列出工作区运行与批次记录

只读扫描工作区，按时间倒序列出全部单模型测量与批量运行记录，显示运行编号（`run001`）、更新时间、模型标签、路径数、单分支半径有效率、精度状态和完整轴状态。

**语法**

```powershell
root-measurer list [--workspace DIR] [--kind {all,deliveries,batches}] [--format {text,json}] [--pretty]
```

**示例**

```powershell
root-measurer list --workspace runs/default
root-measurer list --workspace runs/default --kind deliveries --format json --pretty
```

---

### 3.8 `inspect` — 只读元数据与结果检查器

自动识别目标类型并输出结构化摘要，绝不修改原文件或启动计算进程。支持六类目标：

1. **工作区目录**（含 `ROOT_MEASURER_WORKSPACE.json`）：单模型/批次数及最近运行。
2. **单模型运行目录 / `*_delivery.json` / `*_measurement.json` / 前缀**：运行编号、来源、尺度、核心参数（长度/半径/体积/表面积）、端点状态、精度验收状态、缺失项汇总及全部关联文件路径。
3. **批次目录 / `batch_summary.json`**：总样本数、失败/取消统计、逐样本状态与核心指标。
4. **原生实体目录 / `entity_prediction.json`**：名称、占据体素数、格距、裁块数与标定信息。
5. **三维体素（`.npy` / `.npz` / `.tif` / `.tiff`）**：形状、数据类型、NPZ 键名、内嵌 OME-TIFF/NPZ 采集元数据、标签预览，以及是否各向异性（需显式重采样提示）。
6. **三角网格（`.ply`）**：文件大小、格式及顶点/面数量（仅读取 PLY 头）。

**语法**

```powershell
root-measurer inspect <target> [--array-key KEY] [--metadata JSON] [--format {text,json}] [--pretty]
```

**示例**

```powershell
# 测量前检查 CT 体素元数据与标签
root-measurer inspect root_ct.tif

# 测量后检查单次运行摘要
root-measurer inspect runs/default/results/model_delivery_local/run001

# 输出机器可读 JSON
root-measurer inspect runs/default/results/model_delivery_local/run001 --format json --pretty
```

---

### 3.9 `export` — SHA 校验后导出单份结果数据

与浏览器结果页下载使用同一套校验逻辑：导出前严格核验原测量与源文件的 SHA-256 及字节数，并在表格中附带外部评分与整连通截面验收列。若输出文件已存在则拒绝覆盖。

**语法**

```powershell
root-measurer export <target> --kind <kind> --output <file> [--vertical-axis {x,y,z}] [--down-sign {-1,1}] [--format {json,text}] [--pretty]
```

**支持的 `--kind` 类型**

| `--kind` 值 | 格式 | 内容说明 |
| --- | --- | --- |
| `paths` | CSV | 路径级长度、端点状态、均值/极值半径及覆盖率 |
| `samples` | CSV | 沿线全部采样站点的三维坐标、单分支半径与整连通截面半径 |
| `graph` | JSON | 唯一边中心线图、路径定义、覆盖率与外部验证绑定 |
| `parameters` | CSV | 整模型参数表（含长度、半径、体积、表面积及形态指标） |
| `parameters_json` | JSON | 整模型参数完整 JSON（含验证与整连通验收对象） |
| `morphology` | CSV | 按指定 `--vertical-axis` / `--down-sign` 计算的 17 项形态指标 |
| `morphology_json` | JSON | 形态完整 JSON（含三维盒计数全部尺度与相位明细） |
| `depth_profile` | CSV | 10 层等深区间的根长、占比与原实体体积分布 |

**示例**

```powershell
root-measurer export runs/default/results/model_delivery_local/run001 --kind parameters --output exports/straight_params.csv
root-measurer export runs/default/results/model_delivery_local/run001 --kind depth_profile --vertical-axis y --down-sign 1 --output exports/depth_y.csv
```

---

### 3.10 `morphology` — 增量植物形态分析

校验原测量与源实体哈希后，按指定竖直方向增量计算 17 项形态指标与 10 层深度分布，在未使用的前缀下写出 3 个文件（`_morphology.json`、`_morphology.csv`、`_depth_profile.csv`），不改写历史测量文件。定义与规则见 [morphology.md](morphology.md)。

**语法**

```powershell
root-measurer morphology <measurement.json> --output <prefix> [--vertical-axis {x,y,z}] [--down-sign {-1,1}] [--format {json,text}] [--pretty]
```

**示例**

```powershell
root-measurer morphology runs/default/results/model_delivery_local/run001/model_measurement.json --output runs/default/analysis/morph_z_down --vertical-axis z --down-sign -1
```

---

### 3.11 `phenotype` — 增量表型分布与根轴标注

对已有测量计算直径分级、空间倾角/朝向/方位/径向分布以及可人工核对的连续根轴性状，在未使用前缀下写出 7 个文件（`_phenotyping.json`、`_annotations.json`、`_distributions.csv`、`_axes.csv`、`_branches.csv`、`_profiles.csv`、`_summaries.csv`）。详细定义见 [phenotyping.md](phenotyping.md)。

**语法**

```powershell
root-measurer phenotype <measurement.json> --output <prefix>
                        [--annotations FILE] [--settings FILE]
                        [--root-base NODE_ID ...] [--confirm-component COMP_ID ...]
                        [--vertical-axis {x,y,z}] [--down-sign {-1,1}]
                        [--diameter-thresholds D1 D2 ...] [--depth-bins N]
                        [--origin OX OY OZ] [--radial-thresholds R1 R2 ...]
                        [--tangent-window W] [--diameter-offset O] [--diameter-window W]
                        [--format {json,text}] [--pretty]
```

**常用选项说明**

| 参数 | 说明 |
| --- | --- |
| `--annotations` | 与当前测量 SHA-256 绑定的标注 JSON（可复用工作台或上一次导出） |
| `--settings` | 完整设置对象 JSON 文件；命令行显式参数优先于该文件 |
| `--root-base` | 现有图节点编号（可重复）；每个树分量至多指定一个根基 |
| `--confirm-component` | 显式确认已核对的无环树分量编号（可重复；存在未决分叉时拒绝确认） |
| `--origin OX OY OZ` | 位置方位（0–360°）与水平径向分布参考点（使用输出长度单位） |
| `--diameter-thresholds` | 直径内部边界（自动补 `0` 与 `∞` 上界） |
| `--tangent-window` / `--diameter-offset` / `--diameter-window` | 局部母侧根夹角窗口、距分叉避让距离与粗度统计窗口（使用输出长度单位） |

**示例**

```powershell
# 1. 先计算无需根基的直径与无向方向分布
root-measurer phenotype runs/default/results/model_delivery_local/run001/model_measurement.json --output runs/traits/step1/model

# 2. 指定根基节点并自定义直径分级
root-measurer phenotype runs/default/results/model_delivery_local/run001/model_measurement.json --root-base 0 --diameter-thresholds 0.2 0.5 1.0 --output runs/traits/step2/model

# 3. 核对候选续接后复用标注并确认分量 0
root-measurer phenotype runs/default/results/model_delivery_local/run001/model_measurement.json --annotations runs/traits/step2/model_annotations.json --confirm-component 0 --output runs/traits/step3/model
```

---

### 3.12 `length` — 显式根段区间三维弧长查询

严格按用户指定的单段或多段路径区间累计三维弧长，**绝不搜索最短路径或替代连接**。区间起止位置使用**模型单位的路径弧长**；结果依据已记录尺度换算为 `mm` 或模型单位。

**语法**

```powershell
# 单区间查询
root-measurer length <measurement.json> --path <path_id> --start <arc> --end <arc> [--format {json,text}] [--pretty]

# 多段有序区间查询（可重复 --interval）
root-measurer length <measurement.json> --interval PATH1:START1:END1 [--interval PATH2:START2:END2 ...] [--format {json,text}] [--pretty]
```

**示例**

```powershell
root-measurer length runs/default/results/model_delivery_local/run001/model_measurement.json --path path00000 --start 0.1 --end 0.8 --pretty
root-measurer length runs/default/results/model_delivery_local/run001/model_measurement.json --interval path00000:0.2:1.0 --interval path00001:0.0:0.4 --pretty
```

---

### 3.13 `radius` — 连续轴位置原实体截面半径查询

在原实体（立方体并集或原始三角面）上现场切割计算整个连通材料截面的面积等效半径 $\sqrt{A/\pi}$（扣除孔洞面积，分叉混合截面显式标注），不插值已保存采样点。

**语法**

```powershell
root-measurer radius <measurement.json> --path <path_id> --arc <arc> [--normal NX NY NZ] [--format {json,text}] [--pretty]
```

**示例**

```powershell
root-measurer radius runs/default/results/model_delivery_local/run001/model_measurement.json --path path00000 --arc 0.5317 --pretty
root-measurer radius runs/default/results/model_delivery_local/run001/model_measurement.json --path path00000 --arc 0.5317 --normal 0 0 1 --pretty
```

---

### 3.14 `score` — 独立参考评分

使用独立参考图 `reference_graph.json` 评估整连通截面引擎（`native_plane_geos_connected_v004`）下的总长误差、加权半径误差与参考覆盖率，并写出绑定测量 SHA 的 `*_connected_section_validation.json` sidecar。预测阶段不读取参考文件。

**语法**

```powershell
root-measurer score <measurement.json> --reference <reference_graph.json> --output <score.json> [--format {json,text}] [--pretty]
```

**示例**

```powershell
root-measurer score runs/default/results/model_delivery_local/run001/model_measurement.json --reference runs/demo_inputs/straight/reference_graph.json --output runs/default/analysis/straight_score.json --pretty
```

---

## 4. 典型端到端工作流

### 配方 A：30 秒快速验证全链

```powershell
root-measurer demo --output runs/demo_inputs --case straight
root-measurer measure runs/demo_inputs/straight --workspace runs/demo_ws --scale-mm 100 --format text
root-measurer list --workspace runs/demo_ws
root-measurer inspect runs/demo_ws/results/model_delivery_local/run001
root-measurer view runs/demo_ws/results/model_delivery_local/run001 --open-browser
```

### 配方 B：CT / MRI 各向异性体素测量与导出

```powershell
# 1. 先检查体素形状、内嵌间距与标签分布
root-measurer inspect root_ct.tif

# 2. 指定标签与显式等距重采样间距执行 4 进程截面测量
root-measurer measure root_ct.tif --workspace runs/ct_ws --voxel-spacing 0.05 0.05 0.20 --voxel-axis-order zyx --voxel-unit mm --voxel-labels 1 --voxel-resample-pitch 0.05 --section-workers 4 --format text

# 3. 导出参数 CSV 与 Y 轴向下的 10 层深度分布
root-measurer export runs/ct_ws/results/model_delivery_local/run001 --kind parameters --output runs/ct_ws/analysis/ct_params.csv
root-measurer export runs/ct_ws/results/model_delivery_local/run001 --kind depth_profile --vertical-axis y --down-sign 1 --output runs/ct_ws/analysis/ct_depth_y.csv
```

### 配方 C：混合批次测量与结果巡检

```powershell
root-measurer batch runs/inputs.json --workspace runs/batch_ws --section-workers 2 --format text
root-measurer list --workspace runs/batch_ws --kind batches
root-measurer inspect runs/batch_ws/results/model_delivery_local/run001
```

---

## 5. 常见错误码与排查

| 错误信息 | 原因与解决方法 |
| --- | --- |
| `WORKSPACE_MUST_BE_OUTSIDE_INSTALLED_PACKAGE` | `--workspace` 指向了 `root_measurer` 安装包内部；请改为外部目录（如 `runs/my_ws`） |
| `USE_EMPTY_FOLDER_OR_EXISTING_MEASURER_WORKSPACE` | `--workspace` 指向了已有无关文件的目录；请新建空目录或指定已有工作区 |
| `ANISOTROPIC_VOXELS_REQUIRE_EXPLICIT_RESAMPLE_PITCH` | 输入三维体素三轴间距不等；必须显式提供 `--voxel-resample-pitch`（或 `import-volume` 的 `--resample-pitch`） |
| `POSITIVE_FINITE_VOXEL_PITCH_REQUIRED` | `.npy` 等无内嵌间距体素未指定分辨率；请提供 `--voxel-pitch`、`--voxel-spacing` 或 `--voxel-metadata` |
| `NPZ_ARRAY_KEY_REQUIRED` | `.npz` 内包含多个三维数组；先用 `root-measurer inspect file.npz` 查看键名，再通过 `--voxel-array-key` / `--array-key` 指定 |
| `EXPORT_OUTPUT_EXISTS` / `MORPHOLOGY_OUTPUT_EXISTS` | 目标导出文件已存在；工具拒绝静默覆盖，请更换新文件名或新前缀 |
| `ONE_LOCAL_MEASUREMENT_AT_A_TIME` | 工作台同时只运行一个受监督单模型或批量测量任务，待当前任务结束或取消后再启动 |
| `ORIGINAL_ENTITY_CHANGED` / `MEASUREMENT_CHANGED` | 原测量或源输入文件在测量后发生字节变化；请核对原始文件完整性，勿修改历史产物 |
