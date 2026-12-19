"""Regression tests for expanded CLI subcommands (list/inspect/view/export), multi-interval length,
direct multi-path batch, and refactored workspace/viewer HTTP endpoints."""
import json
import math
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
import pytest

from root_measurer import cli, export_delivery, inspect_target, list_workspace, measure
from root_measurer.runtime import activate


def _make_straight_workspace(tmp_path):
    activate()
    from build_native_measurement_acceptance import build

    inputs = tmp_path / "inputs"
    build("straight", inputs)
    ws = tmp_path / "ws"
    measured = measure(inputs / "straight", workspace=ws, scale_mm=100)
    return inputs / "straight", ws, measured


def test_cli_list_inspect_export_and_multi_interval_length(tmp_path, capsys):
    entity_dir, ws, measured = _make_straight_workspace(tmp_path)

    # 1. list (text & json)
    assert cli.main(["list", "--workspace", str(ws)]) == 0
    out_text = capsys.readouterr().out
    assert "run001" in out_text and "单模型结果" in out_text

    assert cli.main(["list", "--workspace", str(ws), "--kind", "deliveries", "--format", "json", "--pretty"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed["deliveries"]) == 1
    assert "batches" not in listed
    assert listed["deliveries"][0]["run_id"] == "run001"
    assert listed["deliveries"][0]["updated_at"]

    # 2. inspect workspace, measurement, prefix, entity, anisotropic voxel, and PLY
    assert cli.main(["inspect", str(ws), "--format", "json"]) == 0
    ws_info = json.loads(capsys.readouterr().out)
    assert ws_info["kind"] == "workspace" and ws_info["delivery_count"] == 1

    assert cli.main(["inspect", str(measured.prefix), "--format", "json"]) == 0
    meas_info = json.loads(capsys.readouterr().out)
    assert meas_info["kind"] == "measurement"
    assert meas_info["run_id"] == "run001"
    assert meas_info["complete_model_length_available"] is True
    assert meas_info["metrics"]["model_length"]["value"] == pytest.approx(120.0, abs=1e-9)

    assert cli.main(["inspect", str(measured.measurement_path.parent)]) == 0
    assert "核心参数" in capsys.readouterr().out

    assert cli.main(["inspect", str(entity_dir), "--format", "json"]) == 0
    ent_info = json.loads(capsys.readouterr().out)
    assert ent_info["kind"] == "native_entity" and ent_info["occupied_cells"] > 0

    aniso_npz = tmp_path / "aniso.npz"
    arr = np.zeros((4, 4, 8), dtype=np.uint8)
    arr[1:3, 1:3, 1:7] = 1
    np.savez(aniso_npz, vol=arr, spacing=np.array([0.05, 0.05, 0.2]), axis_order=np.array("xyz"), unit=np.array("mm"))
    assert cli.main(["inspect", str(aniso_npz), "--format", "json"]) == 0
    vox_info = json.loads(capsys.readouterr().out)
    assert vox_info["kind"] == "voxel_volume"
    assert vox_info["anisotropic_spacing"] is True
    assert vox_info["unique_labels"] == [0, 1]

    ply_path = tmp_path / "sample.ply"
    ply_path.write_text("ply\nformat ascii 1.0\nelement vertex 3\nelement face 1\nend_header\n0 0 0\n1 0 0\n0 1 0\n3 0 1 2\n", encoding="ascii")
    assert cli.main(["inspect", str(ply_path), "--format", "json"]) == 0
    ply_info = json.loads(capsys.readouterr().out)
    assert ply_info["kind"] == "triangle_ply" and ply_info["elements"] == {"vertex": 3, "face": 1}

    # 3. export (CSV/JSON + no overwrite)
    exports_dir = tmp_path / "exports"
    for kind, ext in [
        ("parameters", ".csv"),
        ("parameters_json", ".json"),
        ("paths", ".csv"),
        ("samples", ".csv"),
        ("graph", ".json"),
        ("morphology", ".csv"),
        ("morphology_json", ".json"),
        ("depth_profile", ".csv"),
    ]:
        out_file = exports_dir / f"out_{kind}{ext}"
        assert cli.main(["export", str(measured.prefix), "--kind", kind, "--output", str(out_file)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert Path(payload["output"]).is_file() and payload["bytes"] > 0 and len(payload["sha256"]) == 64

    # Refuses to overwrite existing export file
    assert cli.main(["export", str(measured.prefix), "--kind", "parameters", "--output", str(exports_dir / "out_parameters.csv")]) == 1
    assert "EXPORT_OUTPUT_EXISTS" in capsys.readouterr().err

    # 4. length with repeatable --interval (connected passes, disconnected rejected)
    assert cli.main([
        "length", str(measured.measurement_path),
        "--interval", "path00000:0.1:0.4",
        "--interval", "path00000:0.4:0.7",
    ]) == 0
    len_out = json.loads(capsys.readouterr().out)
    assert math.isclose(len_out["length"], 60.0, rel_tol=1e-9, abs_tol=1e-9)

    assert cli.main([
        "length", str(measured.measurement_path),
        "--interval", "path00000:0.1:0.3",
        "--interval", "path00000:0.4:0.7",
    ]) == 1
    assert "USER_INTERVALS_ARE_DISCONNECTED" in capsys.readouterr().err

    assert cli.main(["length", str(measured.measurement_path)]) == 1
    assert "AT_LEAST_ONE_INTERVAL_REQUIRED" in capsys.readouterr().err
    assert cli.main(["length", str(measured.measurement_path), "--interval", "bad_spec"]) == 1
    assert "INVALID_INTERVAL_SPEC" in capsys.readouterr().err


def test_cli_batch_accepts_direct_multiple_paths(tmp_path, capsys):
    raw = np.zeros((5, 5, 13), np.uint8)
    raw[1:4, 1:4, :] = 1
    p1 = tmp_path / "r1.npy"
    p2 = tmp_path / "r2.npy"
    np.save(p1, raw)
    np.save(p2, raw)
    ws = tmp_path / "batch_ws"

    rc = cli.main([
        "batch", str(p1), str(p2),
        "--workspace", str(ws),
        "--voxel-pitch", "0.1",
        "--voxel-unit", "mm",
        "--format", "text",
    ])
    assert rc == 0
    stdout = capsys.readouterr().out
    assert "类型: batch" in stdout
    listing = list_workspace(ws)
    assert len(listing["batches"]) == 1
    assert listing["batches"][0]["total"] == 2
    assert listing["batches"][0]["failed_count"] == 0
    batch_info = inspect_target(listing["batches"][0]["folder"])
    assert batch_info["kind"] == "batch" and len(batch_info["measurements"]) == 2


def test_refactored_workspace_and_readonly_view_routes(tmp_path, monkeypatch):
    _, ws, measured = _make_straight_workspace(tmp_path)
    import root_model_delivery_service as service
    import serve_model_delivery as viewer_srv

    # --- A. Workspace server ---
    servers = []

    def factory(address, handler):
        srv = ThreadingHTTPServer(address, handler)
        servers.append(srv)
        srv.serve_forever = lambda: None
        return srv

    monkeypatch.setattr(service, "ThreadingHTTPServer", factory)
    service.serve_workspace(ws)
    srv = servers[0]
    th = threading.Thread(target=lambda: ThreadingHTTPServer.serve_forever(srv, poll_interval=0.01), daemon=True)
    th.start()
    base_url = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(path):
        with urlopen(Request(base_url + path), timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()

    try:
        st, ctype, html = get("/")
        assert st == 200 and "text/html" in ctype
        assert b"__LOCAL_TOKEN__" not in html
        assert b"/model_delivery_ui.css" in html
        assert b"/model_delivery_workspace.js" in html

        for asset, expected_mime in [
            ("/model_delivery_ui.css", "text/css"),
            ("/model_delivery_workspace.js", "text/javascript"),
            ("/model_delivery_viewer.js", "text/javascript"),
            ("/model_delivery_interaction.js", "text/javascript"),
            ("/model_delivery_morphology.js", "text/javascript"),
            ("/model_delivery_phenotyping.js", "text/javascript"),
        ]:
            st, ctype, body = get(asset)
            assert st == 200 and expected_mime in ctype and len(body) > 200

        st, _, raw_state = get("/api/state")
        assert st == 200
        state = json.loads(raw_state)
        assert state["workspace"] == str(ws.resolve())
        assert state["version"]
        d = state["deliveries"][0]
        assert d["run_id"] == "run001" and d["updated_at"] and d["measurement_path"]

        st, _, viewer_html = get(f"/result/{d['id']}/")
        assert st == 200 and b"/model_delivery_ui.css" in viewer_html and b"slot_phenotyping" in viewer_html
        st, _, raw_meta = get(f"/result/{d['id']}/meta.json")
        meta = json.loads(raw_meta)
        assert meta["run_id"] == "run001" and meta["measurement_path"] == str(measured.measurement_path)
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=5)

    # --- B. Read-only `view` server ---
    ro_servers = []

    def ro_factory(address, handler):
        srv2 = ThreadingHTTPServer(address, handler)
        ro_servers.append(srv2)
        srv2.serve_forever = lambda: None
        return srv2

    monkeypatch.setattr(viewer_srv, "ThreadingHTTPServer", ro_factory)
    assert cli.main(["view", str(measured.prefix)]) == 0
    srv2 = ro_servers[0]
    th2 = threading.Thread(target=lambda: ThreadingHTTPServer.serve_forever(srv2, poll_interval=0.01), daemon=True)
    th2.start()
    ro_url = f"http://127.0.0.1:{srv2.server_address[1]}"

    try:
        for path in [
            "/",
            "/model_delivery_ui.css",
            "/model_delivery_viewer.js",
            "/model_delivery_interaction.js",
            "/model_delivery_morphology.js",
            "/model_delivery_phenotyping.js",
            "/meta.json",
            "/delivery.json",
            "/measurement.json",
            "/validation.json",
            "/connected_validation.json",
            "/parameters.json",
            "/morphology.json",
            "/phenotyping.json",
        ]:
            with urlopen(Request(ro_url + path), timeout=10) as resp:
                assert resp.status == 200 and len(resp.read()) > 2
        with pytest.raises(HTTPError) as denied:
            urlopen(Request(ro_url + "/interact", data=b"{}", method="POST"), timeout=10)
        assert denied.value.code == 405
    finally:
        srv2.shutdown()
        srv2.server_close()
        th2.join(timeout=5)
