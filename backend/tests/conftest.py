import json
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import db, main, settings, state, summarizer  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """隔离数据库、配置文件、cookies 与内存缓存，避免污染真实工作区。"""
    test_db = tmp_path / "test.db"
    test_cfg = tmp_path / "config.json"
    test_cfg.write_text(
        json.dumps({"jwt_secret": "test-jwt-secret-0123456789abcdef"}),
        encoding="utf-8",
    )
    test_cookie = tmp_path / "cookies.txt"

    monkeypatch.setattr(db, "DB_FILE", test_db)
    monkeypatch.setattr(settings, "CONFIG_FILE", test_cfg)
    monkeypatch.setattr(summarizer, "CONFIG_FILE", test_cfg)
    monkeypatch.setattr(state, "COOKIE_FILE", test_cookie)
    monkeypatch.setattr(main, "COOKIE_FILE", test_cookie)

    db.init_db()
    state.reset_runtime_state()
    yield
