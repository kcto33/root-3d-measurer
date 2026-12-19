"""Portable local CLI; no historical experiment or cloud account is required."""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import __version__
from .api import (
    MeasurementError,
    export_delivery,
    import_volume,
    inspect_target,
    list_workspace,
    measure,
    morphology,
    phenotype,
    query_length,
    query_radius,
    resolve_delivery_prefix,
)
from .runtime import activate, initialize_workspace, script, unused_run


CLI_EPILOG = """常用示例 / Quick Examples:
  root-measurer demo --output runs/demo_inputs --case straight
  root-measurer measure runs/demo_inputs/straight --workspace runs/default --scale-mm 100
  root-measurer list --workspace runs/default
  root-measurer inspect runs/default/results/model_delivery_local/run001
  root-measurer view runs/default/results/model_delivery_local/run001 --open-browser
  root-measurer export runs/default/results/model_delivery_local/run001 --kind parameters --output out/params.csv
  root-measurer batch sample_a.npy sample_b.tif --workspace runs/batch --voxel-pitch 0.05 --voxel-unit mm
  root-measurer gui --workspace runs/default --open-browser

完整命令手册见 docs/cli.md。"""


def _add_output_options(subparser, *, default_format="json"):
    subparser.add_argument(
        "--format",
        dest="output_format",
        choices=["json", "text"],
        default=default_format,
        help=f"输出格式（默认 {default_format}）",
    )
    subparser.add_argument("--pretty", action="store_true", help="格式化缩进 JSON 输出")


def _parse_interval_spec(spec):
    parts = str(spec).rsplit(":", 2)
    if len(parts) != 3 or not parts[0].strip():
        raise ValueError(f"INVALID_INTERVAL_SPEC: expected PATH_ID:START:END, got {spec!r}")
    try:
        start = float(parts[1])
        end = float(parts[2])
    except ValueError as exc:
        raise ValueError(f"INVALID_INTERVAL_SPEC: numeric START/END required in {spec!r}") from exc
    return {"path_id": parts[0].strip(), "start": start, "end": end}


def _fmt_num(value, digits=6):
    if value is None:
        return "不可用"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}g}"
    return str(value)


def _fmt_pct(value):
    if value is None:
        return "未评分"
    return f"{value * 100:.2f}%"


def _emit(payload, output_format="json", pretty=False, text_renderer=None):
    if output_format == "text" and text_renderer is not None:
        print(text_renderer(payload))
    else:
        indent = 2 if pretty else None
        print(json.dumps(payload, ensure_ascii=False, indent=indent))


def _render_list_text(data):
    lines = [f"工作区: {data['workspace']}"]
    deliveries = data.get("deliveries") or []
    batches = data.get("batches") or []
    if "deliveries" in data:
        lines.append(f"\n[单模型结果] 共 {len(deliveries)} 条")
        if not deliveries:
            lines.append("  （暂无单模型测量结果）")
        else:
            lines.append(f"  {'运行':<8} {'时间':<19} {'模型名称':<24} {'路径':>5} {'半径有效率':>10} {'精度状态':<26} {'完整轴状态'}")
            lines.append("  " + "-" * 116)
            for item in deliveries:
                label = str(item.get("label") or "")[:24]
                lines.append(
                    f"  {str(item.get('run_id') or '-'):<8} "
                    f"{str(item.get('updated_at') or '-'):<19} "
                    f"{label:<24} "
                    f"{str(item.get('paths') if item.get('paths') is not None else '-'):>5} "
                    f"{_fmt_pct(item.get('V_radius_out')):>10} "
                    f"{str(item.get('precision_status') or 'NOT_SCORED'):<26} "
                    f"{str(item.get('complete_length_status') or '-')}"
                )
    if "batches" in data:
        lines.append(f"\n[批量记录] 共 {len(batches)} 条")
        if not batches:
            lines.append("  （暂无批量测量记录）")
        else:
            lines.append(f"  {'运行':<8} {'时间':<19} {'状态':<26} {'总数':>5} {'完整轴':>6} {'失败':>4} {'取消':>4} {'耗时(s)':>9}")
            lines.append("  " + "-" * 92)
            for b in batches:
                elapsed = f"{b['elapsed_seconds']:.1f}" if isinstance(b.get("elapsed_seconds"), (int, float)) else "-"
                lines.append(
                    f"  {str(b.get('run_id') or '-'):<8} "
                    f"{str(b.get('updated_at') or '-'):<19} "
                    f"{str(b.get('status') or '-'):<26} "
                    f"{str(b.get('total') if b.get('total') is not None else '-'):>5} "
                    f"{str(b.get('complete_lengths') if b.get('complete_lengths') is not None else '-'):>6} "
                    f"{str(b.get('failed_count') if b.get('failed_count') is not None else '-'):>4} "
                    f"{str(b.get('cancelled_count') if b.get('cancelled_count') is not None else '-'):>4} "
                    f"{elapsed:>9}"
                )
    return "\n".join(lines)


