"""架构铁律测试：镜像 import-linter 合约（pyproject.toml [tool.importlinter]）。

1. 全包可导入：walk_packages 遍历 alphaforge.* 并逐一 import（跳过 gui 资产，gui 非 Python 包）。
2. core 不依赖任何上层 / 副作用层：扫描 ``alphaforge/core/**/*.py`` 源文本，禁止出现
   ``import alphaforge.(kernel|providers|market|options|apps)`` 与 ``import subprocess|requests|socket``。
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from pathlib import Path

import alphaforge

_FORBIDDEN_RE = re.compile(
    r"^\s*(?:import|from)\s+"
    r"(?:alphaforge\.(?:kernel|providers|market|options|apps)\b"
    r"|subprocess\b|requests\b|socket\b)"
)


def _is_gui(name: str) -> bool:
    return ".gui" in name or name.endswith(".gui")


def test_all_packages_import():
    """walk_packages 遍历整个 alphaforge 命名空间并逐模块 import（跳过 gui）。"""
    imported = []
    failures = []
    for modinfo in pkgutil.walk_packages(alphaforge.__path__, alphaforge.__name__ + "."):
        name = modinfo.name
        if _is_gui(name):
            continue
        try:
            importlib.import_module(name)
            imported.append(name)
        except Exception as exc:  # noqa: BLE001
            failures.append((name, f"{type(exc).__name__}: {exc}"))
    assert not failures, f"模块导入失败：{failures}"
    # 包应规模可观（防止 walk 因路径问题空转导致假阳性）。
    assert len(imported) >= 50, f"导入模块数偏少：{len(imported)}"


def test_core_does_not_depend_on_upper_layers():
    """core 源文本不得 import 任何上层包或副作用模块（机械验证）。"""
    core_dir = Path(alphaforge.__file__).resolve().parent / "core"
    py_files = sorted(core_dir.rglob("*.py"))
    assert py_files, "未找到 core 下的 Python 文件"

    violations: list[str] = []
    for path in py_files:
        text = path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            # 跳过注释行（以 # 起始）。
            stripped = line.lstrip()
            if stripped.startswith("#"):
                continue
            if _FORBIDDEN_RE.match(line):
                violations.append(f"{path}:{lineno}: {line.strip()}")

    assert not violations, "core 出现禁止的依赖 / 副作用导入：\n" + "\n".join(violations)
