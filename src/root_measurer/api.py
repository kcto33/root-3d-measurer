"""Stable API around supervised measurement and explicit user-selected intervals."""
import json
import math
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .runtime import activate, initialize_workspace, script, unused_run


class MeasurementError(RuntimeError):
    """A failed/blocked run retains its prefix and all available evidence."""
    def __init__(self, prefix, exit_code):
        self.prefix = Path(prefix)
        self.exit_code = exit_code
        super().__init__(f"Measurement failed or blocked (exit {exit_code}); inspect {self.prefix}_supervision.json and process log")


@dataclass(frozen=True)
class Measurement:
    prefix: Path

    @property
    def measurement_path(self):
        return self.prefix.with_name(self.prefix.name + "_measurement.json")

    @property
    def parameters(self):
        path = self.prefix.with_name(self.prefix.name + "_parameters.json")
        return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class BatchMeasurement:
    folder: Path

    @property
    def summary_path(self):
        return self.folder / "batch_summary.json"

    @property
    def summary(self):
        return json.loads(self.summary_path.read_text(encoding="utf-8"))


def batch(inputs, *, workspace="runs/default", defaults=None):
    """Measure a mixed input list or a JSON manifest; preserve every failure row."""
    activate()
    from root_measurement_inputs import DEFAULTS
    base = Path.cwd()
    if isinstance(inputs, (str, Path)):
        manifest = Path(inputs).expanduser().resolve()
        value = json.loads(manifest.read_text(encoding="utf-8-sig"))
        base = manifest.parent
    else:
        value = inputs if isinstance(inputs, dict) else dict(inputs=inputs)
    if not isinstance(value, dict) or not isinstance(value.get("inputs"), list) or not 1 <= len(value["inputs"]) <= 1000:
        raise ValueError("BATCH_SIZE_1_TO_1000_REQUIRED")
    options = dict(defaults or {}, **value.get("defaults", {}))
    if set(options) - DEFAULTS.keys():
        raise ValueError("UNKNOWN_BATCH_DEFAULT_OPTION")
    root = initialize_workspace(workspace)
    folder = unused_run(root)
    requests = root / "snapshot/batch_requests"
    requests.mkdir(exist_ok=True)
    request = requests / (folder.name + ".json")
    with request.open("x", encoding="utf-8") as stream:
        json.dump(dict(inputs=value["inputs"], defaults=options), stream, ensure_ascii=False, default=str)
    command = [sys.executable, "-B", str(script("measure_model_batch.py")), "--manifest", str(request),
               "--manifest-base", str(base), "--output-dir", str(folder)]
    completed = subprocess.run(command, env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
    if completed.returncode:
        raise RuntimeError("BATCH_RUN_FAILED_SEE_LOGS: " + str(folder))
    return BatchMeasurement(folder)


def import_volume(source, output_dir, *, pitch=None, axis_order="auto", threshold=0.0, array_key=None, label=None,
                  spacing=None, labels=None, unit=None, metadata=None, resample_pitch=None):
    """Import a 3D binary/numeric voxel volume (.npy/.npz/.tif/.tiff) as a SHA-bound native solid."""
    activate()
    from root_voxel_import import import_voxel_volume
    return import_voxel_volume(
        source,
        output_dir,
        pitch=pitch,
        axis_order=axis_order,
        threshold=threshold,
        array_key=array_key,
        label=label,
        spacing=spacing, labels=labels, unit=unit, metadata=metadata, resample_pitch=resample_pitch,
    )


def measure(model, *, workspace="runs/default", scale_mm=None, max_memory_mb=8192,
            mesh_target_pitch=None, mesh_target_reason="", vertical_axis="z", down_sign=-1,
            no_axis_candidate=False, section_workers=1, voxel_pitch=None, voxel_axis_order="auto",
            voxel_threshold=0.0, voxel_array_key=None, voxel_spacing=None, voxel_labels=None,
            voxel_unit=None, voxel_metadata=None, voxel_resample_pitch=None):
    activate()
    from root_measurement_inputs import DEFAULTS, measurement_command
    options = {k: v for k, v in locals().copy().items() if k in DEFAULTS}
    # Validate before allocating output; acquisition metadata and arrays are read by the worker.
    args, _, _ = measurement_command(model, "__pending__", options)
    root = initialize_workspace(workspace)
    run_dir = unused_run(root)
    prefix = run_dir / "model"
    args[args.index("--output-prefix") + 1] = str(prefix)
    result = subprocess.run(args, env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
    if result.returncode:
        raise MeasurementError(prefix, result.returncode)
    return Measurement(prefix)


def _interaction(measurement):
    activate()
    from root_model_interaction import ModelInteraction
    from root_native_entity_measurement import check_entity_unchanged
    report = json.loads(Path(measurement).read_text(encoding="utf-8"))
    if report.get("entity_binding"):
        check_entity_unchanged(report["entity_binding"])
    return ModelInteraction(report)


def query_length(measurement, intervals):
    """Intervals contain explicit path_id/start/end in model-unit arc distances."""
    result = _interaction(measurement).length(intervals)
    from root_model_delivery_exports import file_reference
    return dict(result, measurement=file_reference(measurement))


def query_radius(measurement, path_id, arc, *, normal=None):
    """Fresh original-solid section; ambiguous/contact sections remain unavailable."""
    request = {"path_id": path_id, "arc": arc}
    if normal is not None:
        request["normal"] = normal
    result = _interaction(measurement).radius(request)
    from root_model_delivery_exports import file_reference
    return dict(result, measurement=file_reference(measurement))


def morphology(measurement, *, vertical_axis="z", down_sign=-1):
    """Additive analysis: verify bound original input; never rewrite measurements."""
    activate()
    from root_model_morphology import build_morphology, settings
    from root_model_delivery_exports import file_reference
    from root_native_entity_measurement import load_entity, check_entity_unchanged
    options = dict(vertical_axis=vertical_axis, down_sign=down_sign)
    settings(options)
    measured = Path(measurement).resolve()
    before = file_reference(measured)
    report = json.loads(measured.read_text(encoding="utf-8"))
    solid = mesh = None
    geometry = {}
    if report.get("entity_binding"):
        binding = report["entity_binding"]
        check_entity_unchanged(binding)
        solid, actual, _ = load_entity(binding["metadata"]["path"], stage=binding["stage"])
        if actual["cells_sha256"] != binding["cells_sha256"]:
            raise ValueError("ORIGINAL_ENTITY_CHANGED")
        from root_reconstruction_measurement import boundary_faces
        geometry["surface_area"] = len(boundary_faces(solid)[0])*solid.pitch**2
    elif report.get("input_file_binding"):
        from root_triangle_measurement_input import read_triangle_ply_bytes
        binding = report["input_file_binding"]
        source = Path(binding["path"])
        actual = file_reference(source)
        if any(actual[k] != binding[k] for k in ("sha256", "bytes")):
            raise ValueError("ORIGINAL_MESH_CHANGED")
        mesh = read_triangle_ply_bytes(source.read_bytes())
    value = build_morphology(report, solid=solid, mesh=mesh, options=options, geometry=geometry)
    if report.get("entity_binding"):
        check_entity_unchanged(report["entity_binding"])
    elif mesh is not None and file_reference(source) != actual:
        raise ValueError("ORIGINAL_MESH_CHANGED")
    if file_reference(measured) != before:
        raise ValueError("MEASUREMENT_CHANGED")
    return dict(value, measurement=before, source_binding=report.get("entity_binding") or report.get("input_file_binding"))


def phenotype(measurement, *, options=None, annotation_profile=None):
    """Analyze distributions/annotated root axes without changing source geometry.

    Linear settings use mm when the measurement is calibrated, otherwise model
    units. Imported annotation profiles must match the measurement SHA256.
    """
    activate()
    from root_model_phenotyping import analyze_measurement
    return analyze_measurement(measurement, options=options, annotation_profile=annotation_profile)


def resolve_delivery_prefix(target):
    """Resolve a measurement prefix from a delivery JSON, measurement JSON, prefix or run folder."""
    path = Path(target).expanduser().resolve()
    if path.is_dir():
        deliveries = sorted(path.glob("*_delivery.json"))
        if len(deliveries) == 1:
            return deliveries[0].with_name(deliveries[0].name[:-len("_delivery.json")])
        if len(deliveries) > 1:
            raise ValueError("MULTIPLE_DELIVERIES_IN_DIRECTORY: specify a *_delivery.json or *_measurement.json file")
        measurements = sorted(path.glob("*_measurement.json"))
        if len(measurements) == 1:
            return measurements[0].with_name(measurements[0].name[:-len("_measurement.json")])
        if len(measurements) > 1:
            raise ValueError("MULTIPLE_MEASUREMENTS_IN_DIRECTORY: specify a *_measurement.json file")
        raise FileNotFoundError(f"No delivery or measurement JSON found in {path}")
    for suffix in ("_delivery.json", "_measurement.json", "_parameters.json", "_viewer.html", "_graph.json"):
        if path.name.endswith(suffix):
            return path.with_name(path.name[:-len(suffix)])
    for suffix in ("_delivery.json", "_measurement.json"):
        if path.with_name(path.name + suffix).is_file():
            return path
    raise FileNotFoundError(f"Target is not a valid delivery or measurement prefix: {path}")


def _iso_mtime(path):
    from datetime import datetime
    return datetime.fromtimestamp(Path(path).stat().st_mtime).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def list_workspace(workspace="runs/default"):
    """List immutable single-model deliveries and batch runs recorded in a workspace."""
    activate()
    import hashlib
    from root_model_delivery_validation import validation_for
    from root_model_delivery_downloads import connected_validation_for

    root = Path(workspace).expanduser().resolve()
    marker = root / "ROOT_MEASURER_WORKSPACE.json"
    if not marker.is_file():
        raise ValueError(f"ROOT_MEASURER_WORKSPACE_REQUIRED: {root}")
    base = root / "results/model_delivery_local"
    deliveries = []
    if base.is_dir():
        for path in sorted(base.glob("run*/*_delivery.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("schema_version") != "root-native-delivery-v001":
                    continue
                prefix = path.with_name(path.name[:-len("_delivery.json")])
                rel = path.relative_to(root).as_posix()
                run_id = path.parent.name
                entry = {
                    "id": hashlib.sha256(rel.encode()).hexdigest()[:16],
                    "run_id": run_id,
                    "label": data["case_label"],
                    "provenance": data["provenance"]["mode"],
                    "updated_at": _iso_mtime(path),
                    "delivery_path": str(path),
                    "measurement_path": str((path.parent / data["measurement"]["path"]).resolve()),
                    "prefix": str(prefix),
                    "relative_path": rel,
                    "paths": data.get("summary", {}).get("paths"),
                    "automatic_nodes": data.get("summary", {}).get("automatic_nodes"),
                    "V_radius_out": data.get("summary", {}).get("coverage", {}).get("V_radius_out"),
                    "complete_length_status": None,
                    "precision_status": "NOT_SCORED",
                    "runtime_status": None,
                    "connected_precision_pass": None,
                }
                try:
                    val = validation_for(prefix)
                    entry["complete_length_status"] = val.get("complete_length_status")
                    entry["precision_status"] = val.get("precision_status", "NOT_SCORED")
                    entry["runtime_status"] = val.get("runtime_status")
                    entry["geometric_endpoints"] = {
                        "estimated": val.get("estimated_geometric_endpoint_count"),
                        "total": val.get("geometric_endpoint_count"),
                    }
                except (ValueError, OSError, KeyError):
                    pass
                try:
                    connected = connected_validation_for(prefix)
                    if connected.get("available"):
                        entry["connected_precision_pass"] = connected.get("precision_pass")
                        entry["precision_status"] = (
                            "PASSED_FIXED_GEOMETRY_GATES" if connected.get("precision_pass") else "FAILED_FIXED_GATES"
                        )
                except (ValueError, OSError, KeyError):
                    pass
                deliveries.append(entry)
            except (ValueError, OSError, KeyError):
                continue

    batches = []
    if base.is_dir():
        for folder in sorted(base.glob("run*"), key=lambda p: p.stat().st_mtime, reverse=True):
            req_path = folder / "batch_request.json"
            sum_path = folder / "batch_summary.json"
            if not req_path.is_file() and not sum_path.is_file():
                continue
            try:
                req = json.loads(req_path.read_text(encoding="utf-8")) if req_path.is_file() else {}
                summary = json.loads(sum_path.read_text(encoding="utf-8")) if sum_path.is_file() else None
                rel = folder.relative_to(root).as_posix()
                batches.append({
                    "id": hashlib.sha256(rel.encode()).hexdigest()[:16],
                    "run_id": folder.name,
                    "folder": str(folder),
                    "updated_at": _iso_mtime(sum_path if sum_path.is_file() else req_path),
                    "total": (summary or req).get("total"),
                    "status": summary.get("status", "COMPLETE") if summary else "NO_FINAL_SUMMARY",
                    "complete_lengths": sum(1 for r in summary.get("measurements", []) if r.get("complete_length")) if summary else None,
                    "failed_count": summary.get("failed_count", 0) if summary else None,
                    "cancelled_count": summary.get("cancelled_count", 0) if summary else None,
                    "partial_count": summary.get("partial_count", 0) if summary else None,
                    "elapsed_seconds": summary.get("elapsed_seconds") if summary else None,
                    "has_summary": summary is not None,
                    "has_parameters_csv": (folder / "batch_parameters.csv").is_file(),
                })
            except (ValueError, OSError, KeyError):
                continue

    return {
        "workspace": str(root),
        "deliveries": deliveries,
        "batches": batches,
    }


def inspect_target(target, *, array_key=None, metadata=None):
    """Read-only inspection of a workspace, batch, delivery/measurement, native entity, voxel volume or PLY mesh."""
    activate()
    from root_voxel_import import is_voxel_volume_path, load_3d_voxel_array, volume_metadata
    from root_model_delivery_validation import validation_for
    from root_model_delivery_downloads import connected_validation_for

    path = Path(target).expanduser().resolve()
    if not path.exists():
        for suffix in ("_delivery.json", "_measurement.json"):
            candidate = path.with_name(path.name + suffix)
            if candidate.is_file():
                path = candidate
                break
    if not path.exists():
        raise FileNotFoundError(path)

    # 1. Workspace directory
    if path.is_dir() and (path / "ROOT_MEASURER_WORKSPACE.json").is_file():
        listing = list_workspace(path)
        return {
            "kind": "workspace",
            "path": str(path),
            "delivery_count": len(listing["deliveries"]),
            "batch_count": len(listing["batches"]),
            "latest_deliveries": listing["deliveries"][:10],
            "latest_batches": listing["batches"][:10],
        }

    # 2. Batch folder or batch_summary.json / batch_request.json
    if path.is_dir() and ((path / "batch_summary.json").is_file() or (path / "batch_request.json").is_file()):
        sum_path = path / "batch_summary.json"
        req_path = path / "batch_request.json"
        summary = json.loads(sum_path.read_text(encoding="utf-8")) if sum_path.is_file() else None
        req = json.loads(req_path.read_text(encoding="utf-8")) if req_path.is_file() else {}
        return {
            "kind": "batch",
            "path": str(path),
            "run_id": path.name,
            "total": (summary or req).get("total"),
            "status": summary.get("status", "COMPLETE") if summary else "NO_FINAL_SUMMARY",
            "failed_count": summary.get("failed_count") if summary else None,
            "cancelled_count": summary.get("cancelled_count") if summary else None,
            "partial_count": summary.get("partial_count") if summary else None,
            "elapsed_seconds": summary.get("elapsed_seconds") if summary else None,
            "files": {
                "summary_json": str(sum_path) if sum_path.is_file() else None,
                "summary_csv": str(path / "batch_summary.csv") if (path / "batch_summary.csv").is_file() else None,
                "parameters_csv": str(path / "batch_parameters.csv") if (path / "batch_parameters.csv").is_file() else None,
                "progress_jsonl": str(path / "batch_progress.jsonl") if (path / "batch_progress.jsonl").is_file() else None,
            },
            "measurements": [
                {
                    "sample_id": row.get("sample_id"),
                    "run_status": row.get("run_status"),
                    "status": row.get("status"),
                    "unit": row.get("unit"),
                    "complete_length": row.get("complete_length"),
                    "model_length": row.get("model_length"),
                    "extracted_axis_length": row.get("extracted_axis_length"),
                    "volume": row.get("volume"),
                    "radius_valid_arc_fraction": row.get("radius_valid_arc_fraction"),
                    "error": row.get("error"),
                }
                for row in (summary.get("measurements", []) if summary else [])
            ],
        }
    if path.is_file() and path.name in ("batch_summary.json", "batch_request.json"):
        return inspect_target(path.parent)

    # 3. Native entity folder or entity_prediction.json
    entity_json = path / "entity_prediction.json" if path.is_dir() else path
    if entity_json.is_file() and entity_json.suffix.lower() == ".json":
        try:
            peek = json.loads(entity_json.read_text(encoding="utf-8-sig"))
        except ValueError:
            peek = None
        if isinstance(peek, dict) and peek.get("fields") and "all_source_negative_cells_accounted" in peek:
            return {
                "kind": "native_entity",
                "path": str(entity_json),
                "root": peek.get("root", entity_json.parent.name),
                "occupied_cells": peek.get("all_source_negative_cells_accounted"),
                "duplicate_occupied_cells": peek.get("duplicate_occupied_cells"),
                "pitch": peek.get("storage", {}).get("pitch"),
                "field_count": len(peek.get("fields", [])),
                "calibration": peek.get("calibration"),
                "volume_import": peek.get("volume_import"),
            }

    # 4. Delivery / measurement JSON or run directory
    if (
        (path.is_dir() and (any(path.glob("*_delivery.json")) or any(path.glob("*_measurement.json"))))
        or (path.is_file() and any(path.name.endswith(s) for s in ("_delivery.json", "_measurement.json", "_parameters.json")))
    ):
        prefix = resolve_delivery_prefix(path)
        meas_path = prefix.with_name(prefix.name + "_measurement.json")
        deliv_path = prefix.with_name(prefix.name + "_delivery.json")
        param_path = prefix.with_name(prefix.name + "_parameters.json")
        report = json.loads(meas_path.read_text(encoding="utf-8")) if meas_path.is_file() else {}
        delivery = json.loads(deliv_path.read_text(encoding="utf-8")) if deliv_path.is_file() else {}
        params = json.loads(param_path.read_text(encoding="utf-8")) if param_path.is_file() else None
        val = None
        connected = None
        if meas_path.is_file():
            try:
                val = validation_for(prefix)
            except (ValueError, OSError, KeyError) as exc:
                val = {"error": str(exc)}
        if deliv_path.is_file():
            try:
                connected = connected_validation_for(prefix)
            except (ValueError, OSError, KeyError) as exc:
                connected = {"available": False, "error": str(exc)}
        metrics = {}
        if params and isinstance(params.get("metrics"), list):
            for m in params["metrics"]:
                metrics[m["parameter"]] = {
                    "label": m.get("label"),
                    "value": m.get("value"),
                    "unit": m.get("unit"),
                    "status": m.get("status"),
                    "covered_arc_fraction": m.get("covered_arc_fraction"),
                }
        failures = report.get("failures") or []
        failure_codes = {}
        for f in failures:
            code = f.get("code", "UNKNOWN")
            failure_codes[code] = failure_codes.get(code, 0) + 1
        return {
            "kind": "measurement",
            "path": str(meas_path if meas_path.is_file() else deliv_path),
            "prefix": str(prefix),
            "run_id": prefix.parent.name,
            "case_label": delivery.get("case_label") or report.get("case_label"),
            "status": report.get("status"),
            "provenance": (report.get("provenance") or delivery.get("provenance") or {}).get("mode"),
            "scale_mm_per_model_unit": report.get("scale_mm_per_model_unit"),
            "coordinate_units": report.get("coordinate_units"),
            "unit": params.get("unit") if params else ("mm" if report.get("scale_mm_per_model_unit") else report.get("coordinate_units")),
            "summary": delivery.get("summary"),
            "complete_model_length_available": params.get("complete_model_length_available") if params else None,
            "metrics": metrics,
            "validation": val,
            "connected_section_validation": connected,
            "failure_count": len(failures),
            "failure_codes": failure_codes,
            "files": {
                "measurement": str(meas_path) if meas_path.is_file() else None,
                "delivery": str(deliv_path) if deliv_path.is_file() else None,
                "parameters_json": str(param_path) if param_path.is_file() else None,
                "parameters_csv": str(prefix.with_name(prefix.name + "_parameters.csv")) if prefix.with_name(prefix.name + "_parameters.csv").is_file() else None,
                "paths_csv": str(prefix.with_name(prefix.name + "_paths.csv")) if prefix.with_name(prefix.name + "_paths.csv").is_file() else None,
                "samples_csv": str(prefix.with_name(prefix.name + "_samples.csv")) if prefix.with_name(prefix.name + "_samples.csv").is_file() else None,
                "graph_json": str(prefix.with_name(prefix.name + "_graph.json")) if prefix.with_name(prefix.name + "_graph.json").is_file() else None,
            },
        }

    # 5. 3D Voxel volume (.npy / .npz / .tif / .tiff)
    if path.is_file() and is_voxel_volume_path(path):
        import numpy as np
        meta = volume_metadata(path, metadata)
        npz_keys = None
        if path.suffix.lower() == ".npz":
            with np.load(path, allow_pickle=False) as archive:
                npz_keys = [
                    {"key": k, "shape": list(archive[k].shape), "dtype": str(archive[k].dtype)}
                    for k in archive.files
                ]
        arr_info = {}
        try:
            arr, used_key = load_3d_voxel_array(path, array_key=array_key)
            arr_info = {
                "array_key": used_key,
                "shape": list(arr.shape),
                "dtype": str(arr.dtype),
                "elements": int(arr.size),
            }
            if arr.size <= 20_000_000:
                arr_info["nonzero_count"] = int(np.count_nonzero(arr))
                if np.issubdtype(arr.dtype, np.integer) or arr.dtype == np.bool_:
                    uniq = np.unique(arr)
                    arr_info["unique_labels"] = [int(v) for v in uniq[:32]]
                    arr_info["unique_label_count"] = int(len(uniq))
                else:
                    arr_info["min"] = float(np.nanmin(arr)) if arr.size else None
                    arr_info["max"] = float(np.nanmax(arr)) if arr.size else None
        except ValueError as exc:
            arr_info["array_error"] = str(exc)
        spacing = meta.get("spacing")
        anisotropic = None
        if isinstance(spacing, (list, tuple)) and len(spacing) == 3:
            anisotropic = not bool(np.allclose(spacing, spacing[0], rtol=1e-12, atol=0))
        return {
            "kind": "voxel_volume",
            "path": str(path),
            "bytes": path.stat().st_size,
            "metadata": meta,
            "anisotropic_spacing": anisotropic,
            "npz_keys": npz_keys,
            **arr_info,
        }

    # 6. Triangle mesh (.ply)
    if path.is_file() and path.suffix.lower() == ".ply":
        fmt = None
        elements = {}
        with path.open("rb") as stream:
            first = stream.readline().strip()
            if first != b"ply":
                raise ValueError("PLY_REQUIRED")
            for _ in range(256):
                line = stream.readline()
                if not line:
                    break
                text = line.decode("ascii", errors="replace").strip()
                if text.startswith("format "):
                    fmt = text.split(None, 1)[1]
                elif text.startswith("element "):
                    parts = text.split()
                    if len(parts) >= 3 and parts[2].isdigit():
                        elements[parts[1]] = int(parts[2])
                elif text == "end_header":
                    break
        return {
            "kind": "triangle_ply",
            "path": str(path),
            "bytes": path.stat().st_size,
            "format": fmt,
            "elements": elements,
        }

    raise ValueError(f"UNRECOGNIZED_INSPECT_TARGET: {path}")


def export_delivery(target, kind, output, *, vertical_axis="z", down_sign=-1):
    """Export a SHA-verified CSV or JSON view of a measurement without overwriting existing files."""
    activate()
    from root_model_delivery_downloads import export_download, parameter_download
    from root_model_delivery_exports import file_reference
    from root_model_morphology import morphology_csv

    allowed = (
        "paths", "samples", "graph", "parameters", "parameters_json",
        "morphology", "morphology_json", "depth_profile",
    )
    if kind not in allowed:
        raise ValueError("UNKNOWN_EXPORT_KIND: choose from " + ", ".join(allowed))
    prefix = resolve_delivery_prefix(target)
    out_path = Path(output).expanduser().resolve()
    if out_path.exists():
        raise ValueError(f"EXPORT_OUTPUT_EXISTS: {out_path}")

    if kind in ("paths", "samples", "graph"):
        raw, mime, _ = export_download(prefix, kind)
    elif kind in ("parameters", "parameters_json"):
        raw, mime, _ = parameter_download(prefix, "csv" if kind == "parameters" else "json")
    else:
        measured = prefix.with_name(prefix.name + "_measurement.json")
        value = morphology(measured, vertical_axis=vertical_axis, down_sign=down_sign)
        if kind == "morphology_json":
            raw = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
            mime = "application/json"
        else:
            raw = morphology_csv(value, profile=(kind == "depth_profile"))
            mime = "text/csv; charset=utf-8"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("xb") as stream:
        stream.write(raw)
    ref = file_reference(out_path)
    return {
        "kind": kind,
        "output": str(out_path),
        "bytes": ref["bytes"],
        "sha256": ref["sha256"],
        "mime": mime,
        "source_prefix": str(prefix),
    }