def _render_inspect_text(data):
    kind = data.get("kind")
    lines = [f"类型: {kind}", f"路径: {data.get('path')}"]
    if kind == "workspace":
        lines.append(f"单模型结果数: {data['delivery_count']}  |  批次数: {data['batch_count']}")
        if data.get("latest_deliveries"):
            lines.append("最近结果: " + ", ".join(f"{d['run_id']}({d['label']})" for d in data["latest_deliveries"][:5]))
    elif kind == "native_entity":
        lines.append(f"名称: {data.get('root')}")
        lines.append(f"占据体素数: {data.get('occupied_cells')}  |  格距: {_fmt_num(data.get('pitch'))}  |  裁块数: {data.get('field_count')}")
        if data.get("calibration"):
            lines.append(f"标定信息: {json.dumps(data['calibration'], ensure_ascii=False)}")
    elif kind == "voxel_volume":
        lines.append(f"文件大小: {data.get('bytes')} bytes  |  数组形状: {data.get('shape')}  |  类型: {data.get('dtype')}")
        if data.get("array_key"):
            lines.append(f"NPZ 键名: {data['array_key']}")
        if data.get("nonzero_count") is not None:
            lines.append(f"非零体素数: {data['nonzero_count']} / {data.get('elements')}")
        if data.get("unique_labels") is not None:
            lines.append(f"标签预览({data.get('unique_label_count')} 种): {data['unique_labels']}")
        if data.get("metadata"):
            lines.append(f"采集元数据: {json.dumps(data['metadata'], ensure_ascii=False)}")
        if data.get("anisotropic_spacing") is True:
            lines.append("提示: 检测到各向异性间距，测量或导入时必须显式提供 --voxel-resample-pitch / --resample-pitch。")
        if data.get("array_error"):
            lines.append(f"数组提示: {data['array_error']}")
    elif kind == "triangle_ply":
        lines.append(f"文件大小: {data.get('bytes')} bytes  |  格式: {data.get('format')}  |  元素: {data.get('elements')}")
    elif kind == "batch":
        lines.append(
            f"运行: {data.get('run_id')}  |  状态: {data.get('status')}  |  总数: {data.get('total')}  |  "
            f"失败: {data.get('failed_count')}  |  取消: {data.get('cancelled_count')}  |  耗时: {_fmt_num(data.get('elapsed_seconds'))}s"
        )
        for row in data.get("measurements") or []:
            length = row.get("model_length") if row.get("complete_length") else row.get("extracted_axis_length")
            lines.append(
                f"  - {row.get('sample_id')}: {row.get('run_status')} / {row.get('status')} | "
                f"长度={_fmt_num(length)} {row.get('unit') or ''} | 体积={_fmt_num(row.get('volume'))}"
                + (f" | 错误={row['error']}" if row.get("error") else "")
            )
    elif kind == "measurement":
        lines.append(f"运行: {data.get('run_id')}  |  标签: {data.get('case_label')}  |  来源: {data.get('provenance')}")
        lines.append(f"测量状态: {data.get('status')}  |  单位: {data.get('unit')}  |  尺度(mm/模型单位): {data.get('scale_mm_per_model_unit')}")
        val = data.get("validation") or {}
        if val and not val.get("error"):
            lines.append(
                f"完整轴状态: {val.get('complete_length_status')}  |  精度状态: {val.get('precision_status')}  |  "
                f"几何端点: {val.get('estimated_geometric_endpoint_count')}/{val.get('geometric_endpoint_count')}"
            )
        metrics = data.get("metrics") or {}
        if metrics:
            lines.append("\n核心参数:")
            for key in ("model_length", "extracted_axis_length", "connected_section_radius_mean", "radius_mean", "volume", "surface_area"):
                m = metrics.get(key)
                if m:
                    cov = f" (覆盖 {_fmt_pct(m['covered_arc_fraction'])})" if m.get("covered_arc_fraction") is not None else ""
                    lines.append(f"  - {m.get('label') or key}: {_fmt_num(m.get('value'))} {m.get('unit') or ''}{cov}")
        lines.append(f"\n缺失/未解决项: {data.get('failure_count')} 项" + (f" ({data['failure_codes']})" if data.get("failure_codes") else ""))
    return "\n".join(lines)


