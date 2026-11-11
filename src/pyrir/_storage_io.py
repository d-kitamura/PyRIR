"""保存形式の境界: strict JSON、事前検査したNPY、安全な新規公開。

数値コアの意味・参照グラフは上位層が検査する。この層では、外部ファイルの
型・サイズ・パス・ハッシュを、配列の確保や結果の復元より先に確かめる。
"""

import ast
import ctypes
import errno
import hashlib
import io
import json
import math
import os
import re
import stat
import struct
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO

import numpy as np

MAX_MANIFEST_BYTES = 16 * 2**20
MAX_JSON_DEPTH = 32
MAX_NPY_HEADER_BYTES = 4096
MAX_DESCRIPTOR_COUNT = 100_000
_CHUNK_BYTES = 2**20
_ARRAY_ID = re.compile(r"a_[a-z0-9_]{1,62}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_DTYPES = {"<f4", "<f8", "<c16", "|b1"}
_ROLES = {
    "excitation",
    "recording",
    "inverse",
    "kernel",
    "ir",
    "window",
    "time",
    "frequency",
    "response",
    "magnitude_db",
    "phase",
    "mask",
}
_DESCRIPTOR_KEYS = {"id", "path", "dtype", "shape", "role", "nbytes", "file_size", "sha256"}


def _integer(value: object, name: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}, not bool")
    if value > sys.maxsize:
        raise ValueError(f"{name} exceeds the platform byte/index limit")
    return value


def _no_link(info: os.stat_result, name: str) -> None:
    # Windowsのjunctionはis_symlinkだけでは検出できない。
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"symlink/reparse point is not allowed: {name}")


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _fingerprint(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (*_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _absolute(directory: Path) -> Path:
    return Path(os.path.abspath(os.fspath(directory)))


def _directory_chain(directory: Path) -> tuple[tuple[Path, tuple[int, int]], ...]:
    absolute = _absolute(directory)
    chain = [*reversed(absolute.parents), absolute]
    result = []
    for path in chain:
        info = path.lstat()
        _no_link(info, str(path))
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"not a regular directory: {path}")
        result.append((path, _identity(info)))
    return tuple(result)


def _check_chain(chain: tuple[tuple[Path, tuple[int, int]], ...]) -> None:
    for path, expected in chain:
        info = path.lstat()
        _no_link(info, str(path))
        if not stat.S_ISDIR(info.st_mode) or _identity(info) != expected:
            raise OSError(f"directory changed while accessing bundle: {path}")


@contextmanager
def _directory_fd(directory: Path):
    """POSIXでは各成分をdir_fd/O_NOFOLLOWで開き、途中のリンクも辿らない。"""
    absolute = _absolute(directory)
    chain = _directory_chain(absolute)
    descriptor = None
    try:
        if os.name == "posix":
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            descriptor = os.open(absolute.anchor, flags)
            for component in absolute.parts[1:]:
                child = os.open(component, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
            if _identity(os.fstat(descriptor)) != chain[-1][1]:
                raise OSError(f"directory changed while opening bundle: {absolute}")
        yield descriptor
        _check_chain(chain)
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _relative_parts(relative_path: str) -> tuple[str, ...]:
    if not isinstance(relative_path, str) or not relative_path:
        raise ValueError("bundle path must be a nonempty relative string")
    if "\\" in relative_path or ":" in relative_path or "\x00" in relative_path:
        raise ValueError(f"invalid relative bundle path: {relative_path!r}")
    parts = tuple(relative_path.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"invalid relative bundle path: {relative_path!r}")
    return parts


@contextmanager
def _open_member(directory: Path, relative_path: str, *, create: bool = False):
    parts = _relative_parts(relative_path)
    parent = _absolute(directory).joinpath(*parts[:-1])
    # _directory_fdはbundle自身を含む全親成分を検査する。
    with _directory_fd(parent) as parent_fd:
        name = parts[-1]
        full_path = parent / name
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
        flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        before = None
        if not create:
            before = full_path.lstat()
            _no_link(before, relative_path)
            if not stat.S_ISREG(before.st_mode):
                raise ValueError(f"bundle member is not a regular file: {relative_path}")
        descriptor = os.open(
            name if parent_fd is not None else full_path, flags, 0o600, dir_fd=parent_fd
        )
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode):
                raise ValueError(f"bundle member is not a regular file: {relative_path}")
            if before is not None:
                # CPython 3.12/Windowsのlstatはctimeを作成時刻として返すが、
                # fstatは変更時刻を返し得る。時刻は同じAPI同士で厳密比較し、
                # pathとdescriptorの対応はidentityとbyte数で検査する。
                if _identity(before) != _identity(opened) or before.st_size != opened.st_size:
                    raise OSError(f"file changed while opening: {relative_path}")
                path_opened = full_path.lstat()
                _no_link(path_opened, relative_path)
                if _fingerprint(before) != _fingerprint(path_opened):
                    raise OSError(f"file changed while opening: {relative_path}")
            with os.fdopen(descriptor, "wb" if create else "rb") as stream:
                descriptor = -1
                yield stream
                stream.flush()
                after = os.fstat(stream.fileno())
                current = full_path.lstat()
                _no_link(current, relative_path)
                if _identity(current) != _identity(after) or current.st_size != after.st_size:
                    raise OSError(f"file was replaced while accessing: {relative_path}")
                if not create and (
                    _fingerprint(after) != _fingerprint(opened)
                    or _fingerprint(current) != _fingerprint(before)
                ):
                    raise OSError(f"file changed while reading: {relative_path}")
        finally:
            if descriptor != -1:
                os.close(descriptor)


def _ensure_arrays(directory: Path) -> None:
    with _directory_fd(directory) as descriptor:
        try:
            os.mkdir(
                "arrays" if descriptor is not None else Path(directory) / "arrays",
                mode=0o700,
                dir_fd=descriptor,
            )
        except FileExistsError:
            pass
    _directory_chain(Path(directory) / "arrays")


def _depth_before_parse(text: str) -> None:
    depth = 0
    quoted = False
    escaped = False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH}")
        elif character in "]}":
            depth -= 1


def _pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("nonfinite JSON number is not allowed")
    return parsed


def _json_constant(value: str):
    raise ValueError(f"nonstandard JSON token is not allowed: {value}")


def _json_tree(value: object) -> None:
    stack = [(value, 0)]
    visits = 0
    while stack:
        current, depth = stack.pop()
        visits += 1
        # 共有されたPythonの部分木もJSONでは出現回数だけ展開される。
        # 1つのJSON値は最低1 byteを要するので、この下限で止めても
        # byte上限内に収まる正当な木を除外しない。循環だけでなく、
        # 小さいDAGが指数的に展開される入力でも検査量を有限にする。
        if visits > MAX_MANIFEST_BYTES:
            raise ValueError(f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
        if type(current) in (dict, list):
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH}")
            if type(current) is dict:
                if not all(type(key) is str for key in current):
                    raise ValueError("JSON object keys must be strings")
                stack.extend((item, depth) for item in current.values())
            else:
                stack.extend((item, depth) for item in current)
        elif type(current) is float:
            if not math.isfinite(current):
                raise ValueError("nonfinite JSON number is not allowed")
        elif current is not None and type(current) not in (str, int, bool):
            raise ValueError(f"not a JSON value: {type(current).__name__}")


def read_manifest(directory: Path) -> dict:
    """16 MiBと深さを先に制限してstrict JSON objectを読む。"""
    with _open_member(Path(directory), "manifest.json") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > MAX_MANIFEST_BYTES:
            raise ValueError(f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
        payload = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(payload) != size or len(payload) > MAX_MANIFEST_BYTES:
            raise OSError("manifest changed while reading")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("manifest must be UTF-8") from exc
    if text.startswith("\ufeff"):
        raise ValueError("manifest must not contain a UTF-8 BOM")
    _depth_before_parse(text)
    try:
        result = json.loads(
            text, object_pairs_hook=_pairs, parse_float=_json_float, parse_constant=_json_constant
        )
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("invalid manifest JSON") from exc
    if type(result) is not dict:
        raise ValueError("manifest must be a JSON object")
    return result


def _manifest_chunks(manifest: dict):
    """サイズ見積りとwriterで同じUTF-8表現・末尾改行を使う。"""
    encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, indent=2)
    for chunk in encoder.iterencode(manifest):
        yield chunk.encode("utf-8")
    yield b"\n"


def manifest_size(manifest: dict) -> int:
    """JSON木と16 MiB上限を検査し、書込みと一致するbyte数を返す。"""
    if type(manifest) is not dict:
        raise ValueError("manifest must be a JSON object")
    _json_tree(manifest)
    total = 0
    for chunk in _manifest_chunks(manifest):
        total += len(chunk)
        if total > MAX_MANIFEST_BYTES:
            raise ValueError(f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
    return total


def write_manifest(directory: Path, manifest: dict) -> None:
    """一時bundleの新規manifestを書き、既存ファイルは置き換えない。"""
    manifest_size(manifest)  # 不正な巨大JSONでも部分manifestを作成しない。
    total = 0
    expected = hashlib.sha256()
    with _open_member(Path(directory), "manifest.json", create=True) as stream:
        for chunk in _manifest_chunks(manifest):
            total += len(chunk)
            if total > MAX_MANIFEST_BYTES:
                raise ValueError(f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
            expected.update(chunk)
            stream.write(chunk)
    # 書込後の値を「期待値」にすると、無通知の書込破損を追認してしまう。
    # encoderから得た元byte列を基準に、close後に通常ファイルを読み返す。
    verify_file(Path(directory), "manifest.json", total, expected.hexdigest())


def _hash_stream(stream: BinaryIO) -> str:
    # 読み始めのサイズを上限にする。追記され続けるファイルを無限に読まない。
    remaining = os.fstat(stream.fileno()).st_size - stream.tell()
    digest = hashlib.sha256()
    while remaining:
        chunk = stream.read(min(_CHUNK_BYTES, remaining))
        if not chunk:
            raise OSError("file was truncated while hashing")
        digest.update(chunk)
        remaining -= len(chunk)
    if stream.read(1):
        raise OSError("file grew while hashing")
    return digest.hexdigest()


def sha256_file(path: Path, *, max_bytes: int | None = None) -> str:
    """同時変更を検査しながら通常ファイルの全byteをストリーミングする。"""
    if max_bytes is not None:
        _integer(max_bytes, "max_bytes")
    path = Path(path)
    with _open_member(path.parent, path.name) as stream:
        if max_bytes is not None and os.fstat(stream.fileno()).st_size > max_bytes:
            raise ValueError(f"file exceeds {max_bytes} bytes: {path.name}")
        return _hash_stream(stream)


def verify_file(
    directory: Path, relative_path: str, expected_size: int, expected_hash: str
) -> None:
    _integer(expected_size, "file_size")
    if not isinstance(expected_hash, str) or _HASH.fullmatch(expected_hash) is None:
        raise ValueError("sha256 must be 64 lowercase hex characters")
    with _open_member(Path(directory), relative_path) as stream:
        actual = os.fstat(stream.fileno()).st_size
        if actual != expected_size:
            raise ValueError(f"file_size mismatch for {relative_path}: {actual} != {expected_size}")
        if _hash_stream(stream) != expected_hash:
            raise ValueError(f"sha256 mismatch for {relative_path}")


def _descriptor(descriptor: dict) -> tuple[str, np.dtype, int]:
    if type(descriptor) is not dict or set(descriptor) != _DESCRIPTOR_KEYS:
        raise ValueError("array descriptor keys do not match schema")
    identifier = descriptor["id"]
    if not isinstance(identifier, str) or _ARRAY_ID.fullmatch(identifier) is None:
        raise ValueError("array id must start with a_ and contain lowercase safe characters")
    if descriptor["path"] != f"arrays/{identifier}.npy":
        raise ValueError(f"invalid fixed array path for {identifier}")
    dtype = descriptor["dtype"]
    if not isinstance(dtype, str) or dtype not in _DTYPES:
        raise ValueError(f"unsupported canonical dtype for {identifier}")
    shape = descriptor["shape"]
    if type(shape) is not list or len(shape) != 1:
        raise ValueError(f"array shape must be [N]: {identifier}")
    length = _integer(shape[0], "shape[0]")
    expected_bytes = length * np.dtype(dtype).itemsize
    if expected_bytes > sys.maxsize:
        raise ValueError(f"array byte size exceeds platform limit: {identifier}")
    if _integer(descriptor["nbytes"], "nbytes") != expected_bytes:
        raise ValueError(f"nbytes mismatch for {identifier}")
    size = _integer(descriptor["file_size"], "file_size", minimum=10)
    if size < expected_bytes + 10 or size > expected_bytes + 10 + MAX_NPY_HEADER_BYTES:
        raise ValueError(f"file_size incompatible with NPY bounds: {identifier}")
    if not isinstance(descriptor["role"], str) or descriptor["role"] not in _ROLES:
        raise ValueError(f"unknown array role: {identifier}")
    checksum = descriptor["sha256"]
    if not isinstance(checksum, str) or _HASH.fullmatch(checksum) is None:
        raise ValueError(f"invalid sha256: {identifier}")
    return identifier, np.dtype(dtype), length


def _header(stream: BinaryIO, descriptor: dict) -> int:
    if stream.read(8) != b"\x93NUMPY\x01\x00":
        raise ValueError(f"only NPY v1.0 is supported: {descriptor['id']}")
    size_bytes = stream.read(2)
    if len(size_bytes) != 2:
        raise ValueError("truncated NPY header length")
    length = struct.unpack("<H", size_bytes)[0]
    if not 0 < length <= MAX_NPY_HEADER_BYTES:
        raise ValueError("NPY header exceeds the permitted size")
    raw = stream.read(length)
    if len(raw) != length or not raw.endswith(b"\n") or (10 + length) % 16:
        raise ValueError("invalid NPY header length/padding")
    try:
        expression = ast.parse(raw.decode("latin1").strip(), mode="eval")
        if not isinstance(expression.body, ast.Dict):
            raise ValueError("NPY header must be a dictionary")
        keys = [ast.literal_eval(key) for key in expression.body.keys]
        if keys != list(dict.fromkeys(keys)) or set(keys) != {"descr", "fortran_order", "shape"}:
            raise ValueError("NPY header has missing/duplicate/unknown keys")
        header = ast.literal_eval(expression)
    except (SyntaxError, TypeError, RecursionError, MemoryError) as exc:
        raise ValueError("invalid NPY literal header") from exc
    if type(header["descr"]) is not str or header["descr"] != descriptor["dtype"]:
        raise ValueError("NPY dtype disagrees with descriptor")
    if type(header["fortran_order"]) is not bool or header["fortran_order"]:
        raise ValueError("NPY must use C order")
    shape = header["shape"]
    if (
        type(shape) is not tuple
        or len(shape) != 1
        or type(shape[0]) is not int
        or shape[0] != descriptor["shape"][0]
    ):
        raise ValueError("NPY shape disagrees with descriptor")
    offset = 10 + length
    if offset + descriptor["nbytes"] != descriptor["file_size"]:
        raise ValueError("NPY payload length disagrees with descriptor")
    return offset


def _array_header(samples: np.ndarray) -> tuple[np.dtype, bytes]:
    """1次元配列の形式を検査し、payloadを確保せず固定headerを作る。"""
    if type(samples) is not np.ndarray or samples.ndim != 1:
        raise ValueError("NPY source must be a one-dimensional plain ndarray")
    canonical_dtype = samples.dtype.newbyteorder("<")
    if canonical_dtype.str not in _DTYPES:
        raise ValueError("unsupported NPY source dtype")
    stream = io.BytesIO()
    np.lib.format.write_array_header_1_0(
        stream,
        {"descr": canonical_dtype.str, "fortran_order": False, "shape": samples.shape},
    )
    header = stream.getvalue()
    if len(header) - 10 > MAX_NPY_HEADER_BYTES:
        raise ValueError("NPY header exceeds the permitted size")
    return canonical_dtype, header


def estimate_npy_size(samples: np.ndarray) -> int:
    """writerと同じNPY headerとpayloadの合計。配列のコピー・走査はしない。"""
    _, header = _array_header(samples)
    return len(header) + samples.nbytes


def write_array(directory: Path, array_id: str, samples: np.ndarray, role: str) -> dict:
    """NPY v1へ型を縮小せず保存し、符号付き零・NaN payloadも保持する。"""
    if not isinstance(array_id, str) or _ARRAY_ID.fullmatch(array_id) is None:
        raise ValueError("invalid array id")
    if not isinstance(role, str) or role not in _ROLES:
        raise ValueError("invalid array role")
    canonical_dtype, header = _array_header(samples)
    # 同じ浮動小数点型のbyte順だけを変え、演算や値の再解釈を避ける。
    canonical = np.array(samples, copy=True, order="C", subok=False)
    if canonical.dtype.byteorder == ">" or (
        canonical.dtype.byteorder == "=" and sys.byteorder == "big"
    ):
        canonical.byteswap(inplace=True)
    canonical = canonical.view(canonical_dtype)
    directory = Path(directory)
    _ensure_arrays(directory)
    relative_path = f"arrays/{array_id}.npy"
    expected = hashlib.sha256(header)
    with _open_member(directory, relative_path, create=True) as stream:
        stream.write(header)
        payload = memoryview(canonical).cast("B")
        for start in range(0, payload.nbytes, _CHUNK_BYTES):
            chunk = payload[start : start + _CHUNK_BYTES]
            expected.update(chunk)
            stream.write(chunk)
    size = len(header) + canonical.nbytes
    checksum = expected.hexdigest()
    # descriptorには意図したheader/payloadのhashだけを採用する。読戻しで
    # byte数・hashが違えば、破損値を正常な正本として公開しない。
    verify_file(directory, relative_path, size, checksum)
    result = {
        "id": array_id,
        "path": relative_path,
        "dtype": canonical_dtype.str,
        "shape": [canonical.size],
        "role": role,
        "nbytes": canonical.nbytes,
        "file_size": size,
        "sha256": checksum,
    }
    _descriptor(result)
    return result


def read_arrays(directory: Path, descriptors: list[dict], memory_budget_bytes: int) -> dict:
    """全ヘッダー・hash・資源を検査してから、所有した読取専用配列を復元する。"""
    budget = _integer(memory_budget_bytes, "memory_budget_bytes", minimum=1)
    if type(descriptors) is not list or len(descriptors) > MAX_DESCRIPTOR_COUNT:
        raise ValueError("array descriptors must be a bounded list")
    validated = []
    seen = set()
    total = 0
    for descriptor in descriptors:
        identifier, dtype, length = _descriptor(descriptor)
        if identifier in seen:
            raise ValueError(f"duplicate array id: {identifier}")
        seen.add(identifier)
        total += descriptor["nbytes"]
        validated.append((descriptor, dtype, length))
    required = 2 * total
    if required > sys.maxsize or required > budget:
        raise MemoryError(f"array loading requires {required} bytes; budget is {budget}")
    directory = Path(directory)
    _directory_chain(directory)
    # 全ファイルを先に検査する。後方の壊れたヘッダーのために先行配列を確保しない。
    preflight = []
    for descriptor, dtype, length in validated:
        with _open_member(directory, descriptor["path"]) as stream:
            info = os.fstat(stream.fileno())
            if info.st_size != descriptor["file_size"]:
                raise ValueError(f"file_size mismatch for {descriptor['id']}")
            offset = _header(stream, descriptor)
            stream.seek(0)
            if _hash_stream(stream) != descriptor["sha256"]:
                raise ValueError(f"sha256 mismatch for {descriptor['id']}")
            preflight.append((descriptor, dtype, length, offset, _fingerprint(info)))
    result = {}
    for descriptor, dtype, length, offset, original in preflight:
        with _open_member(directory, descriptor["path"]) as stream:
            if _fingerprint(os.fstat(stream.fileno())) != original:
                raise OSError(f"NPY changed after preflight: {descriptor['id']}")
            array = np.empty(length, dtype=dtype)
            digest = hashlib.sha256(stream.read(offset))
            payload = memoryview(array).cast("B")
            for start in range(0, payload.nbytes, _CHUNK_BYTES):
                destination = payload[start : start + _CHUNK_BYTES]
                count = stream.readinto(destination)
                if count != len(destination):
                    raise OSError(f"truncated/changed NPY payload: {descriptor['id']}")
                digest.update(destination)
            if stream.read(1) or digest.hexdigest() != descriptor["sha256"]:
                raise ValueError(f"NPY changed while loading: {descriptor['id']}")
            array.flags.writeable = False
            result[descriptor["id"]] = array
    return result


def publish_directory(staging: Path, destination: Path) -> None:
    """完成bundleを宛先未存在の場合だけ公開する（既存の空dirも保護）。"""
    staging, destination = _absolute(staging), _absolute(destination)
    _directory_chain(staging)
    _directory_chain(destination.parent)
    if staging.parent != destination.parent:
        raise ValueError("staging and destination must have the same parent directory")
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        try:
            renameat2 = libc.renameat2
        except AttributeError as exc:
            raise OSError("atomic no-clobber directory publication requires renameat2") from exc
        renameat2.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        renameat2.restype = ctypes.c_int
        with _directory_fd(staging.parent) as parent_fd:
            result = renameat2(
                parent_fd, os.fsencode(staging.name), parent_fd, os.fsencode(destination.name), 1
            )  # RENAME_NOREPLACE
            if result != 0:
                number = ctypes.get_errno()
                if number == errno.EEXIST:
                    raise FileExistsError(number, os.strerror(number), str(destination))
                raise OSError(number, os.strerror(number), str(destination))
    elif os.name == "nt":
        # Windowsのos.renameは既存宛先を置換しない。POSIXのrenameとは異なる。
        os.rename(staging, destination)
    else:
        raise OSError("atomic no-clobber directory publication supports Linux and Windows")
