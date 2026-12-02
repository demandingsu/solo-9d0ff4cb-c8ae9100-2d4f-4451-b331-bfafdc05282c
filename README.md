# 画展联排打孔规划（Flask + Docker Compose）

两档画展共用一面墙。开展前一次性打好两档要用的孔：给定墙宽、最多 16 个可挂点及
哪些位置已有孔，逐档录入至多 4 幅画的宽度（可指定某幅画的挂点），系统联排后输出
两档各自的挂画位置与一张合并打孔单，目标是**新增孔最少，同一位置只打一次**。

## 规则建模

- 墙面为区间 `[0, 墙宽]`，挂点是墙上的离散可打孔位置。
- 画框以挂点为中心：宽 `w` 的画挂在位置 `x` 时占据 `[x-w/2, x+w/2]`。
- 同一档内画从左到右排列，画框不得越过墙边界、不得互相重叠（贴边允许）。
- 两档画展不同期开展，跨档画框允许重叠；优化只针对挂点（孔）的复用。
- 目标函数：两档实际使用挂点的并集中，落在“无孔挂点”上的数量最小。
  平局时再按使用挂点总数、挂点位掩码取稳定最小值。
- 改动某幅画的指定挂点后整页重新联排；排不出合法方案时页面提示原因，
  并从当前记录中撤掉上一次的施工结果（不展示任何旧打孔单）。

## 刷新恢复与同源记录（本次修复重点）

旧实现把整份表单回显 `echo` 和打孔单 `plan` 都放进签名 Cookie，且 GET 时
`session.pop("echo")`：第一次刷新后表单快照即被移除，第二次刷新就出现
“墙宽/挂点/画宽清空、打孔单还在”；满配 16 挂点、每档 4 幅画再加较长展名时，
Cookie 还会超过浏览器约 4KB 上限，新 Cookie 被静默丢弃，重开后换回旧单。

现在的模型（`app/state.py` + `app/app.py`）：

- 浏览器 Cookie 会话里**只保存一个随机 `rid`**（约 30 字节，与展名长度、
  数据量无关），Flash 消息在当次渲染后即被消费，Cookie 始终很小。
- 每次提交都在服务端 `RecordStore` 写**同一条记录**（`records/<rid>.json`，
  临时文件 + `os.replace` 原子落盘）：
  - `view`：可直接回填 16 个挂点槽位与 2×4 画行的表单视图，**原样保留用户
    输入的展名/数字与每幅画的手选挂点序号**；
  - `plan`：**同一次提交**算出的打孔单结果；校验/无解时为 `null` 并带 `error`，
    但刚提交的表单仍保留，便于修改重试。
- 普通 `GET /` 按 `rid` 取回整条记录渲染：表单与打孔单永远来自同一次联排；
  同一浏览器反复打开/刷新（哪怕连续多次）都能接着编辑上次提交的表单。
- 回填时手选挂点与“不指定（自动选点）”严格区分：服务端按保存的紧凑挂点序号
  直接渲染 `<option selected>`，`app.js` 重建下拉时保留该选择；结果表与
  SVG 中用「原来手选 / 系统选点」标记每幅画的指定方式。
- `GET /?clear=1`（页面上的「清空表单」）删除记录并清掉会话 `rid`，当场收起
  旧单并提示，之后刷新也不会恢复。
- 升级兼容旧版 Cookie 会话：
  - 旧会话同时有 `echo` 与 `plan` → 迁移成新记录，表单与打孔单一起恢复；
  - 旧会话只剩 `plan`（旧版第一次刷新后的状态）→ 撤下旧单，黄色提示
    「请重新录入表单后再联排」，再次打开为干净空表单。
- 状态目录由 `GALLERY_STATE_DIR` 配置，默认 `/tmp/gallery-layout-state`；
  Docker Compose 中设为 `/app/state` 并挂命名卷 `gallery-state`。两个
  gunicorn worker 同容器共享文件系统，任意 worker 都能读到记录。

## 算法

`app/optimizer.py`

1. 对每档画展用 DFS 枚举所有合法排布（挂点下标严格递增，天然保证从左到右；
   逐幅检查边界与同档相邻画的重叠，指定挂点作为强制约束）。
2. 同一种挂点集合只保留一种排布（目标只与挂点集合有关）。
3. 两档排布做笛卡尔积，用位掩码求并集，统计新增孔数并取全局最优。
4. 16 个挂点、每档 4 幅画的上限下，实测最大规模求解约 30–75 ms。
5. 结果中每幅画带 `manual` 标记，供页面区分手选与系统选点。

## 目录结构

