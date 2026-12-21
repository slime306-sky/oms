"""Shared handling of uploaded files: what is accepted, how it is stored and how it is served.

The type of a file is decided from its contents. The uploader's Content-Type is ignored.
"""

import hashlib
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from os_oms.core.config import settings

_CHUNK_SIZE = 64 * 1024

_OOXML = "application/vnd.openxmlformats-officedocument."
# content type -> extension used on disk
_IMAGE_AND_PDF_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "application/pdf": ".pdf",
}
# extension -> content type, for formats whose contents alone do not identify them
_OLD_OFFICE_TYPES = {
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
    ".ppt": "application/vnd.ms-powerpoint",
}
_NEW_OFFICE_TYPES = {
    ".docx": (_OOXML + "wordprocessingml.document", "word/"),
    ".xlsx": (_OOXML + "spreadsheetml.sheet", "xl/"),
    ".pptx": (_OOXML + "presentationml.presentation", "ppt/"),
}
_TEXT_TYPES = {".txt": "text/plain", ".csv": "text/csv"}
_HEIC_BRANDS = {b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1"}

_SERVED_TYPES = (
    set(_IMAGE_AND_PDF_TYPES)
    | set(_OLD_OFFICE_TYPES.values())
    | {content_type for content_type, _ in _NEW_OFFICE_TYPES.values()}
    | set(_TEXT_TYPES.values())
)


@dataclass(frozen=True)
class StoredUpload:
    path: Path
    original_filename: str
    stored_filename: str
    content_type: str
    file_size: int
    sha256: str


def _clean_filename(raw_name: str | None, fallback: str) -> str:
    name = (raw_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    if len(name) > 255:
        suffix = Path(name).suffix[:16]
        name = name[: 255 - len(suffix)] + suffix
    return name or fallback


def _is_text(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as text:
            while chunk := text.read(_CHUNK_SIZE):
                if "\x00" in chunk:
                    return False
    except UnicodeDecodeError:
        return False
    return True


def _detect_type(path: Path, filename: str, *, allow_documents: bool) -> tuple[str, str] | None:
    """Return (content type, extension) for an accepted file, or None."""
    with path.open("rb") as stored:
        head = stored.read(16)

    detected = None
    if head.startswith(b"\xff\xd8\xff"):
        detected = "image/jpeg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "image/png"
    elif head.startswith((b"GIF87a", b"GIF89a")):
        detected = "image/gif"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        detected = "image/webp"
    elif head[4:8] == b"ftyp" and head[8:12] in _HEIC_BRANDS:
        detected = "image/heic"
    elif head.startswith(b"%PDF-"):
        detected = "application/pdf"
    if detected is not None:
        return detected, _IMAGE_AND_PDF_TYPES[detected]
    if not allow_documents:
        return None

    extension = Path(filename).suffix.lower()
    if extension in _OLD_OFFICE_TYPES and head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return _OLD_OFFICE_TYPES[extension], extension
    if extension in _NEW_OFFICE_TYPES and head.startswith(b"PK\x03\x04"):
        content_type, folder = _NEW_OFFICE_TYPES[extension]
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
        except (zipfile.BadZipFile, ValueError, NotImplementedError):
            return None
        if "[Content_Types].xml" in names and any(name.startswith(folder) for name in names):
            return content_type, extension
        return None
    if extension in _TEXT_TYPES and _is_text(path):
        return _TEXT_TYPES[extension], extension
    return None


def discard_uploads(directory: Path, uploads: Iterable[StoredUpload | Path]) -> None:
    """Remove files that did not end up belonging to a saved record."""
    for upload in uploads:
        path = upload.path if isinstance(upload, StoredUpload) else upload
        path.unlink(missing_ok=True)
    try:
        directory.rmdir()
    except OSError:
        pass  # Still holds earlier files, or was never created.


async def store_uploads(
    files: list[UploadFile],
    *,
    storage_root: Path,
    record_id: object,
    existing_count: int,
    max_file_bytes: int,
    allow_documents: bool,
    fallback_name: str,
) -> list[StoredUpload]:
    """Check and store every file of one request, or store none of them."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="At least one file is required."
        )
    if len(files) > settings.upload_max_files_per_request:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"At most {settings.upload_max_files_per_request} files are allowed per request.",
        )
    if existing_count + len(files) > settings.upload_max_files_per_record:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A record can hold at most {settings.upload_max_files_per_record} files.",
        )

    directory = storage_root / str(record_id)
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    stored: list[StoredUpload] = []
    request_bytes = 0

    try:
        for upload in files:
            original_filename = _clean_filename(upload.filename, fallback_name)
            temporary_path = directory / f"{uuid4().hex}.part"
            written.append(temporary_path)
            hasher = hashlib.sha256()
            file_size = 0
            with temporary_path.open("wb") as out_file:
                while chunk := await upload.read(_CHUNK_SIZE):
                    file_size += len(chunk)
                    request_bytes += len(chunk)
                    if file_size > max_file_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail=(
                                f"File '{original_filename}' exceeds maximum allowed size of "
                                f"{max_file_bytes} bytes."
                            ),
                        )
                    if request_bytes > settings.upload_max_total_size_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail=(
                                "The files exceed the maximum total size of "
                                f"{settings.upload_max_total_size_bytes} bytes."
                            ),
                        )
                    hasher.update(chunk)
                    out_file.write(chunk)

            if file_size == 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File '{original_filename}' is empty.",
                )
            detected = await run_in_threadpool(
                _detect_type, temporary_path, original_filename, allow_documents=allow_documents
            )
            if detected is None:
                allowed = (
                    "image, PDF, Word, Excel, PowerPoint, text and CSV"
                    if allow_documents
                    else "image and PDF"
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File '{original_filename}' is not allowed. Use {allowed} files.",
                )

            content_type, extension = detected
            stored_filename = f"{uuid4()}{extension}"
            final_path = directory / stored_filename
            written.append(final_path)
            temporary_path.replace(final_path)
            stored.append(
                StoredUpload(
                    path=final_path,
                    original_filename=original_filename,
                    stored_filename=stored_filename,
                    content_type=content_type,
                    file_size=file_size,
                    sha256=hasher.hexdigest(),
                )
            )
    except BaseException:  # Also when the client disconnects and the request is cancelled.
        discard_uploads(directory, written)
        raise
    return stored


def attachment_response(path: Path, content_type: str, filename: str) -> FileResponse:
    """Serve a stored file so that a browser downloads it and never runs it."""
    return FileResponse(
        path=path,
        # Files stored before contents were checked may carry any type the uploader claimed.
        media_type=content_type if content_type in _SERVED_TYPES else "application/octet-stream",
        filename=filename,
        content_disposition_type="attachment",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )
