# blisk-viewer · 涡轮叶盘结果工作台（独立前端）

三维 + 图表的**结果展示前端**，与 `blisk-suite` 里的两个技能**完全解耦**：

```
blisk-suite/skills/blisk-{strength,vibration}  ──POST /api/push──▶  blisk-viewer/server.py
        （只算、只搬数据）                                        （只收、只发静态页面）
```

* **前端可独立打开**：先启动 `server.py`，再开 `http://127.0.0.1:8123/`，页面会等待技能推送；
  也可以直接双击 `index.html`（默认连 `http://127.0.0.1:8123`，可用 `?api=http://主机:端口` 改）。
* **技能不含后端**：技能侧只有 `fe_core/viewer.py` 里的一个 `push()`（`urllib` POST，4 s 超时，
  失败静默落盘），不做模板渲染、不做服务。
* **零依赖**：不用 three.js / node / npm，三维是手写 WebGL（单扇区几何 + 每扇区一次
  `drawArrays` 绕 z 轴复制），图表是 Canvas 2D；只要浏览器。

## 1 启动

```powershell
py -3.11 blisk-viewer\server.py --port 8123 --open
```

| 参数 | 说明 |
|---|---|
| `--port` | 端口，缺省 8123（也可用环境变量 `BLISK_VIEWER_PORT`） |
| `--host` | 缺省 `127.0.0.1` |
| `--open` | 启动后自动开浏览器 |

技能侧把数据推进来：

```powershell
py -3.11 skills\blisk-strength\scripts\run.py analyze --step samples\turbine_blisk.step `
    --out ..\reports\strength\strength_turbine_blisk.md --out-docx ..\reports\strength\strength_turbine_blisk.docx `
    --viewer http://127.0.0.1:8123
```

也可用环境变量 `BLISK_VIEWER=http://127.0.0.1:8123`；不写 `--viewer` 就只出报告、不推前端。

## 2 HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/` | 静态页面（`index.html` / `css` / `js`） |
| `GET` | `/api/health` | 存活探测 |
| `GET` | `/api/rev` | **轻量**版本号 + 各工程更新时间，前端 1.6 s 轮询它 |
| `GET` | `/api/state` | 完整累积状态（按工程合并），前端只在 `rev` 变化时拉取 |
| `POST` | `/api/push` | 接收技能推送（唯一写入入口） |

`POST /api/push` 的消息体：

```json
{"ts": "2026-11-03 12:00:00",
 "payload": {"project": "strength|vibration", "kind": "mesh|case|summary|chart", "data": {...}}}
```

`/api/state` 的结构：`{ "<project>": { "mesh":…, "case": {"S1":…}, "summary":…, "chart":…,
"updated": "…", "last_kind": "…" } }`；`case` 按 `data.key` 累积，其余按 `kind` 覆盖。

落盘：每次推送追加写入 `data/state_<project>.json`，服务重启时自动回放
（`--dump-dir` 指向别处时前端仍可读到旧状态，只是路径不同）。

## 3 数据契约（字段以 `fe_core/viewer.py` 为准）

### 3.1 `mesh`

| 字段 | 说明 |
|---|---|
| `nodes` | `[[x,y,z], …]`，**mm**，节点顺序 = frd 节点顺序 |
| `tris` | `[[i,j,k], …]`，外表面三角面片的节点索引 |
| `sectors` / `angle_deg` | 1/N 扇区数与其角跨度（前端据此绕 z 复制） |
| `n_node` / `n_elem` | 体积网格的节点/单元数（仅用于显示） |
| `bounds` | `{r_min,r_max,z_min,z_max}`，mm，用于取景与包围盒 |

### 3.2 `case`（强度，逐工况）

| 字段 | 说明 |
|---|---|
| `key` / `name` / `rpm` | 工况标识、名称、转速 |
| `vm` / `ur` / `umag` | 每节点标量数组（与 `mesh.nodes` 同序；MPa / mm / mm），缺失为 `null` |
| `metrics` | `vm_eval / vm_all / vm_junc / vm_bore / vm_rim / sth_bore_max / ur_tip`（**Pa** / m） |

### 3.3 `summary`（强度）

`{verdict, rows:[{key,name,rpm,vm_eval,vm_junc,sth_bore,ur_tip}], conv:{lc_base,lc,key,vm_base,vm_conv,allow,exceeds}, meta:{…}}`
（`vm_*`/`allow` 为 **Pa**，前端统一按 MPa 显示）。

### 3.4 `chart`（振动）

`{rpm_rated, band:[lo,hi], nd_used, verdict, fsm_limit, branches:[{nd,order,f0,slope,f_rated}],
matrix:[{nd,order,points:{"rpm":Hz}}], excitations:[{eo,source}],
crossings:[{nd,order,f,eo,rpm,in_band,source}], fsm:[{nd,order,eo,f_n,f_exc,fsm,pass}],
meta:{material,sectors,angle_deg,n_node,n_elem}}`

`branches` 的 `slope` 是 `f² = f0² + slope·ω²` 里对 **ω（rad/s）** 的斜率，前端按此画坎贝尔曲线。

## 4 界面

* **中栏三维**：左键旋转、滚轮缩放、右键/`Shift` 拖动平移、双击复位；「轴测/俯视/正视/侧视」预设；
  「扇区」滑块做剖切式显示；「网格线」叠线框；「等值线分层」把云图量化成 12 档（经典 FE 条纹）；
  「平滑着色」切到节点平均法线；**默认不自转**，需要展示时勾选「自转」。`MAX/MIN` 标记与
  「峰值位置」卡片给出极值、半径、z、节点号。
* **左栏**：结论等级、工况列表、场量切换、色标（turbo/jet/viridis/RdBu/灰度）、
  范围（当前自动 / **P1–P99 截断**压掉奇异点 / 全部工况统一以便横向比较）、当前工况指标、模型信息。
* **右栏**：静强度给「各工况评定应力 vs 许用」柱状图与汇总表；振动给坎贝尔图、FSM 条形图、
  FSM 表与共振交点表。坎贝尔图/柱状图支持悬停读数。

## 5 目录

```
blisk-viewer/
├── server.py        标准库 HTTP 服务：静态页 + /api/{health,rev,state,push}（唯一后端，约 170 行）
├── index.html       三栏布局
├── css/app.css      深色工程风样式
├── js/gl.js         WebGL 渲染（扇区复制、云图、线框、光照、轨道相机、峰值投影）
├── js/charts.js     Canvas 2D：坎贝尔图 / FSM 条形图 / 应力柱状图 / 色标
├── js/app.js        轮询、状态合并、三栏联动、峰值标记、悬停提示
└── data/            运行期落盘（state_<project>.json），可随时删除
```

## 6 已知限制

* 前端**只做展示**，不重算、不评定；数值口径以报告为准。
* 三维为外表面网格（frd 表面提取），剖切后看到的是壳体内部，不是实体截面。
* 色标「P99 截断」只影响显示，不改动表格与报告里的真实峰值。
* `data/` 里的累积文件会随工况数增长；换一次算例前可删掉。
