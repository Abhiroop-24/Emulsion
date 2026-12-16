import os
from pathlib import Path
import socket

from retrocam.main import main as cli_main
from retrocam.system import is_nocam_flagged, sd_notify


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_sd_notify_sends_datagram(tmp_path: Path, monkeypatch) -> None:
    sock_path = tmp_path / "notify.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    srv.bind(str(sock_path))
    srv.settimeout(2.0)
    try:
        monkeypatch.setenv("NOTIFY_SOCKET", str(sock_path))
        assert sd_notify("READY=1\nWATCHDOG=1") is True
        data = srv.recv(1024).decode("utf-8")
        assert "READY=1" in data and "WATCHDOG=1" in data
    finally:
        srv.close()


def test_nocam_flag_prevents_startup(tmp_path: Path) -> None:
    flag = tmp_path / "nocam"
    flag.write_text("", encoding="utf-8")
    assert is_nocam_flagged(flag) is True

    # Write temp app.yaml pointing nocam_flag_path to tmp flag and verify CLI exits 0 early
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    for name in ("camera.yaml", "scenes.yaml", "calibration.yaml"):
        (cfg_dir / name).write_text((REPO_ROOT / "config" / name).read_text())
    app_txt = (REPO_ROOT / "config" / "app.yaml").read_text().replace(
        "/boot/firmware/nocam", str(flag)
    )
    (cfg_dir / "app.yaml").write_text(app_txt)
    rc = cli_main(["--config", str(cfg_dir)])
    assert rc == 0


def test_deploy_unit_files_exist_and_reference_nocam() -> None:
    svc = (REPO_ROOT / "deploy" / "retrocam.service").read_text()
    assert "ConditionPathExists=!/boot/firmware/nocam" in svc
    assert "WatchdogSec=" in svc
    assert "Type=notify" in svc
    assert "ExecStopPost=" in svc and "retrocam.flash off" in svc
    ldm = (REPO_ROOT / "deploy" / "lightdm-nocam.conf").read_text()
    assert "ConditionPathExists=/boot/firmware/nocam" in ldm
