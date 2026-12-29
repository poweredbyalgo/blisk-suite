# reports —— 分析报告输出目录

从**包根目录**运行技能，报告建议写到这里（不要写进 `skills\` 或 `blisk-viewer\`）：

```
reports\
├── strength\        # 强度报告 md/docx + figs\
├── vibration\       # 振动报告 md/docx/json + figs\
└── _work\           # 求解中间文件（可随时删除）
```

示例：

```powershell
python skills\blisk-strength\scripts\run.py analyze --step samples\turbine_blisk.step `
  --set lc=0.003 --out reports\strength\strength.md `
  --out-docx reports\strength\strength.docx
```

- `_work\` 里是 `.inp/.frd/.dat` 等中间文件，交付/归档时不用带上。
- 开发工作区若把报告放在包外（`..\reports\`），把上面的 `reports\` 换成 `..\reports\` 即可。
- 本目录只放说明；运行后产生的报告与 `_work\` 都在本地，重新打包时会被排除。
