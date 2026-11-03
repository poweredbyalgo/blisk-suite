"""定位并装载共享内核 `blisk-fe-core`。

两个上层技能（blisk-strength / blisk-vibration）都靠这里找到内核，
搜索顺序：

1. 环境变量 `BLISK_FE_CORE`（指向 `blisk-fe-core/scripts`）
2. 工作区内同级目录 `../blisk-fe-core/scripts`（本项目的默认布局）
3. 站点包（`pip install -e` 或手工拷入 site-packages 的情况）

找不到时给出可直接照做的处置办法，而不是抛一个裸 ImportError。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)            # .../<skill>/scripts
SKILL_ROOT = os.path.dirname(SCRIPTS)      # .../<skill>
WS_ROOT = os.path.dirname(SKILL_ROOT)      # 工作区根


def find_core() -> str:
    env = os.environ.get("BLISK_FE_CORE")
    cands = []
    if env:
        cands.append(env)
    # 从技能目录的**真实路径**逐级向上搜索，兼容两种布局：
    #   交付包：<suite>/skills/blisk-strength 与 <suite>/skills/_internal/blisk-fe-core
    #   开发：  <工作区>/blisk-strength     与 <工作区>/blisk-fe-core
    # 用 realpath 是为了支持 <用户>/.trae-cn/skills 下的目录联接（junction）。
    p = os.path.realpath(HERE)
    for _ in range(6):
        p = os.path.dirname(p)
        cands += [
            os.path.join(p, "blisk-fe-core", "scripts"),
            os.path.join(p, "_internal", "blisk-fe-core", "scripts"),
            os.path.join(p, "skills", "_internal", "blisk-fe-core", "scripts"),
            os.path.join(p, "vendor", "blisk-fe-core", "scripts"),
        ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "fe_core")):
            return os.path.realpath(c)
    raise RuntimeError(
        "找不到共享内核 blisk-fe-core/scripts。任选一种处置：\n"
        "  1) 保持交付包布局：<suite>/skills/{blisk-strength,_internal/blisk-fe-core}\n"
        "  2) 设置环境变量 BLISK_FE_CORE=<...>/blisk-fe-core/scripts\n"
        "  3) 把 blisk-fe-core/scripts/fe_core 拷进 site-packages\n"
        "已搜索：%s" % "\n          ".join([c for c in cands if c])
    )


CORE_DIR = find_core()
if CORE_DIR not in sys.path:
    sys.path.insert(0, CORE_DIR)

# 内核装载（失败时不在这里中断，留给 run.py 打印可读提示）
CORE_OK = True
try:
    from fe_core import (                      # noqa: F401
        blisk, cyc, deck, docx_card, fix_drawing_ids, geom, mesh, parts, plots,
        results, runner, units, verify, viewer,
    )
    CORE_VERSION = getattr(__import__("fe_core"), "__version__", "?")
except Exception as _e:                        # pragma: no cover
    CORE_OK = False
    CORE_VERSION = None
    CORE_ERROR = repr(_e)


def require_core() -> None:
    if not CORE_OK:
        raise RuntimeError("共享内核装载失败：%s（目录 %s）" % (CORE_ERROR, CORE_DIR))


def ccx_available() -> tuple:
    """返回 (是否可用, 版本或错误说明)。供 run.py / 演示模式判断。"""
    require_core()
    try:
        exe, bindir = runner.find_ccx()
    except Exception as e:
        return False, str(e)
    ver = runner.ccx_version(exe, bindir)
    return True, "ccx %s（%s）" % (ver or "版本未取到", bindir)
