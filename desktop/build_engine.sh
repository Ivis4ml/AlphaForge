#!/usr/bin/env bash
# 用 PyInstaller 把 AlphaForge 引擎打成不依赖系统 Python 的二进制（onedir）。
# 产物：desktop/engine-dist/alphaforge-engine/alphaforge-engine
# 内置：Python 运行时 + numpy/pandas/scipy/pyarrow + alphaforge 全包 + apps/gui 静态资源 + configs/default.toml。
# 运行产物（runs/ 与 .cache/）写到 ~/AlphaForge（可由 ALPHAFORGE_HOME 覆盖），不入二进制。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
PY="${ALPHAFORGE_PYTHON:-$(command -v python3)}"

echo "解释器：$PY"
"$PY" -c "import numpy,pandas,scipy,pyarrow" || { echo "该解释器缺少引擎依赖（numpy/pandas/scipy/pyarrow）"; exit 1; }
"$PY" -m pip install --quiet --upgrade pyinstaller

cd "$ROOT"   # 让 PyInstaller 能 import 到 alphaforge 包

# 排除引擎用不到的重型库（base 环境可能装有 torch 等，会被传递引入，造成膨胀与慢启动）。
EXCLUDES=(
  torch torchvision torchaudio tensorflow tensorboard keras
  matplotlib sklearn scikit-learn sympy numba llvmlite
  IPython ipykernel jupyter notebook nbconvert nbformat
  PyQt5 PyQt6 PySide2 PySide6 tkinter cv2 transformers
)
EXCLUDE_ARGS=()
for m in "${EXCLUDES[@]}"; do EXCLUDE_ARGS+=(--exclude-module "$m"); done

SEP=":"   # macOS / Linux 的 add-data 分隔符

"$PY" -m PyInstaller \
  --noconfirm --clean \
  --name alphaforge-engine \
  --distpath "$HERE/engine-dist" \
  --workpath "$HERE/.engine-build" \
  --specpath "$HERE" \
  --collect-all scipy \
  --collect-all numpy \
  --collect-all pandas \
  --collect-all pyarrow \
  --collect-submodules alphaforge \
  --hidden-import alphaforge \
  --add-data "$ROOT/configs/default.toml${SEP}configs" \
  --add-data "$ROOT/alphaforge/apps/gui${SEP}alphaforge/apps/gui" \
  --add-data "$ROOT/alphaforge/kernel/skills/first_party${SEP}alphaforge/kernel/skills/first_party" \
  "${EXCLUDE_ARGS[@]}" \
  "$HERE/engine_entry.py"

echo "完成。二进制：$HERE/engine-dist/alphaforge-engine/alphaforge-engine"
echo "自检：ALPHAFORGE_PORT=8790 \"$HERE/engine-dist/alphaforge-engine/alphaforge-engine\" & 然后 curl 127.0.0.1:8790/api/health"
