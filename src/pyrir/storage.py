"""JSON＋NPY正本の保存・復元と、選んだ1種類のIR WAV（P3.2）。

save_bundleは存在しない保存先へだけ公開する。返却された正本は完成済みだが、
WAVの失敗・表現限界はwarnings/artifactsで別に知らせる。load_bundleは型と
参照・値の整合を検査し、逆設計・FFT・主ピーク推定を再実行しない。
"""

import os
import platform
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import scipy

from pyrir import _storage_io as _io
from pyrir._storage_codec import decode_graph, encode_graph, validate_graph_structure
from pyrir._storage_models import (
    LoadedBundle,
    OperationFailure,
    Recording,
    RecordMetadata,
    SaveResult,
    StorageError,
    StorageResourceError,
    StorageSizeEstimate,
    StorageWarning,
    StorageWriteError,
    StoredExcitation,
    WavFormatChoice,
)
from pyrir._storage_validation import validate_objects
from pyrir._storage_wav import build_wav_requests, export_wavs, validate_artifacts
from pyrir.calibration import LoopbackCalibration
from pyrir.inverse import ImpulseResponse

__all__ = [
    "LoadedBundle",
    "OperationFailure",
    "RecordMetadata",
    "Recording",
    "SaveResult",
    "StorageError",
    "StorageResourceError",
    "StorageSizeEstimate",
    "StorageWarning",
    "StorageWriteError",
    "StoredExcitation",
    "WavFormatChoice",
    "ir_wav_formats",
    "load_bundle",
    "save_bundle",
]

_SCHEMA = "1.0.0"
_FORMAT = "pyrir-bundle"
_PENDING_PREFIX = ".pyrir-pending-"
_MANIFEST_KEYS = {
    "format",
    "schema_version",
    "bundle_id",
    "created_at",
    "producer",
    "records",
    "arrays",
    "roots",
    "artifacts",
    "notes",
    "extensions",
}
_PRODUCER_KEYS = {
    "pyrir",
    "python",
    "numpy",
    "scipy",
    "platform",
    "implementation_revision",
    "dependency_lock_sha256",
}
_PROVENANCE_KEYS = {
    "origin",
    "processed_at",
    "software",
    "source_bundle_id",
    "source_record_id",
}
_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_TIMESTAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z\Z")
_HELP_FULL = (
    "全長のインパルス応答をwavファイルに保存します。"
    "計算上の遅延と入出力システムのループバック遅延を保持します。"
)
_HELP_LAG_ZERO = (
    "インパルス応答の計算で発生する遅延を除去してwavファイルを保存します。"
    "このオプションを選択しても、入出力システムのループバック遅延は残ります。"
)
_HELP_LOOPBACK = (
    "インパルス応答の計算で発生する遅延と事前計測した入出力システムの"
    "ループバック遅延の両方を除去してwavファイルを保存します。"
    "このオプションの選択にはループバック遅延の事前計測が必要です。"
)


def ir_wav_formats(calibration: LoopbackCalibration | None = None) -> tuple[WavFormatChoice, ...]:
    """保存形式・指定ヘルプ・選択できない理由をGUI/CLI共通で返す。

    P3.2では②の波形変換は未実装。校正が存在しても利用可能とは返さない。
    実際の校正適合性は取得層と補正APIで照合し、ここで実機の同期を認定しない。
    """
    if calibration is not None and not isinstance(calibration, LoopbackCalibration):
        raise TypeError("calibration must be a LoopbackCalibration or None")
    if calibration is None:
        reason = "このオプション選択はI/O遅延の事前測定が必要です"
    elif not calibration.can_reference:
        reason = "選択したループバック校正は適用できません。校正結果を確認してください。"
    else:
        reason = "ループバック遅延を波形から除去する保存形式は未実装です。"
    return (
        WavFormatChoice("full", "全長（既定）", True, _HELP_FULL),
        WavFormatChoice("lag_zero", "① 計算遅延の除去", True, _HELP_LAG_ZERO),
        WavFormatChoice(
            "loopback_corrected",
            "② 計算遅延と事前ループバック遅延の除去",
            False,
            _HELP_LOOPBACK,
            reason,
        ),
    )


def _keys(value: object, expected: set[str], name: str) -> dict:
    if not isinstance(value, dict) or set(value) != expected:
        raise StorageError(f"{name} must have exactly these keys: {sorted(expected)}")
    return value


def _uuid(value: object, name: str) -> None:
    if not isinstance(value, str):
        raise StorageError(f"{name} must be a UUID string")
    try:
        valid = str(UUID(value)) == value
    except ValueError:
        valid = False
    if not valid:
        raise StorageError(f"{name} must be a canonical UUID string")