def _render_measure_text(data):
    params = data.get("parameters") or {}
    lines = [
        f"测量输出前缀: {data.get('prefix')}",
        f"单位: {params.get('unit', 'model_units')}  |  完整长度可用: {'是' if params.get('complete_model_length_available') else '否'}",
    ]
    for m in (params.get("metrics") or [])[:10]:
        cov = f" · 有效弧长 {_fmt_pct(m['covered_arc_fraction'])}" if m.get("covered_arc_fraction") is not None else ""
        lines.append(f"  - {m.get('label') or m.get('parameter')}: {_fmt_num(m.get('value'))} {m.get('unit') or ''}{cov}")
    return "\n".join(lines)


def _render_simple_kv(data):
    return "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}" for k, v in data.items())


def parser():
    activate()
    from root_measurement_inputs import add_volume_options
    ap = argparse.ArgumentParser(
        prog="root-measurer",
        description="根系三维测量器 / Root 3D Measurer — 本地离线三维根系长度、原实体截面半径、形态与表型分析命令行工具",
        epilog=CLI_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", action="version", version=__version__)
    commands = ap.add_subparsers(dest="command", required=True)

    gui = commands.add_parser("gui", help="启动本地浏览器工作台（仅监听 127.0.0.1）")
    gui.add_argument("--workspace", type=Path, default=Path("runs/default"), help="外部可写工作区目录（默认 runs/default）")
    gui.add_argument("--input", type=Path, action="append", default=[], help="启动时预注册的模型路径（可重复）")
    gui.add_argument("--port", type=int, default=0, help="监听端口（默认 0 自动分配）")
    gui.add_argument("--open-browser", action="store_true", help="启动后自动打开系统默认浏览器")

    one = commands.add_parser("measure", help="测量原生实体包、三维体素文件（.npy/.npz/.tif）或闭合三角面 PLY")
    one.add_argument("model", type=Path, help="原生实体目录/entity_prediction.json、三维体素或闭合 PLY 路径")
    one.add_argument("--workspace", type=Path, default=Path("runs/default"), help="结果写入的工作区目录")
    one.add_argument("--scale-mm", type=float, help="每模型单位对应的毫米数；留空则使用体素单位或模型单位")
    one.add_argument("--max-memory-mb", type=int, default=8192, help="工作进程树内存上限 MiB（默认 8192）")
    one.add_argument("--section-workers", type=int, default=1, help="独立截面查询进程数（默认 1）")
    add_volume_options(one)
    one.add_argument("--mesh-target-pitch", type=float, help="PLY 网格目标格距（模型单位）")
    one.add_argument("--mesh-target-reason", default="", help="PLY 目标格距依据说明（不得引用真值）")
    _add_output_options(one, default_format="json")

    imp = commands.add_parser("import-volume", help="将通用三维二值/标签体素（.npy/.npz/.tif）转为 SHA 绑定原生实体包")
    imp.add_argument("source", type=Path, help="三维体素文件路径（.npy/.npz/.tif/.tiff）")
    imp.add_argument("--output", type=Path, required=True, help="新输出目录（不可为已有非空目录）")
    add_volume_options(imp, short=True)
    imp.add_argument("--label", default=None, help="自定义实体名称标签")
    _add_output_options(imp, default_format="json")

    batch = commands.add_parser("batch", help="批量测量混合原生实体、体素和网格；支持 JSON 清单或直接传入多个路径")
    batch.add_argument("inputs", nargs="+", type=Path, help="批量清单 JSON 文件，或直接传入一个或多个模型路径")
    batch.add_argument("--workspace", type=Path, default=Path("runs/default"), help="结果写入的工作区目录")
    batch.add_argument("--scale-mm", type=float, help="默认每模型单位毫米数（逐样本配置优先）")
    batch.add_argument("--max-memory-mb", type=int, default=8192, help="单样本工作进程树内存上限 MiB（默认 8192）")
    batch.add_argument("--section-workers", type=int, default=1, help="独立截面查询进程数（默认 1）")
    add_volume_options(batch)
    batch.add_argument("--mesh-target-pitch", type=float, help="默认 PLY 目标格距")
    batch.add_argument("--mesh-target-reason", default="", help="默认 PLY 目标格距依据")
    _add_output_options(batch, default_format="json")

    ls = commands.add_parser("list", help="列出工作区内的历史单模型测量与批量运行记录")
    ls.add_argument("--workspace", type=Path, default=Path("runs/default"), help="目标工作区目录（默认 runs/default）")
    ls.add_argument("--kind", choices=["all", "deliveries", "batches"], default="all", help="筛选记录类型（默认 all）")
    _add_output_options(ls, default_format="text")

    insp = commands.add_parser("inspect", help="只读检查工作区、测量结果、批次、原生实体、体素文件或 PLY 元数据")
    insp.add_argument("target", type=Path, help="待检查的文件或目录路径")
    insp.add_argument("--array-key", help="检查多数组 NPZ 时指定的三维数组键名")
    insp.add_argument("--metadata", type=Path, help="检查体素文件时附加的采集元数据 JSON")
    _add_output_options(insp, default_format="text")

    view = commands.add_parser("view", help="以只读本地网页模式查看单份测量交付结果")
    view.add_argument("target", type=Path, help="运行目录、*_delivery.json、*_measurement.json 或交付前缀")
    view.add_argument("--port", type=int, default=0, help="监听端口（默认 0 自动分配）")
    view.add_argument("--open-browser", action="store_true", help="启动后自动打开系统默认浏览器")

    exp = commands.add_parser("export", help="校验 SHA 绑定后导出单份测量的 CSV 或 JSON 数据")
    exp.add_argument("target", type=Path, help="运行目录、*_delivery.json、*_measurement.json 或交付前缀")
    exp.add_argument(
        "--kind",
        required=True,
        choices=["paths", "samples", "graph", "parameters", "parameters_json", "morphology", "morphology_json", "depth_profile"],
        help="导出数据类型",
    )
    exp.add_argument("--output", type=Path, required=True, help="目标文件路径（已有文件拒绝覆盖）")
    exp.add_argument("--vertical-axis", choices=["x", "y", "z"], default="z", help="形态导出使用的竖直轴（默认 z）")
    exp.add_argument("--down-sign", type=int, choices=[-1, 1], default=-1, help="形态导出使用的向下符号（默认 -1）")
    _add_output_options(exp, default_format="json")

    demo = commands.add_parser("demo", help="现场生成可复现小型合成实体；无需下载外部数据")
    demo.add_argument("--output", type=Path, required=True, help="输出根目录（新子目录不可预先存在）")
    demo.add_argument("--case", choices=["straight", "curve", "branching_y", "loop"], default="straight", help="示例形态类型")
    _add_output_options(demo, default_format="json")

    length = commands.add_parser("length", help="计算显式指定根段区间的三维弧长（不搜索替代路径）")
    length.add_argument("measurement", type=Path, help="已有 *_measurement.json 路径")
    length.add_argument("--path", help="单区间查询的路径 ID（例如 path00000）")
    length.add_argument("--start", type=float, help="单区间起点弧长（模型单位）")
    length.add_argument("--end", type=float, help="单区间终点弧长（模型单位）")
    length.add_argument("--interval", action="append", default=[], metavar="PATH:START:END", help="可重复的多段有序区间，例如 path00000:0.1:0.8")
    _add_output_options(length, default_format="json")

    radius = commands.add_parser("radius", help="在连续轴位置现场计算原实体连通截面等效半径")
    radius.add_argument("measurement", type=Path, help="已有 *_measurement.json 路径")
    radius.add_argument("--path", required=True, help="路径 ID（例如 path00000）")
    radius.add_argument("--arc", type=float, required=True, help="沿路径弧长位置（模型单位）")
    radius.add_argument("--normal", type=float, nargs=3, metavar=("NX", "NY", "NZ"), help="可选自定义截面法向量")
    _add_output_options(radius, default_format="json")

    score = commands.add_parser("score", help="独立参考评分；预测阶段不读取参考文件")
    score.add_argument("measurement", type=Path, help="已有 *_measurement.json 路径")
    score.add_argument("--reference", type=Path, required=True, help="独立参考图 reference_graph.json 路径")
    score.add_argument("--output", type=Path, required=True, help="评分输出 JSON 路径")
    _add_output_options(score, default_format="json")

    morph = commands.add_parser("morphology", help="增量计算 17 项原实体形态指标与 10 层深度分布；不改写原测量")
    morph.add_argument("measurement", type=Path, help="已有 *_measurement.json 路径")
    morph.add_argument("--output", type=Path, required=True, help="新输出前缀；已有文件拒绝覆盖")
    _add_output_options(morph, default_format="json")

    for command in (one, batch, morph):
        command.add_argument("--vertical-axis", choices=["x", "y", "z"], default="z", help="竖直坐标轴（默认 z）")
        command.add_argument("--down-sign", type=int, choices=[-1, 1], default=-1, help="向下方向符号（默认 -1）")

    traits = commands.add_parser("phenotype", help="增量计算直径/空间分布与可人工确认的根轴表型性状；另存 7 个文件")
    traits.add_argument("measurement", type=Path, help="已有 *_measurement.json 路径")
    traits.add_argument("--output", type=Path, required=True, help="未使用的新输出前缀")
    traits.add_argument("--annotations", type=Path, help="与测量 SHA 绑定的标注 JSON")
    traits.add_argument("--settings", type=Path, help="可选的分析设置 JSON 对象")
    traits.add_argument("--root-base", type=int, action="append", help="现有图节点 ID；每个树分量一个根基")
    traits.add_argument("--confirm-component", type=int, action="append", help="显式确认已核对的分量编号")
    traits.add_argument("--vertical-axis", choices=["x", "y", "z"])
    traits.add_argument("--down-sign", type=int, choices=[-1, 1])
    traits.add_argument("--diameter-thresholds", dest="diameter_edges", type=float, nargs="+", help="直径分级内部分界值")
    traits.add_argument("--depth-bins", type=int, help="等深层数（1–512）")
    traits.add_argument("--origin", type=float, nargs=3, metavar=("OX", "OY", "OZ"), help="径向/位置方位分布参考原点（输出长度单位）")
    traits.add_argument("--radial-thresholds", dest="radial_edges", type=float, nargs="+", help="水平径向距离内部分界值")
    traits.add_argument("--tangent-window", type=float, help="局部角度拟合窗口长度")
    traits.add_argument("--diameter-offset", type=float, help="粗度统计距分叉避让距离")
    traits.add_argument("--diameter-window", type=float, help="粗度统计窗口长度")
    _add_output_options(traits, default_format="json")
    return ap


def _is_batch_manifest(path):
    if not path.is_file() or path.suffix.lower() != ".json":
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        return True
    return isinstance(data, dict) and "inputs" in data and "all_source_negative_cells_accounted" not in data


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        activate()
        if args.command == "gui":
            from root_model_delivery_service import serve_workspace
            root = initialize_workspace(args.workspace)
            serve_workspace(root, args.port, args.open_browser, input_paths=args.input)
        elif args.command == "view":
            from types import SimpleNamespace
            from serve_model_delivery import serve_native
            prefix = resolve_delivery_prefix(args.target)
            deliv_path = prefix.with_name(prefix.name + "_delivery.json")
            if not deliv_path.is_file():
                raise FileNotFoundError(f"Delivery file not found: {deliv_path}")
            data = json.loads(deliv_path.read_text(encoding="utf-8-sig"))
            if data.get("schema_version") != "root-native-delivery-v001":
                raise ValueError("UNSUPPORTED_DELIVERY_SCHEMA_FOR_VIEW")
            serve_native(prefix, SimpleNamespace(port=args.port, open_browser=args.open_browser), data)
        elif args.command == "list":
            data = list_workspace(args.workspace)
            if args.kind == "deliveries":
                data = {"workspace": data["workspace"], "deliveries": data["deliveries"]}
            elif args.kind == "batches":
                data = {"workspace": data["workspace"], "batches": data["batches"]}
            _emit(data, args.output_format, args.pretty, _render_list_text)
        elif args.command == "inspect":
            data = inspect_target(args.target, array_key=args.array_key, metadata=args.metadata)
            _emit(data, args.output_format, args.pretty, _render_inspect_text)
        elif args.command == "export":
            info = export_delivery(
                args.target,
                args.kind,
                args.output,
                vertical_axis=args.vertical_axis,
                down_sign=args.down_sign,
            )
            _emit(info, args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "import-volume":
            info = import_volume(
                args.source,
                args.output,
                pitch=args.pitch,
                axis_order=args.axis_order,
                threshold=args.threshold,
                array_key=args.array_key,
                label=args.label,
                spacing=args.spacing, labels=args.labels, unit=args.unit, metadata=args.metadata,
                resample_pitch=args.resample_pitch,
            )
            _emit(info, args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "measure":
            result = measure(args.model, workspace=args.workspace, scale_mm=args.scale_mm,
                max_memory_mb=args.max_memory_mb, mesh_target_pitch=args.mesh_target_pitch,
                mesh_target_reason=args.mesh_target_reason, vertical_axis=args.vertical_axis,
                down_sign=args.down_sign, section_workers=args.section_workers,
                voxel_pitch=args.voxel_pitch, voxel_axis_order=args.voxel_axis_order,
                voxel_threshold=args.voxel_threshold, voxel_array_key=args.voxel_array_key,
                voxel_spacing=args.voxel_spacing, voxel_labels=args.voxel_labels, voxel_unit=args.voxel_unit,
                voxel_metadata=args.voxel_metadata, voxel_resample_pitch=args.voxel_resample_pitch)
            _emit({"prefix": str(result.prefix), "parameters": result.parameters}, args.output_format, args.pretty, _render_measure_text)
        elif args.command == "batch":
            if isinstance(args.section_workers, bool) or not isinstance(args.section_workers, int) or args.section_workers < 1:
                raise ValueError("POSITIVE_SECTION_WORKERS_REQUIRED")
            root = initialize_workspace(args.workspace)
            folder = unused_run(root)
            from root_measurement_inputs import DEFAULTS
            defaults = {k: getattr(args, k) for k in DEFAULTS if hasattr(args, k)}
            if len(args.inputs) == 1 and (
                _is_batch_manifest(args.inputs[0])
                or (not args.inputs[0].exists() and args.inputs[0].suffix.lower() == ".json")
            ):
                manifest_path = args.inputs[0].expanduser().resolve()
                manifest_base = manifest_path.parent
            else:
                requests = root / "snapshot/batch_requests"
                requests.mkdir(exist_ok=True)
                manifest_path = requests / (folder.name + ".json")
                manifest_base = Path.cwd()
                with manifest_path.open("x", encoding="utf-8") as stream:
                    json.dump(
                        {"inputs": [str(p.expanduser().resolve()) for p in args.inputs], "defaults": defaults},
                        stream,
                        ensure_ascii=False,
                        default=str,
                    )
            cmd = [sys.executable, "-B", str(script("measure_model_batch.py")), "--manifest",
                   str(manifest_path), "--manifest-base", str(manifest_base), "--output-dir", str(folder),
                   "--max-memory-mb", str(args.max_memory_mb), "--section-workers", str(args.section_workers),
                   "--vertical-axis", args.vertical_axis, "--down-sign", str(args.down_sign),
                   "--defaults-json", json.dumps(defaults, default=str)]
            rc = subprocess.call(cmd, env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
            if rc == 0 and args.output_format == "text" and (folder / "batch_summary.json").is_file():
                print(_render_inspect_text(inspect_target(folder)))
            return rc
        elif args.command == "morphology":
            from root_model_morphology import morphology_csv
            from root_model_delivery_exports import write_json
            value = morphology(args.measurement, vertical_axis=args.vertical_axis, down_sign=args.down_sign)
            prefix = args.output.resolve()
            targets = [prefix.with_name(prefix.name+suffix) for suffix in ("_morphology.json", "_morphology.csv", "_depth_profile.csv")]
            if any(p.exists() for p in targets):
                raise ValueError("MORPHOLOGY_OUTPUT_EXISTS")
            prefix.parent.mkdir(parents=True, exist_ok=True)
            write_json(targets[0], value)
            for target, raw in [(targets[1], morphology_csv(value)), (targets[2], morphology_csv(value, profile=True))]:
                with target.open("xb") as stream:
                    stream.write(raw)
            _emit({"files": [str(p) for p in targets]}, args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "phenotype":
            from root_model_delivery_exports import file_reference
            from root_model_phenotyping import ANNOTATION_SCHEMA, export_phenotyping
            profile = json.loads(args.annotations.read_text(encoding="utf-8-sig")) if args.annotations else None
            if args.root_base is not None or args.confirm_component is not None:
                if profile is None:
                    profile = {"schema_version": ANNOTATION_SCHEMA,
                        "measurement_sha256": file_reference(args.measurement)["sha256"],
                        "annotations": {"schema_version": "root-axis-annotations-v001"}}
                annotations = profile["annotations"]
                if args.root_base is not None:
                    annotations["root_bases"] = [{"node_id": n} for n in args.root_base]
                    annotations["endpoint_types"] = [e for e in annotations.get("endpoint_types", [])
                        if e["type"] != "root_base" and e["node_id"] not in args.root_base]
                    for key in ("confirmed_axes", "confirmed_components", "root_types", "junction_continuations"):
                        annotations.pop(key, None)
                if args.confirm_component is not None:
                    annotations["confirmed_components"] = args.confirm_component
            options = json.loads(args.settings.read_text(encoding="utf-8-sig")) if args.settings else {}
            if not isinstance(options, dict):
                raise ValueError("PHENOTYPE_SETTINGS_OBJECT_REQUIRED")
            for key in ("vertical_axis", "down_sign", "diameter_edges", "depth_bins", "origin",
                        "radial_edges", "tangent_window", "diameter_offset", "diameter_window"):
                if getattr(args, key) is not None:
                    options[key] = getattr(args, key)
            value = phenotype(args.measurement, options=options, annotation_profile=profile)
            files = export_phenotyping(value, args.output)
            _emit(
                {"files": files, "architecture_status": value["architecture"]["status"], "partial_axis": value["partial_axis"]},
                args.output_format,
                args.pretty,
                _render_simple_kv,
            )
        elif args.command == "demo":
            from build_native_measurement_acceptance import build
            _emit(build(args.case, args.output.resolve()), args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "length":
            intervals = [_parse_interval_spec(spec) for spec in args.interval]
            if any(v is not None for v in (args.path, args.start, args.end)):
                if args.path is None or args.start is None or args.end is None:
                    raise ValueError("PATH_START_AND_END_REQUIRED")
                intervals.insert(0, {"path_id": args.path, "start": args.start, "end": args.end})
            if not intervals:
                raise ValueError("AT_LEAST_ONE_INTERVAL_REQUIRED: supply --path/--start/--end or --interval PATH:START:END")
            _emit(query_length(args.measurement, intervals), args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "radius":
            _emit(query_radius(args.measurement, args.path, args.arc, normal=args.normal), args.output_format, args.pretty, _render_simple_kv)
        elif args.command == "score":
            from score_native_model_delivery import score
            from root_model_delivery_exports import file_reference, write_json
            output = args.output.resolve()
            output.parent.mkdir(parents=True, exist_ok=True)
            value = score(args.measurement.resolve(), args.reference.resolve(), output,
                          reference_engine="native_plane_geos_connected_v004")
            measured = args.measurement.resolve()
            if not measured.name.endswith("_measurement.json"):
                raise ValueError("MEASUREMENT_FILENAME_REQUIRED")
            sidecar = measured.with_name(measured.name.removesuffix("_measurement.json") + "_connected_section_validation.json")
            write_json(sidecar, dict(measurement=file_reference(measured), score=file_reference(output),
                radius_quantity=value["radius_quantity"], precision_pass=value["precision_pass"], metrics=value["metrics"]))
            _emit(
                {"output": str(output), "sidecar": str(sidecar), "precision_pass": value["precision_pass"], "metrics": value["metrics"]},
                args.output_format,
                args.pretty,
                _render_simple_kv,
            )
        return 0
    except (MeasurementError, ValueError, OSError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
