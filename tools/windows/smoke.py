"""展開した配布版で実行する自己検査。録音と再生は一切行わない。"""

import json
import sys
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import numpy as np
from PySide6.QtCore import QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from pyrir.audio_devices import AudioInventory
from pyrir.config import MeasurementConfig
from pyrir.excitation import generate_excitation
from pyrir.gui.common import install_theme
from pyrir.gui.guide import LOOPBACK_DIAGRAM, open_guide
from pyrir.gui.runner import JobRunner
from pyrir.gui.window import MainWindow
from pyrir.inverse import ImpulseResponse, design_inverse, estimate_impulse_response
from pyrir.storage import load_bundle, save_bundle


def _wait_while(busy: Callable[[], bool]) -> None:
    deadline = monotonic() + 60
    while busy():
        if monotonic() > deadline:
            raise TimeoutError("自己検査が時間内に終わりませんでした。")
        QApplication.processEvents()
        sleep(0.01)


def _inventory(asio: bool) -> dict:
    # GUIと同じ子プロセスと標準入出力で検査。CIでは機器やASIOドライバが0件でもよい。
    runner = JobRunner()
    result = {}
    errors = []
    runner.succeeded.connect(lambda kind, data: result.update(data))
    runner.failed.connect(lambda kind, message: errors.append(message))
    runner.start("inventory", {"enable_asio": asio})
    _wait_while(lambda: runner.is_busy)
    if errors:
        raise RuntimeError(errors[0])
    inventory = AudioInventory.from_dict(result)
    if inventory.pyrir_version != version("pyrir"):
        raise RuntimeError("画面と音声処理のPyRIRのバージョンが一致しません。")
    if sys.platform == "win32" and inventory.asio_requested_at_load is not asio:
        raise RuntimeError("PortAudioの読み込み時にASIOの指定が反映されません。")
    return {
        "portaudio_version": inventory.portaudio_version_text,
        "sounddevice_version": inventory.sounddevice_version,
        "device_count": len(inventory.devices),
    }


def _round_trip() -> tuple[ImpulseResponse, dict]:
    # 7標本遅らせた合成録音で、逆フィルタ、畳み込み、WAV出力と正本の再読込を通す。
    config = MeasurementConfig(
        sample_rate_hz=1024,
        start_frequency_hz=32,
        passband_start_hz=64,
        passband_stop_hz=400,
        stop_frequency_hz=450,
        sweep_duration_s=0.25,
        pre_silence_s=0,
        post_silence_s=0,
        fade_in_s=2 / 1024,
        fade_out_s=2 / 1024,
    )
    sweep = generate_excitation(config)
    recording = np.pad(sweep, (7, 0))
    design = design_inverse(sweep, config, recording_samples=recording.size)
    ir = estimate_impulse_response(recording, design)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "模擬 測定"
        saved = save_bundle(path, [ir], wav=True)
        loaded = load_bundle(path)
        if saved.warnings or loaded.warnings:
            raise RuntimeError(f"保存・読込の警告 {saved.warnings} {loaded.warnings}")
        (restored,) = loaded.roots
        if not np.array_equal(restored.samples, ir.samples):
            raise RuntimeError("保存後のインパルス応答が一致しません。")
        producer = loaded.manifest["producer"]
        if producer["pyrir"] != version("pyrir"):
            raise RuntimeError("保存したPyRIRのバージョンが一致しません。")
        return restored, {name: producer[name] for name in ("pyrir", "python", "numpy", "scipy")}


def run(report_path: Path) -> None:
    app = QApplication(["PyRIR"])
    app.setApplicationName("PyRIR")
    if sys.platform == "win32" and app.platformName() != "windows":
        raise RuntimeError("Windows用のQt描画を確認できません。")
    install_theme(app)
    window = MainWindow()
    report = {"qt_platform": app.platformName()}
    try:
        window.show()
        app.processEvents()
        guide = open_guide(window, "color-auto")
        if not window.isVisible() or "色の範囲を自動調整" not in guide.body.toPlainText():
            raise RuntimeError("画面または設定ヘルプを表示できません。")
        if QPixmap(str(LOOPBACK_DIAGRAM)).isNull():
            raise RuntimeError("接続図を読み込めません。")
        report["help_topics"] = len(guide.topics)
        guide.reject()

        ir, report["versions"] = _round_trip()
        lag = int(np.argmax(np.abs(ir.samples))) - ir.offset_samples
        if lag != 7:
            raise RuntimeError("合成録音のピーク位置が一致しません。")
        report["ir_lag_samples"] = lag
        view = window.results.spectrogram
        source = {
            "document": {"settings": {"measurement": {"sample_rate_hz": ir.sample_rate_hz}}},
            "_zoom": {"ir": ir.samples},
            "offset_samples": ir.offset_samples,
        }
        view.select(source, "ir", True)
        _wait_while(lambda: view.pending)
        view.canvas.draw()
        if not view.figure.axes or not view.figure.axes[0].collections:
            raise RuntimeError(f"スペクトログラムを描画できません。{view.note.text()}")
        audio = {"standard": _inventory(False)}
        if sys.platform == "win32":
            audio["asio"] = _inventory(True)
        report["audio"] = audio
    finally:
        window.close()
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    report_path.write_text(json.dumps({"ok": True, **report}, indent=2), encoding="utf-8")