```
app/
  optimizer.py          # 纯算法（无 Web 依赖），含 PlanError
  state.py              # 基于 JSON 文件的浏览器联排记录存储（两 worker 共享）
  app.py                # Flask 应用、表单解析、rid 会话、恢复/清空/旧会话迁移
  templates/index.html  # 录入表单 + 结果表 + 打孔单 + SVG 示意图
  static/style.css
  static/app.js         # 按已填挂点动态重建“指定挂点”下拉框并保留手选
tests/
  test_optimizer.py     # 约束/指定挂点/300 组随机对拍（独立暴力枚举）
  test_web.py           # Flask 端到端：恢复、长名满配、手选区分、清空、无解、迁移
Dockerfile
docker-compose.yml      # 2 个 gunicorn worker + 状态卷
requirements.txt
```

## 启动方式

### Docker Compose（推荐交付方式）

```bash
docker compose up --build
# 浏览器打开 http://localhost:8000
```

`Dockerfile` 的启动命令固定为两个 Web 工作进程：

```
gunicorn --bind 0.0.0.0:8000 --workers 2 --timeout 60 app.app:create_app()
```

### 本地直接运行（无 Docker 时）

```bash
pip install -r requirements.txt
GALLERY_STATE_DIR=/tmp/gallery-layout-state \
  gunicorn --bind 0.0.0.0:8000 --workers 2 --timeout 60 "app.app:create_app()"
# 开发热更新也可用：flask --app app.app run --debug
```

页面上点「填入示例数据」可快速体验：墙宽 400、6 个挂点（2 个已有孔）、
两档各 3 幅画，其中次展第 2 幅强制挂在 4 号挂点（x=210，已有孔）。

## 实测结果（本次修复后）

- `pytest tests/ -q` → **23 passed**（算法 7 + Web 端到端 16）。
  - 算法测试包含 300 组随机实例，与独立编写的暴力枚举器逐例对拍，最优新增孔数一致。
  - Web 测试新增覆盖：连续三次 GET 表单+同记录打孔单不丢、16 挂点+每档 4 幅+
    800+ 字展名两次刷新原样恢复且 Cookie < 4093 字节、手选/自动下拉回填与结果标记、
    两个浏览器记录隔离、`/?clear=1` 清空后刷新不恢复、无解提交撤单且刷新不回旧单、
    失败表单保留、旧会话 `echo+plan` 迁移、旧会话仅 `plan` 撤单提示、记录存储与
    路径穿越防护。
- 以 Dockerfile 中**完全相同的 gunicorn 命令、`--workers 2`** 实启动（日志确认
  两个 worker 进程），用真实 HTTP + Cookie 罐跑 22 项端到端核验全部通过：
  满配长名 POST 后两次 GET 数据/记录 id 一致、Cookie 仅约 80 字节；清空链路；
  无解后撤单且 GET 不回旧单；用 Compose 中的 `SECRET_KEY=change-me-in-production`
  签名的旧版 Cookie 完成两种迁移；静态资源 200。
- 用 jsdom 加载服务端真实下发的页面并执行 `app.js`，18 项 DOM 行为检查全部通过
  （手选 `selected`/`pinState`、自动行、16 序号、动态重建与改选同步、无 JS 时
  服务端直出 `selected`）。
- 用真实 Chromium（Playwright，headless）在同一浏览器上下文走完整用户流程，
  **33 项断言全部通过、浏览器无控制台错误**，并留存全页截图
  （`/tmp/shots/01..08-*.png`）：满配长名联排结果、两次打开恢复、清空页、
  无解双提示页、失败后重开、旧会话迁移、仅打孔单提示页。
- 性能（16 挂点、两档各 4 幅）：普通场景约 75 ms，含指定挂点约 29 ms。

## 未完成项 / 已知边界

- 本沙箱没有 Docker CLI / 守护进程（`docker` 不存在、无 `/var/run/docker.sock`、
  无 root），因此 `docker compose up --build` 未在本机实跑；已做 YAML/指令
  静态校验，并用 Dockerfile 中逐字相同的 gunicorn 两 worker 命令完成了全部
  实测。在有 Docker 的环境执行一次 `docker compose up --build` 即可最终确认
  （命名卷 `gallery-state` 会持久化联排记录）。
- 状态存储为容器内文件 + 命名卷（单容器两 worker 共享）；若将来横向扩成多容器，
  需要换成 Redis/SQLite 等共享存储，`RecordStore` 接口已隔离这一层。
- 挂点是离散候选点（符合题意“可挂点”），算法不会在候选点之外自行发明打孔位置。
- 会话 rid 用服务端签名 Cookie 承载，`SECRET_KEY` 请在生产经环境变量覆盖
  （Compose 里的 `change-me-in-production` 仅为交付默认值）。
- 单位与画宽/墙宽保持一致即可（页面默认按厘米表述），系统不做单位换算。
