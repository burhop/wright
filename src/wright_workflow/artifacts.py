"""Verified files and their exact producing run, step and port."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
import struct
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Literal

from .paths import ConfinedDirectory
from .source import _error, _invalid

ResultKind = Literal["text", "image", "file", "structured", "cad_model", "analysis"]
ArtifactRole = Literal[
    "source",
    "intermediate",
    "deliverable",
    "verification",
    "diagnostic",
    "external_action_receipt",
]


@dataclass(frozen=True)
class Representation:
    kind: Literal["value", "workspace_file", "application_document", "cloud_resource"]
    location: str
    format: str = ""
    provider_id: str = ""
    resource_id: str = ""
    revision: str | None = None
    durability: Literal["persistent", "session", "run"] = "run"
    sha256: str | None = None
    size_bytes: int | None = None

    def __post_init__(self):
        if self.kind not in {
            "value",
            "workspace_file",
            "application_document",
            "cloud_resource",
        } or self.durability not in {"persistent", "session", "run"}:
            raise ValueError("Unknown result representation or durability.")
        if not isinstance(self.location, str) or not self.location.strip():
            raise ValueError("A result representation needs a location.")
        if self.revision is not None and not isinstance(self.revision, str):
            raise ValueError("Resource revisions must be strings.")
        if self.kind in {"application_document", "cloud_resource"} and not (
            self.provider_id and self.resource_id
        ):
            raise ValueError(
                "Application resources need explicit provider and resource identity."
            )
        if self.kind == "workspace_file":
            from pathlib import PurePosixPath

            path = PurePosixPath(self.location.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or ":" in self.location:
                raise ValueError("Result files must be relative to their workspace.")
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValueError("A file size cannot be negative.")


@dataclass(frozen=True)
class Provenance:
    run_id: str
    task_id: str
    output_port: str
    input_revisions: tuple[tuple[str, str | None], ...] = ()
    definition_digest: str | None = None
    binding_digest: str | None = None


@dataclass(frozen=True)
class EngineeringResult:
    id: str
    kind: ResultKind
    name: str
    representations: tuple[Representation, ...]
    provenance: Provenance
    # Named export results retain their own IDs, formats and connection targets.
    exports: tuple["EngineeringResult", ...] = ()
    artifact_role: ArtifactRole = "deliverable"

    def __post_init__(self):
        if self.kind not in {
            "text",
            "image",
            "file",
            "structured",
            "cad_model",
            "analysis",
        }:
            raise ValueError("Unknown engineering result kind.")
        if not self.id or not self.name or not self.representations:
            raise ValueError(
                "A result needs an identity and at least one verified representation."
            )
        if self.artifact_role not in {
            "source",
            "intermediate",
            "deliverable",
            "verification",
            "diagnostic",
            "external_action_receipt",
        }:
            raise ValueError("Unknown engineering artifact role.")

    @property
    def persistent(self):
        return any(r.durability == "persistent" for r in self.representations)

    def to_dict(self):
        return {"schema_version": 1, **asdict(self)}


def file_representation(output: dict) -> Representation:
    return Representation(
        "workspace_file",
        output["output_path"],
        output.get("output_format", ""),
        durability="persistent",
        sha256=output.get("sha256"),
        size_bytes=output["output_bytes"],
    )


def file_result(output: dict, provenance: Provenance) -> EngineeringResult:
    return EngineeringResult(
        f"{provenance.run_id}:{provenance.task_id}:{provenance.output_port}",
        "image" if str(output.get("media_type", "")).startswith("image/") else "file",
        output["output_path"],
        (file_representation(output),),
        provenance,
        artifact_role=output.get("artifact_role", "deliverable"),
    )


def _dimensions(stream, mime):
    """Inspect the header only. Never buffer the encoded image for a receipt."""
    stream.seek(0)
    if mime == "image/png":
        raw = stream.read(33)
        if len(raw) == 33 and raw[12:16] == b"IHDR":
            return struct.unpack(">II", raw[16:24])
        raise ValueError("invalid_image_header")

    # The signature has already been checked by image_media_type. A JPEG
    # segment's two-byte length includes itself but excludes its marker.
    stream.seek(2)
    while stream.read(1) == b"\xff":
        code = stream.read(1)
        while code == b"\xff":
            code = stream.read(1)
        if not code or code in (b"\xd9", b"\xda"):
            break
        if code == b"\x01" or 0xD0 <= code[0] <= 0xD8:
            continue
        field = stream.read(2)
        if len(field) != 2:
            break
        count = int.from_bytes(field, "big") - 2
        if count < 0:
            break
        segment = stream.read(count)
        if len(segment) != count:
            break
        if 0xC0 <= code[0] <= 0xCF and code[0] not in (0xC4, 0xC8, 0xCC):
            if count < 6:
                break
            height, width = struct.unpack_from(">HH", segment, 1)
            return width, height
    raise ValueError("invalid_image_header")


def image_media_type(path: str, data: bytes) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    kinds = {
        ".png": ("image/png", data.startswith(b"\x89PNG\r\n\x1a\n")),
        ".jpg": ("image/jpeg", data.startswith(b"\xff\xd8\xff")),
        ".jpeg": ("image/jpeg", data.startswith(b"\xff\xd8\xff")),
        ".gif": ("image/gif", data[:6] in (b"GIF87a", b"GIF89a")),
        ".webp": ("image/webp", data[:4] == b"RIFF" and data[8:12] == b"WEBP"),
    }
    match = kinds.get(suffix)
    if not match or not match[1]:
        raise ValueError(
            "Choose a PNG, JPEG, GIF or WebP image whose contents match its extension."
        )
    return match[0]


@dataclass(frozen=True)
class WorkflowReference:
    path: str
    sha256: str
    text: str = ""
    image_url: str = ""
    file_only: bool = False
    size_bytes: int | None = None
    run_path_id: str = ""
    resolved_sha256: str = ""

    @classmethod
    def from_bytes(
        cls, path: str, data: bytes, *, image: bool, allow_binary: bool = False
    ):
        identity = hashlib.sha256(data).hexdigest()
        if image:
            mime = image_media_type(path, data)
            return cls(
                path,
                identity,
                image_url=f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}",
                size_bytes=len(data),
            )
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError as error:
            if allow_binary and data:
                return cls(path, identity, file_only=True, size_bytes=len(data))
            raise ValueError(
                "This document format cannot be read by this task yet. Choose a UTF-8 text, Markdown, HTML or JSON file."
            ) from error
        if "\x00" in text or not text.strip():
            if allow_binary and data:
                return cls(path, identity, file_only=True, size_bytes=len(data))
            raise ValueError("Choose a non-empty text document.")
        return cls(path, identity, text=text, size_bytes=len(data))


def snapshot_task_files(workspace_dir: str, paths: tuple[str, ...]) -> dict:

    result = {}
    for path in paths:
        target = ConfinedDirectory(workspace_dir).resolve(path)
        if target.is_file():
            result[path] = (target.stat().st_mtime_ns, target.stat().st_size)
    return result


def _file_evidence(workspace_dir, path, *, produced=False, before=None):
    """Hash a single file version and reject changes during verification."""
    files = ConfinedDirectory(workspace_dir)
    target = files.resolve(path, must_exist=True)
    initial = target.stat()
    size = initial.st_size
    if not stat.S_ISREG(initial.st_mode) or (produced and not size):
        raise ValueError("Expected a regular file and nonempty output")
    if before and before.get(path) == (initial.st_mtime_ns, size):
        raise ValueError("The existing file was not updated by this task")

    def unchanged(info):
        return (
            os.path.samestat(initial, info)
            and info.st_size == size
            and info.st_mtime_ns == initial.st_mtime_ns
        )

    digest = hashlib.sha256()
    media = None
    with target.open("rb") as stream:
        if not unchanged(os.fstat(stream.fileno())):
            raise ValueError("The file was replaced before verification")
        if produced and target.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".webp"}:
            media = image_media_type(path, stream.read(16))
            if media in {"image/png", "image/jpeg"} and min(_dimensions(stream, media)) <= 0:
                raise ValueError("Image dimensions must be positive")
            stream.seek(0)
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1024 * 1024))
            if not block:
                raise ValueError("The file ended during verification")
            digest.update(block)
            remaining -= len(block)
        if stream.read(1) or not unchanged(os.fstat(stream.fileno())):
            raise ValueError("The file changed during verification")
    if not unchanged(files.resolve(path, must_exist=True).stat()):
        raise ValueError("The workspace no longer contains the verified file")
    return digest.hexdigest(), size, media


def verify_task_files(
    workspace_dir: str, paths: tuple[str, ...], before: dict | None = None
) -> list[dict]:

    files = []
    for path in paths:
        try:
            digest, size, media_type = _file_evidence(
                workspace_dir, path, produced=True, before=before
            )
            files.append(
                {
                    "output_path": path,
                    "output_bytes": size,
                    "output_format": PurePosixPath(path).suffix.lstrip("."),
                    "sha256": digest,
                    **({"media_type": media_type} if media_type else {}),
                }
            )
        except (OSError, ValueError) as error:
            raise _error(
                "WORKFLOW_OUTPUT_INVALID",
                f"The task did not produce the expected file: {path}.",
                "Inspect the tool results and correct the task or expected filename.",
            ) from error
    return files


def verified_file_dependencies(step, responses, workspace_dir):
    """Pin connected tool files without interpreting binary bytes as model text."""

    records = []
    for source_id, expected_path in step.file_dependencies.items():
        value = responses.get(source_id)
        connected_output = expected_path == {"source": "connected_output"}
        if isinstance(value, EngineeringResult):
            if (
                connected_output
                and source_id
                != f"{value.provenance.task_id}.{value.provenance.output_port}"
            ):
                raise _invalid(
                    f"{step.title}: its file receipt belongs to another connected output."
                )
            representations = [
                rep for rep in value.representations if rep.kind == "workspace_file"
            ]
            if len(representations) != 1:
                raise _invalid(
                    f"{step.title}: its connected file differs from the declared input."
                )
            rep = representations[0]
            location, expected_hash, expected_size = (
                rep.location,
                rep.sha256,
                rep.size_bytes,
            )
        elif isinstance(value, WorkflowReference):
            # Supplied/defaulted input files are pinned by preparation, without
            # pretending that an engineering tool produced those input bytes.
            location, expected_hash, expected_size = (
                value.path,
                value.sha256,
                value.size_bytes,
            )
        else:
            raise _invalid(
                f"{step.title}: its connected file was not supplied or produced."
            )
        if connected_output:
            expected_path = location
        if location != expected_path or expected_size is None:
            raise _invalid(
                f"{step.title}: its connected file differs from the declared input."
            )
        try:
            actual_hash, actual_size, _ = _file_evidence(workspace_dir, expected_path)
        except (OSError, ValueError) as error:
            raise _invalid(
                f"{step.title}: its connected file is unavailable."
            ) from error
        if actual_hash != expected_hash or actual_size != expected_size:
            raise _invalid(
                f"{step.title}: its connected file changed after the previous stage."
            )
        records.append(
            {
                "path": expected_path,
                "sha256": actual_hash,
                "kind": "workspace_file",
                "source_port": source_id,
            }
        )
    return records
