"""Untrusted upload → bounded in-memory files (M8, docs/KNOWLEDGE_ONBOARDING.md «Безопасность»).

Nothing is written to disk: a ZIP is read entry by entry with caps on the count (checked from the end-of-central-
directory record before the directory is parsed), every size, the total expanded size and the compression ratio of
every entry above a small floor AND of the archive as a whole (DEF-07); a DOCX is held to the same budgets inside
(its parts count toward the expanded size); a path is a DISPLAY value checked for traversal (`..`, absolute, drive letters,
`%2e%2e`, backslashes), control characters, depth and Unicode confusable collisions. Symlinks, special files,
encrypted entries and nested archives are refused. A refused entry stays visible as a refused item (no silent
omission) but its bytes are never kept.
"""

from __future__ import annotations

import io
import stat
import unicodedata
import urllib.parse
import zipfile
from dataclasses import dataclass, field

from app.errors import ApiError

MIB = 1024 * 1024
MAX_DEPTH = 8
MAX_PATH_CHARS = 255
NESTED_ARCHIVES = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".jar")
_CHUNK = 64 * 1024
# Below this an entry cannot amplify much (200 files × 64 KiB = 12.5 MiB); above it — in an entry, in the archive as
# a whole, inside a DOCX — the compression ratio must stay ≤ `max_ratio` (DEF-07).
RATIO_MIN_BYTES = 64 * 1024
DOCX_PARTS = 1000  # parts of one DOCX (a normal document has a few dozen)
DOCX_EXPANSION = 2  # all parts of one DOCX together: at most twice the per-file budget
_EOCD = b"PK\x05\x06"


@dataclass(frozen=True)
class IngestLimits:
    upload_bytes: int = 20 * MIB
    expanded_bytes: int = 100 * MIB
    max_files: int = 200
    file_bytes: int = 10 * MIB
    max_ratio: int = 50


@dataclass(frozen=True)
class IncomingFile:
    path: str  # the safe display path (NFC, «/»-separated); never a filesystem destination
    data: bytes | None  # None: refused (see `refused`)
    refused: str | None = None  # error code of a refused entry
    refused_message: str | None = None
    expanded: int = 0  # bytes once unpacked (the parts of a DOCX); 0: the data as is

    @property
    def expanded_size(self) -> int:
        return 0 if self.data is None else max(self.expanded, len(self.data))


@dataclass
class Ingested:
    source_kind: str
    files: list[IncomingFile] = field(default_factory=list)

    @property
    def bytes_total(self) -> int:
        return sum(len(f.data) for f in self.files if f.data is not None)

    @property
    def expanded_total(self) -> int:
        """What the files occupy once unpacked (a DOCX by its parts): the budget `expanded_bytes` applies to it."""
        return sum(f.expanded_size for f in self.files)


def _refuse(path: str, code: str, message: str) -> IncomingFile:
    return IncomingFile(path=path, data=None, refused=code, refused_message=message)


def display_path(raw: str) -> str:
    """A readable, bounded label of an untrusted name (never used as a filesystem path)."""
    text = "".join(ch if ch.isprintable() else "?" for ch in unicodedata.normalize("NFC", raw))
    return text[:MAX_PATH_CHARS] or "без имени"


def safe_path(raw: str) -> tuple[str | None, str | None]:
    """(normalized path, None) or (None, refusal message). The path is relative, «/»-separated, NFC."""
    if not raw or not raw.strip():
        return None, "Пустое имя файла."
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return None, "Имя содержит управляющие символы."
    decoded = urllib.parse.unquote(raw)
    candidate = unicodedata.normalize("NFC", decoded).replace("\\", "/")
    if (
        candidate.startswith("/")
        or (len(candidate) > 1 and candidate[1] == ":")
        or candidate.startswith("//")
    ):
        return None, "Абсолютный путь запрещён."
    parts = [p for p in candidate.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None, "Выход за пределы архива («..») запрещён."
    if not parts:
        return None, "Пустой путь."
    if len(parts) > MAX_DEPTH:
        return None, f"Слишком глубокая вложенность папок (больше {MAX_DEPTH})."
    path = "/".join(parts)
    if len(path) > MAX_PATH_CHARS:
        return None, f"Путь длиннее {MAX_PATH_CHARS} символов."
    return path, None


def _collision_key(path: str) -> str:
    """Paths that look the same to a person (case, compatibility forms) collide."""
    return unicodedata.normalize("NFKC", path).casefold()


def _is_nested_archive(path: str) -> bool:
    return path.casefold().endswith(NESTED_ARCHIVES)


def directory_entries(data: bytes) -> int | None:
    """Entry count of a ZIP from its end-of-central-directory record — read BEFORE zipfile parses the whole directory
    (50 000 entries would cost tens of MiB first). None: no record found or ZIP64 (zipfile reads those)."""
    tail = data[-(22 + 0xFFFF) :]
    pos = tail.rfind(_EOCD)
    if pos < 0 or pos + 22 > len(tail):
        return None
    total = int.from_bytes(tail[pos + 10 : pos + 12], "little")
    return None if total == 0xFFFF else total


def _ratio(expanded: int, compressed: int) -> float:
    return expanded / max(1, compressed)


def docx_expansion(data: bytes, limits: IngestLimits) -> tuple[int, str | None]:
    """(bytes the parts of a DOCX unpack to, refusal message or None): the M8 budgets apply inside OOXML too — not
    the larger limits of assistant attachments. A file that is not a ZIP is left to the parser (it reports it)."""
    count = directory_entries(data)
    if count is not None and count > DOCX_PARTS:
        return 0, f"В DOCX больше {DOCX_PARTS} частей: так не выглядит обычный документ."
    try:
        infos = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError):
        return 0, None
    if len(infos) > DOCX_PARTS:
        return 0, f"В DOCX больше {DOCX_PARTS} частей: так не выглядит обычный документ."
    total = 0
    for info in infos:
        total += info.file_size
        if info.file_size > limits.file_bytes:
            return total, (
                f"Часть DOCX после распаковки больше {limits.file_bytes // MIB} МБ: сохраните документ заново без "
                "лишних данных или разделите его."
            )
        if info.file_size > RATIO_MIN_BYTES and _ratio(info.file_size, info.compress_size) > limits.max_ratio:
            return total, (
                f"Часть DOCX сжата сильнее {limits.max_ratio}:1 (похоже на zip-бомбу): файл не разбирается."
            )
    if total > limits.file_bytes * DOCX_EXPANSION:
        return total, (
            f"DOCX после распаковки больше {limits.file_bytes * DOCX_EXPANSION // MIB} МБ: разделите документ."
        )
    return total, None


def _add(out: Ingested, seen: dict[str, str], raw_name: str, data: bytes, limits: IngestLimits) -> None:
    path, problem = safe_path(raw_name)
    label = path or display_path(raw_name)
    if path is None:
        out.files.append(_refuse(label, "unsafe_path", problem or "Небезопасный путь."))
        return
    key = _collision_key(path)
    if key in seen:
        out.files.append(
            _refuse(label, "path_collision", f"Имя совпадает с «{seen[key]}» (регистр или похожие символы).")
        )
        return
    seen[key] = path
    if _is_nested_archive(path):
        out.files.append(_refuse(label, "nested_archive", "Вложенные архивы не распаковываются."))
        return
    if len(data) > limits.file_bytes:
        out.files.append(_refuse(label, "file_too_large", f"Файл больше {limits.file_bytes // MIB} МБ."))
        return
    expanded = 0
    if path.casefold().endswith(".docx"):
        expanded, problem = docx_expansion(data, limits)
        if problem is not None:
            out.files.append(_refuse(label, "docx_expansion_exceeded", problem))
            return
    out.files.append(IncomingFile(path=path, data=data, expanded=expanded))
    if out.expanded_total > limits.expanded_bytes:
        raise _over_budget(limits)


def _too_many(limits: IngestLimits) -> ApiError:
    return ApiError(413, "too_many_files", f"В пакете больше {limits.max_files} файлов: разделите его.")


def _over_budget(limits: IngestLimits) -> ApiError:
    return ApiError(
        413,
        "archive_too_large",
        f"После распаковки больше {limits.expanded_bytes // MIB} МБ: разделите пакет.",
    )


def _ratio_exceeded() -> ApiError:
    return ApiError(
        413,
        "archive_ratio_exceeded",
        "Подозрительно высокая степень сжатия (похоже на zip-бомбу): архив не распакован.",
    )


def _directory_cap(limits: IngestLimits) -> int:
    """Entries a ZIP of `max_files` documents may carry: folders and the OS junk (`__MACOSX/._*`) come on top."""
    return limits.max_files * 4 + 16


def declared_size(data: bytes, limits: IngestLimits) -> int:
    """What an uploaded ZIP declares it unpacks to (its documents only) — for the budget across all archives of one
    upload, checked before anything is decompressed. Problems are left to `read_zip` (it raises the right 4xx)."""
    count = directory_entries(data)
    if count is not None and count > _directory_cap(limits):
        raise _too_many(limits)
    try:
        infos = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError):
        return 0
    return sum(i.file_size for i in infos if not i.is_dir() and not is_system_junk(entry_name(i)))


