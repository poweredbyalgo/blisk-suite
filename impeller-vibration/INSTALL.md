# 离心叶轮振动计算 skill —— 安装说明

发给同事：解压后把 `impeller-vibration` 整个文件夹放到 WorkBuddy 的 skills 目录即可，无需改代码、无外部服务。

---

## 一、安装（3 步）

**1. 放目录**

把 `impeller-vibration` 文件夹复制到：

```
C:\Users\<你的用户名>\.workbuddy\skills\impeller-vibration
```

即 `.workbuddy\skills\` 下直接出现 `impeller-vibration\SKILL.md`。若没有 `skills` 目录就自己建一个。

**2. 装依赖**

```bash
pip install numpy pymupdf olefile python-docx lxml matplotlib
```

或 `pip install -r requirements.txt`（在本文件夹内执行）。

- 只想跑计算 + markdown 报告：装 `numpy` 就够
- 要解析工程图 PDF：加 `pymupdf`
- 要读 `.prt` 模型：加 `olefile`
- 要出 Word 报告：加 `python-docx lxml matplotlib`

**3. 重启 WorkBuddy**，在对话里说「做离心叶轮振动分析」或直接 `@skill:impeller-vibration` 即可触发。

---

## 二、装完自检（强烈建议先跑）

```bash
cd C:\Users\<你的用户名>\.workbuddy\skills\impeller-vibration
python scripts\run.py selftest
```

必须看到最后一行 `自检结果：全部通过`（28 项 / 6 组）。基准值对得上就说明数值环境正常：

| 项目 | 基准值（默认 14 叶） |
|---|---|
| 单叶片一阶频率 | 632.009 Hz |
| 整盘主模态 | ND0 第 5 阶 3034 Hz |
| 最小共振裕度 | 5.14 % |
| 模态总数 | 40（8 节径 × 5 阶） |

自检不通过时，99% 是 numpy/PyMuPDF 版本问题，见第四节。

---

## 三、试跑

```bash
# 默认参数 → markdown 报告
python scripts\run.py analyze --out 报告.md

# 默认参数 → Word 报告（含 3 张插图）
python scripts\run.py analyze --out-docx 报告.docx

# 从工程图 PDF 解析参数再算（示例图纸已自带）
python scripts\run.py parse assets\sample_drawings\YLT-260-01-00.pdf
python scripts\run.py analyze --pdf assets\sample_drawings\YLT-260-01-00.pdf --out 报告.md

# 读 NX 模型拿盘体尺寸（本机装了 NX 才行，没装会自动跳过）
python scripts\run.py analyze --prt 某叶轮.prt --params 补充参数.json --out 报告.md
```

`--prt` 只能拿到盘体尺寸（外缘、轴向、轴孔），叶片侧参数（叶片数、叶高、安装角、转速）必须用 `--params` 补，否则会因「叶根半径 ≥ 叶尖半径」被输入校验拦下。

---

## 四、常见问题

**selftest 报 numpy 相关的错**
numpy 版本跨度过大（例如 1.20 或 2.5 的极新版本混搭旧 matplotlib）。干净环境重装：

```bash
pip install "numpy>=1.24" "matplotlib>=3.7" --force-reinstall
```

**PyMuPDF 装成 2.x 后启动很慢 / 拉进 onnxruntime**
2.x 拖重型依赖，退回 1.x：

```bash
pip uninstall -y pymupdf
pip install "pymupdf>=1.24.11,<2.0"
```

**Word 报告里公式变成纯文本**
机器没装 Office（缺 `MML2OMML.XSL`）。不影响其余内容，公式会降级为可读文本；装 Office 后自动恢复 OMML 公式。

**Word 报告插图中文变方块**
matplotlib 找不到中文字体。报告生成不受影响，但图里中文会缺字 —— 装个宋体/微软雅黑即可（Windows 一般自带）。

**读 .prt 报「缺少 olefile」**
`pip install olefile`。若仍失败，说明该 prt 内嵌的是二进制 Parasolid（多数情况如此），需在本机装 NX 让 skill 调 NX 直读，或手工在 NX 里导 `.x_t`。

**图纸解析返回 `ok=False`**
PDF 是扫描件（无文本层）。本 skill 不做 OCR，需要先转成带文本层的 PDF，或手工填参数。

---

## 五、内容清单

```
impeller-vibration/
├── SKILL.md                  # 技能主文档（触发条件、工作流、参数口径、变更记录）
├── INSTALL.md                # 本文件
├── requirements.txt          # 依赖
├── references/params.md      # 30 项参数清单 / 默认值 / 缺省比例 / 材料库
├── scripts/
│   ├── run.py                # CLI：preset / parse / analyze / selftest
│   ├── omml_lib.py           # MathML → OMML（Word 公式）
│   ├── fix_drawing_ids.py    # 图片 docPr id 重排（备用）
│   └── impeller_agent/       # 计算内核（几何 / 有限元 / 验证 / 报告 / 插图 / prt 桥）
└── assets/
    ├── 文档模板.docx          # Word 报告样式卡片
    ├── nx/extract_geom.py    # NX journal 模板
    └── sample_drawings/      # 示例工程图 2 份
```

全部为确定性代码，不调商业有限元软件，不联网、不读注册表、不写系统目录。运行产物默认落在你当前工作目录；仅 `--prt` 走 NX 桥时会在系统临时目录放一份 prt 副本（NX 的 Python 2.7 对中文路径不稳，必须用纯 ASCII 路径），跑完即弃。