def _timestamp(value: object, name: str) -> None:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise StorageError(f"{name} must be a UTC RFC3339 timestamp ending in Z")
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise StorageError(f"{name} is not a valid date/time") from exc


def _producer(value: object) -> None:
    data = _keys(value, _PRODUCER_KEYS, "producer/software")
    for key in _PRODUCER_KEYS:
        item = data[key]
        if item is None and key in ("implementation_revision", "dependency_lock_sha256"):
            continue
        if not isinstance(item, str) or not item:
            raise StorageError(f"producer/software.{key} must be a nonempty string")
    lock_hash = data["dependency_lock_sha256"]
    if lock_hash is not None and re.fullmatch(r"[0-9a-f]{64}", lock_hash) is None:
        raise StorageError("dependency_lock_sha256 must be a lowercase SHA-256 or null")


def _provenance(value: object) -> None:
    data = _keys(value, _PROVENANCE_KEYS, "provenance")
    if data["origin"] not in ("computed", "synthetic", "imported", "unknown"):
        raise StorageError("unknown provenance.origin")
    if data["processed_at"] is not None:
        _timestamp(data["processed_at"], "provenance.processed_at")
    if data["software"] is not None:
        _producer(data["software"])
    bundle, record = data["source_bundle_id"], data["source_record_id"]
    if (bundle is None) != (record is None):
        raise StorageError("source bundle and source record must both be present or both null")
    if bundle is not None:
        _uuid(bundle, "provenance.source_bundle_id")
        if not isinstance(record, str) or not _ID.fullmatch(record):
            raise StorageError("invalid provenance.source_record_id")


def _manifest_structure(manifest: dict) -> dict[str, str]:
    """配列確保前に形式・版・参照閉包を検査し、必要な配列roleを返す。"""
    _keys(manifest, _MANIFEST_KEYS, "manifest")
    if manifest["format"] != _FORMAT or manifest["schema_version"] != _SCHEMA:
        raise StorageError(
            f"unsupported format/schema: {manifest['format']!r}/{manifest['schema_version']!r}; "
            f"supported {_FORMAT}/{_SCHEMA}"
        )
    _uuid(manifest["bundle_id"], "bundle_id")
    _timestamp(manifest["created_at"], "created_at")
    _producer(manifest["producer"])
    if not isinstance(manifest["notes"], str) or not isinstance(manifest["extensions"], dict):
        raise StorageError("notes must be a string and extensions must be an object")
    for key in ("records", "arrays", "roots", "artifacts"):
        if not isinstance(manifest[key], list):
            raise StorageError(f"{key} must be a list")
    if sum(len(manifest[key]) for key in ("records", "arrays", "artifacts")) > 100_000:
        raise StorageResourceError("record/array/artifact count exceeds 100000")
    for record in manifest["records"]:
        if not isinstance(record, dict) or "provenance" not in record:
            raise StorageError("record must contain provenance")
        _provenance(record["provenance"])
    roles = validate_graph_structure(manifest["records"], manifest["roots"])
    actual_roles: dict[str, str] = {}
    for array in manifest["arrays"]:
        if not isinstance(array, dict):
            raise StorageError("array descriptor must be an object")
        array_id = array.get("id")
        if not isinstance(array_id, str) or array_id in actual_roles:
            raise StorageError("array descriptor IDs must be unique strings")
        actual_roles[array_id] = array.get("role")
    if roles != actual_roles:
        raise StorageError("array descriptors do not match referenced array IDs/roles")
    validate_artifacts(manifest["records"], manifest["arrays"], manifest["artifacts"])
    return roles


def _warnings(artifacts: Sequence[dict]) -> list[StorageWarning]:
    warnings = []
    for artifact in artifacts:
        identifier = artifact["id"]
        if artifact["status"] != "written":
            diagnostic = artifact["diagnostic"]
            warnings.append(StorageWarning(identifier, diagnostic["code"], diagnostic["message"]))
        for key in ("underflow_to_zero_count", "subnormal_count"):
            count = artifact["parameters"].get(key)
            if count:
                warnings.append(StorageWarning(identifier, key, f"{key}={count}"))
    return warnings


def _current_producer() -> dict[str, Any]:
    # 保存時の環境だけを記録する。処理時・取得時の環境を推測しない。
    return {
        "pyrir": version("pyrir"),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "platform": platform.platform(),
        "implementation_revision": None,
        "dependency_lock_sha256": None,
    }