_JUNK_NAMES = frozenset({".ds_store", "thumbs.db", "desktop.ini"})


def is_system_junk(raw: str) -> bool:
    """Files an OS adds by itself (Finder `__MACOSX/` and `._*`, `.DS_Store`, `Thumbs.db`, `desktop.ini`): skipped
    silently — they are not documents and must not use up the file cap."""
    parts = raw.replace("\\", "/").split("/")
    base = parts[-1].casefold()
    return parts[0] == "__MACOSX" or base in _JUNK_NAMES or base.startswith("._")


def entry_name(info: zipfile.ZipInfo) -> str:
    """The entry name; without the UTF-8 flag a non-ASCII name is re-decoded as UTF-8, else cp866 (Windows Explorer
    writes OEM code pages; Python reads such names as cp437 mojibake)."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.orig_filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    if raw.isascii():
        return info.filename
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp866")


def read_zip(data: bytes, limits: IngestLimits, out: Ingested, seen: dict[str, str]) -> None:
    """Entries of one uploaded ZIP into `out`. Archive-level problems are 4xx; entry-level ones are refused items.
    The expanded-size budget is shared with everything already in `out` (several archives in one upload)."""
    count = directory_entries(data)
    if count is not None and count > _directory_cap(limits):
        raise _too_many(limits)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, EOFError) as exc:
        raise ApiError(422, "archive_corrupt", "Архив повреждён или это не ZIP.") from exc
    entries = [i for i in infos if not i.is_dir() and not is_system_junk(entry_name(i))]
    if not entries:
        raise ApiError(422, "upload_empty", "В архиве нет файлов.")
    if any(i.flag_bits & 0x1 for i in entries):
        raise ApiError(422, "archive_encrypted", "Архив зашифрован: загрузите архив без пароля.")
    if len(entries) + len(out.files) > limits.max_files:
        raise _too_many(limits)
    already = out.expanded_total
    declared = sum(i.file_size for i in entries)
    if already + declared > limits.expanded_bytes:
        raise ApiError(
            413,
            "archive_too_large",
            f"После распаковки больше {limits.expanded_bytes // MIB} МБ: разделите архив.",
        )
    # the archive as a whole: many small entries of a bomb are each under the per-entry floor (DEF-07)
    if (
        declared > RATIO_MIN_BYTES
        and _ratio(declared, sum(i.compress_size for i in entries)) > limits.max_ratio
    ):
        raise _ratio_exceeded()
    for info in entries:
        name = entry_name(info)
        mode = (info.external_attr >> 16) & 0xFFFF
        if stat.S_IFMT(mode) and not stat.S_ISREG(mode):  # type bits present and not a regular file
            label = display_path(name)
            kind = "символическая ссылка" if stat.S_ISLNK(mode) else "специальный файл"
            out.files.append(_refuse(label, "special_file", f"Запрещено: {kind}."))
            continue
        if info.file_size > RATIO_MIN_BYTES and _ratio(info.file_size, info.compress_size) > limits.max_ratio:
            raise _ratio_exceeded()
        if info.file_size > limits.file_bytes:
            out.files.append(
                _refuse(
                    display_path(name),
                    "file_too_large",
                    f"Файл больше {limits.file_bytes // MIB} МБ.",
                )
            )
            continue
        try:
            with archive.open(info) as handle:
                buf = bytearray()
                while chunk := handle.read(_CHUNK):
                    buf += chunk
                    if len(buf) > info.file_size or len(buf) > limits.file_bytes:
                        raise ApiError(
                            413, "archive_ratio_exceeded", "Размер файла в архиве не совпадает с объявленным."
                        )
        except ApiError:
            raise
        except (zipfile.BadZipFile, RuntimeError, ValueError, EOFError, OSError, NotImplementedError) as exc:
            raise ApiError(422, "archive_corrupt", "Архив повреждён: файл не читается.") from exc
        if out.expanded_total + len(buf) > limits.expanded_bytes:
            raise _over_budget(limits)
        _add(out, seen, name, bytes(buf), limits)  # a DOCX entry counts by its parts (checked inside)


def is_zip(name: str | None) -> bool:
    """An uploaded part is an archive only by its `.zip` name: DOCX (and other OOXML) files are ZIPs inside too."""
    return bool(name and name.casefold().endswith(".zip"))
