"""测试会话隔离：所有用例使用独立临时 sqlite，避免与本地运行数据互相污染。

必须在导入 ``app.store`` 之前设置 ``WORKBENCH_DB``；conftest 先于测试模块导入。
"""
from __future__ import annotations

import os
import pathlib
import tempfile

_TMP_DIR = pathlib.Path(tempfile.mkdtemp(prefix="workbench-pytest-"))
os.environ.setdefault("WORKBENCH_DB", str(_TMP_DIR / "workbench-test.sqlite3"))