def _metadata(
    records: list[dict], objects: Mapping[str, object], metadata: Sequence[RecordMetadata]
):
    by_identity = {id(value): key for key, value in objects.items()}
    by_id = {record["id"]: record for record in records}
    seen = set()
    for item in metadata:
        if not isinstance(item, RecordMetadata):
            raise TypeError("metadata must contain RecordMetadata values")
        identifier = by_identity.get(id(item.result))
        if identifier is None or identifier in seen:
            raise StorageError("metadata result must occur once in the saved reference graph")
        seen.add(identifier)
        _provenance(item.provenance)
        by_id[identifier]["provenance"] = deepcopy(item.provenance)


def save_bundle(
    destination: str | os.PathLike,
    roots: Sequence[object] | LoadedBundle,
    *,
    wav: bool = True,
    ir_wav_format: str = "full",
    notes: str | None = None,
    extensions: dict | None = None,
    metadata: Sequence[RecordMetadata] = (),
    recording_sources: Sequence[tuple[ImpulseResponse, Recording]] = (),
) -> SaveResult:
    """親を含む正本を新しいフォルダーへ保存する。既存宛先は上書きしない。

    rootsは数値結果・StoredExcitation・Recording・OperationFailureの列。
    LoadedBundleを渡すと元の取得情報・全recordを保持し、新しいbundleとして
    元bundle/recordの出自を記録する。notes/extensionを省略すれば元の値を保つ。
    recording_sourcesは(IR, Recording)の明示対応。取得時の型・取得状態を
    保持する際に渡し、同じ値というだけで別の取得を自動統合しない。

    wav=Trueが既定。IRはfullまたはlag_zeroの1種類で、全長NPYは不変。
    loopback_correctedは未実装のため当該IR WAVを失敗診断にし、無断で
    fullへ切り替えない。正本が完成できればSaveResultと警告を返す（D029）。
    正本のI/O失敗ではStorageWriteError.staging_pathに一時保存先を残す。
    """
    if type(wav) is not bool:
        raise TypeError("wav must be bool")
    if ir_wav_format not in ("full", "lag_zero", "loopback_corrected"):
        raise ValueError("unknown ir_wav_format")
    path = Path(os.path.abspath(os.fspath(destination)))
    if path.name.casefold().startswith(_PENDING_PREFIX):
        raise ValueError("destination uses the reserved staging prefix")
    if os.path.lexists(path):
        raise FileExistsError(f"destination already exists: {path}")
    bindings = {}
    for pair in recording_sources:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            raise TypeError("recording_sources must contain (ImpulseResponse, Recording) pairs")
        impulse_response, recording = pair
        if not isinstance(impulse_response, ImpulseResponse) or not isinstance(
            recording, Recording
        ):
            raise TypeError("recording_sources must contain (ImpulseResponse, Recording) pairs")
        if id(impulse_response) in bindings:
            raise ValueError("each ImpulseResponse may have only one explicit recording source")
        bindings[id(impulse_response)] = recording
    if isinstance(roots, LoadedBundle):
        if bindings:
            raise ValueError("a LoadedBundle already contains its original recording relations")
        records = deepcopy(roots.manifest["records"])
        root_ids = list(roots.manifest["roots"])
        roles = validate_graph_structure(records, root_ids)
        arrays = dict(roots.arrays)
        objects = dict(roots.records)
        for record in records:
            record["provenance"]["source_bundle_id"] = roots.bundle_id
            record["provenance"]["source_record_id"] = record["id"]
        if notes is None:
            notes = roots.manifest["notes"]
        if extensions is None:
            extensions = deepcopy(roots.manifest["extensions"])
    else:
        if not isinstance(roots, Sequence) or isinstance(roots, (str, bytes)):
            raise TypeError("roots must be a sequence of results or a LoadedBundle")
        graph = encode_graph(roots, recording_sources=bindings)
        records, arrays, roles = graph.records, graph.arrays, graph.roles
        root_ids, objects = graph.roots, graph.objects
    notes = "" if notes is None else notes
    extensions = {} if extensions is None else extensions
    if not isinstance(notes, str) or not isinstance(extensions, dict):
        raise TypeError("notes must be str and extensions must be dict")
    _metadata(records, objects, metadata)
    # 保存前にも復元と同じ分野条件を検査し、壊れた結果容器を正本へ昇格させない。
    try:
        validate_objects(decode_graph(records, arrays, root_ids))
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise StorageError(f"cannot save inconsistent result graph: {exc}") from exc
    manifest = {
        "format": _FORMAT,
        "schema_version": _SCHEMA,
        "bundle_id": str(uuid4()),
        "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "producer": _current_producer(),
        "records": records,
        "arrays": [],
        "roots": root_ids,
        "artifacts": [],
        "notes": notes,
        "extensions": deepcopy(extensions),
    }
    # JSONの循環・巨大な注記等はNPYを書く前に拒否する。
    manifest_lower_bytes = _io.manifest_size(manifest)
    npy_bytes = sum(_io.estimate_npy_size(array) for array in arrays.values())
    wav_bytes = 0
    requests = []
    if wav:
        requests = build_wav_requests(records, arrays, root_ids, ir_wav_format=ir_wav_format)
        for request in requests:
            start = request.parameters["source_start_index"]
            stop = request.parameters["source_stop_index"]
            if start is not None and stop is not None:
                wav_bytes += 58 + 4 * (stop - start)
    if len(records) + len(arrays) + len(requests) > 100_000:
        raise StorageResourceError("record/array/artifact count exceeds 100000")
    staging: Path | None = None
    try:
        _io._directory_chain(path.parent)
        available_bytes = shutil.disk_usage(path.parent).free
        size_estimate = StorageSizeEstimate(
            npy_bytes, wav_bytes, _io.MAX_MANIFEST_BYTES, available_bytes
        )
        # WAV容量不足だけで正本を諦めない。最終manifestの長さは診断内容にも
        # 依存するため、ここでの空き容量は成功保証ではなく下限の早期検査。
        if npy_bytes + manifest_lower_bytes > available_bytes:
            raise OSError("insufficient free space for canonical NPY and manifest")
        staging = Path(tempfile.mkdtemp(prefix=_PENDING_PREFIX, dir=path.parent))
        for identifier, array in arrays.items():
            manifest["arrays"].append(
                _io.write_array(staging, identifier, array, roles[identifier])
            )
        artifacts = export_wavs(
            staging, records, arrays, root_ids, enabled=wav, ir_wav_format=ir_wav_format
        )
        manifest["artifacts"] = artifacts
        _manifest_structure(manifest)
        _io.write_manifest(staging, manifest)
        _io.publish_directory(staging, path)
    except FileExistsError as exc:
        # 公開直前の競合でも既存宛先を変更しない。一時物は診断可能な状態で残す。
        exc.staging_path = staging
        raise
    except Exception as exc:
        raise StorageWriteError(
            f"bundle could not be completed: {exc}; staging_path={staging}", staging_path=staging
        ) from exc
    return SaveResult(
        path, manifest["bundle_id"], tuple(artifacts), tuple(_warnings(artifacts)), size_estimate
    )


