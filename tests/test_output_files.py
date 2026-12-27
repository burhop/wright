"""Check receipts for files that are too large to treat as inline input."""

import hashlib
import os
from pathlib import Path
import struct

import pytest

from wright_workflow import WorkflowSourceExecutionError
from wright_workflow.artifacts import snapshot_task_files, verify_task_files


def test_streamed_output_binds_all_bytes(tmp_path, monkeypatch):
    target = tmp_path / "scan.png"
    header = b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 256, 128)
    with target.open("wb") as stream:
        stream.write(header)
        stream.seek(101 * 1024 * 1024)
        stream.write(b"last pixel")
    with target.open("rb") as stream:
        expected = hashlib.file_digest(stream, "sha256").hexdigest()

    original = Path.open

    def bounded(self, *args, **kwargs):
        stream = original(self, *args, **kwargs)
        read = stream.read

        def checked(size=-1):
            assert 0 <= size <= 1024 * 1024
            return read(size)

        stream.read = checked
        return stream

    monkeypatch.setattr(Path, "open", bounded)
    item, = verify_task_files(tmp_path, (target.name,))
    assert item["sha256"] == expected
    assert item["output_bytes"] == target.stat().st_size
    assert item["media_type"] == "image/png"
    prior = snapshot_task_files(tmp_path, (target.name,))
    with pytest.raises(WorkflowSourceExecutionError):
        verify_task_files(tmp_path, (target.name,), prior)


def test_replaced_output_cannot_receive_a_receipt(tmp_path, monkeypatch):
    target = tmp_path / "report.csv"
    target.write_bytes(b"12,13")
    original = Path.open

    def replaced(self, *args, **kwargs):
        stream = original(self, *args, **kwargs)
        close = stream.close

        def swap():
            close()
            alternate = tmp_path / "new.csv"
            with original(alternate, "wb") as replacement:
                replacement.write(b"22,23")
            os.replace(alternate, target)

        stream.close = swap
        return stream

    monkeypatch.setattr(Path, "open", replaced)
    with pytest.raises(WorkflowSourceExecutionError):
        verify_task_files(tmp_path, (target.name,))


@pytest.mark.parametrize("valid", [True, False])
def test_jpeg_segment_bounds(tmp_path, valid):
    target = tmp_path / "view.jpg"
    frame = b"\xff\xc0\x00\x08\x08\x00\x20\x00\x10\x01"
    payload = b"\xff\xd8\xff\xe1\x00\x06abcd" + frame
    target.write_bytes(payload if valid else payload[:-1])
    if valid:
        item, = verify_task_files(tmp_path, (target.name,))
        assert item["media_type"] == "image/jpeg"
    else:
        with pytest.raises(WorkflowSourceExecutionError):
            verify_task_files(tmp_path, (target.name,))
