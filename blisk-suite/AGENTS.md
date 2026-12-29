# AGENTS.md —— 智能体操作约定（blisk-suite）

本目录是涡轮叶盘强度/振动仿真套件。**只装 Python 依赖，前端零依赖**。
所有命令都从本文件所在目录（包根）执行。

## 启动顺序

```powershell
python install_deps.py        # 一次性；--check 只检查
python start_viewer.py        # 后台启动前端，打印 URL 后返回
```

然后把用户任务交给对应技能：

```powershell
# 强度
python skills\blisk-strength\scripts\run.py analyze --step samples\turbine_blisk.step `
  --set lc=0.003 --out reports\strength\strength.md --out-docx reports\strength\strength.docx

# 振动（--eo-up/--eo-down 必填）
python skills\blisk-vibration\scripts\run.py analyze --step samples\turbine_blisk.step `
  --set lc=0.003 --eo-up 28 --eo-down 36 --nd-max 4 `
  --out reports\vibration\vibration.md --out-docx reports\vibration\vibration.docx `
  --json reports\vibration\vibration.json
```

- 技能会自动探测 `http://127.0.0.1:8123` 并推数据给前端；不写 `--viewer` 也可以。
- 前端没起时数据落盘到 `blisk-viewer\data\`，不影响求解与报告。
- 报告必须写到 `reports\`（或用户指定路径），**不要**写进 `skills\`。

## 硬约束

1. **不要**执行 `npm install`、`npm run`、`node` 或任何前端构建；`blisk-viewer` 只要浏览器。
2. **不要**安装 `meshio`；`.frd` 由内核自写解析。
3. **不要**移动/删除 `env\ccx\bin\` 与 `skills\_internal\blisk-fe-core\`（两个技能靠相对位置定位）。
4. 输入参数（材料、转速、叶片数、温度、EO）必须来自用户或设计资料；缺省值不能当结论依据。
5. 振动技能缺 `--eo-up/--eo-down` 会直接阻断，不要自行估算。
6. 换机器或首次使用先跑 `run.py selftest --quick`（秒级）。

## 目录职责

| 路径 | 用途 |
|---|---|
| `skills\blisk-strength\SKILL.md` | 静强度技能说明（工况 S1~S6、判据、报告） |
| `skills\blisk-vibration\SKILL.md` | 振动技能说明（模态、坎贝尔、FSM） |
| `skills\_internal\blisk-fe-core\` | 共享 FE 内核（内部，不单独对外） |
| `blisk-viewer\` | 结果前端（标准库 HTTP + WebGL，无 node） |
| `env\ccx\bin\` | CalculiX 2.23（非 pip，随包） |
| `samples\turbine_blisk.step` | 样例几何（32 叶涡轮叶盘） |
| `reports\` / `examples\reports\` | 输出目录 / 样例输出 |

## 排错

| 现象 | 处置 |
|---|---|
| 找不到共享内核 | 保持 `skills\{blisk-strength,_internal\blisk-fe-core}` 相对位置，或设 `BLISK_FE_CORE` |
| 找不到 ccx | 检查 `env\ccx\bin\ccx.exe` 与 DLL，或设 `BLISK_CCX` |
| 前端端口占用 | `python start_viewer.py --port 8124` + 技能加 `--viewer http://127.0.0.1:8124` |
| 报告总是「降级使用」 | 没给温度场（`--temp-bore/--temp-rim`） |
| Word 公式变纯文本 | 本机缺 Office `MML2OMML.XSL`，其余内容正常 |