def load_bundle(source: str | os.PathLike, *, memory_budget_bytes: int = 4 * 2**30) -> LoadedBundle:
    """正本全体を検査して共有参照を復元する。WAVだけの異常はwarningsへ返す。

    メモリ予算は2×固有配列payloadの見積もり。RSS全体の上限ではない。
    正本の不適合では部分結果を返さず、元のファイルにも変更を加えない。
    """
    if type(memory_budget_bytes) is not int or memory_budget_bytes <= 0:
        raise ValueError("memory_budget_bytes must be a positive integer, not bool/float")
    path = Path(os.path.abspath(os.fspath(source)))
    if path.name.casefold().startswith(_PENDING_PREFIX):
        raise StorageError("an unfinished staging directory cannot be loaded")
    try:
        initial_manifest_hash = _io.sha256_file(
            path / "manifest.json", max_bytes=_io.MAX_MANIFEST_BYTES
        )
        manifest = _io.read_manifest(path)
        _manifest_structure(manifest)
        arrays = _io.read_arrays(path, manifest["arrays"], memory_budget_bytes)
        objects = decode_graph(manifest["records"], arrays, manifest["roots"])
        validate_objects(objects)
        warnings = _warnings(manifest["artifacts"])
        for artifact in manifest["artifacts"]:
            if artifact["status"] != "written":
                continue
            try:
                _io.verify_file(path, artifact["path"], artifact["file_size"], artifact["sha256"])
            except (OSError, ValueError) as exc:
                warnings.append(StorageWarning(artifact["id"], "artifact_integrity", str(exc)))
        if (
            _io.sha256_file(path / "manifest.json", max_bytes=_io.MAX_MANIFEST_BYTES)
            != initial_manifest_hash
        ):
            raise StorageError("manifest changed during loading")
    except StorageResourceError:
        raise
    except MemoryError as exc:
        raise StorageResourceError(str(exc)) from exc
    except (ValueError, TypeError, OSError, KeyError, OverflowError, RecursionError) as exc:
        if isinstance(exc, StorageError):
            raise
        raise StorageError(f"invalid bundle {path}: {exc}") from exc
    return LoadedBundle(
        path,
        manifest,
        MappingProxyType(objects),
        tuple(objects[key] for key in manifest["roots"]),
        tuple(warnings),
        MappingProxyType(arrays),
    )
