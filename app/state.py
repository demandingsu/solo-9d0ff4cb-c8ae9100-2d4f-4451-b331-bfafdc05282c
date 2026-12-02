"""浏览器联排记录的服务端文件存储。

旧版把整份表单回显与打孔单结果都塞进签名 Cookie：第二次 GET 时回显被
``session.pop`` 掉就会出现“表单清空、打孔单还在”；满配 16 挂点、每档
4 幅画再加上较长展名时，Cookie 还可能超过浏览器约 4KB 的上限，新 Cookie
被浏览器静默丢弃，重开后换回旧单。

现在 Cookie 里只保存一个随机 ``rid``，表单视图与**同一次**联排的结果作为
一条记录写到状态目录下的独立 JSON 文件。Docker Compose 的两个 gunicorn
worker 同处一个容器、共享同一文件系统，因此任意 worker 都能读到该记录；
每条记录用“临时文件 + os.replace”原子落盘，避免并发写坏。
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = Path(
    os.environ.get("GALLERY_STATE_DIR")
    or (Path(tempfile.gettempdir()) / "gallery-layout-state")
)

_RID_ALPHABET = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


class RecordStore:
    """按 rid 存取联排记录（每个浏览器当前一条）。"""

    def __init__(self, state_dir: str | os.PathLike[str] | None = None) -> None:
        self.dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR
        self.records_dir = self.dir / "records"
        self._write_lock = threading.Lock()
        self.records_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def new_id() -> str:
        return secrets.token_urlsafe(18)

    def _path(self, rid: str) -> Path:
        # rid 由本服务生成（token_urlsafe），这里再防御一次路径穿越。
        if not rid or any(ch not in _RID_ALPHABET for ch in rid) or rid in {".", ".."}:
            raise ValueError(f"非法记录 id: {rid!r}")
        return self.records_dir / f"{rid}.json"

    def save(self, record: dict[str, Any]) -> dict[str, Any]:
        rid = record["id"]
        target = self._path(rid)
        tmp = target.with_name(f".{rid}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
        payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._write_lock:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, target)
        return record

    def load(self, rid: str | None) -> dict[str, Any] | None:
        if not rid:
            return None
        try:
            path = self._path(rid)
        except ValueError:
            return None
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def delete(self, rid: str | None) -> None:
        if not rid:
            return
        try:
            path = self._path(rid)
        except ValueError:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass
