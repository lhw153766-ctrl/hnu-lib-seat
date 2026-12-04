# HNU-Seat · 湖南大学图书馆自动抢座

> 目标系统：`chaxin.hnu.edu.cn`（超星移动端 H5 座位预约，即微信小程序里那套）
> 平台：Windows 10 / 11 + Python 3.9+
> 效果：每天 21:59 自动就位，22:00:00 整点并发提交预约请求，抢次日座位

---

## 它能做什么

```
每天 22:00 整，图书馆放出「次日」座位（预约窗口 22:00–23:45）
        ↓
本工具 21:59 预热（拉座位列表 / 时段刻度），22:00:00.000 开始密集提交
        ↓
抢到后图书馆系统里出现一条预约记录
        ↓
⚠️ 必须在签到窗口内到馆扫码签到，否则记违约
```

不破解密码：会话来自**你自己电脑上微信小程序的登录态**（等于你本人在操作）。

---

## 快速开始

```powershell
# 1. 依赖（只装 requests；cryptography 可选）
python -m pip install -r requirements.txt

# 2. 抓会话（详见下方「会话」一节）
python get_session.py

# 3. 自检
python hnu_seat.py status

# 4. 装每日定时任务（21:59 触发）
.\安装定时任务.ps1
```

---

## 会话（唯一需要人工的一步）

`chaxin.hnu.edu.cn` 的登录态只能在微信小程序里建立，本工具从微信内置 Chromium 的
Cookie 库读出来（Chrome `v10` 格式：DPAPI 主密钥 + AES-256-GCM）。

```powershell
python get_session.py
```

它会自动：

1. 定位 `%APPDATA%\Tencent\xwechat\radium\web\Local State`，取 `os_crypt.encrypted_key`
2. `CryptUnprotectData` 解出 AES-256 主密钥
3. 解 `Network\Cookies` 里 `chaxin.hnu.edu.cn` 的加密值（去掉 Chrome 130+ 的 32 字节域名哈希前缀）
4. 校验是否拿到会话级 Cookie `ASP.NET_SessionId`（缺了会明确提示，不会只丢个 JSON 解析错误）
5. 打一次 `SeatAreaHandler.ashx` 验证；**只有验证通过才写 `session.json`**

### 抓取策略：先共享读，失败才强杀

脚本内置两级策略：

```
[A] 共享读（sharedcopy：CreateFileW + FILE_SHARE_READ|WRITE|DELETE）
      微信开着也能读，会话级 Cookie 还在 → 直接成功
        ↓ 若目标库被 Chromium 排它锁住
[B] 等文件释放 / 提示你用 Stop-Process 强杀后再跑
```

两处硬细节：

- 合并时按「主文件与 `Cookies-wal` 的较新时间」排序，SQLite 开 WAL 后主文件 mtime 可能几天不变
- 复制会连带 `-wal` / `-journal`，并清理残留的 `-shm`（陈旧 WAL 重放进新库会 malformed）

**最省事的正确姿势（不用退微信）：**

```
微信打开小程序 → 进入「座位预约」页，停在那
        ↓
保持微信开着，直接运行： python get_session.py
```

如果提示 `有 N 个 Cookie 库被微信独占`，就强杀后立刻跑（1 秒内）：

```powershell
Stop-Process -Name Weixin,WeChat -Force
python get_session.py
```

### ⚠️ 关键细节：`ASP.NET_SessionId` 是会话级 Cookie

`has_expires = 0`，**微信正常退出（托盘右键 → 退出微信）时会被清空**，只剩持久化 Cookie
（`cookie_come_app` / `cookie_come_sno` / `cookie_unit_name` …）。这时脚本会明确告诉你：

```
[×] 缺少会话级 Cookie `ASP.NET_SessionId`
    它没有过期时间（has_expires=0），微信退出时会被清空。
```

**所以不要用托盘正常退出微信**，要么共享读，要么强杀。

### 抓取失败时的诊断

`verify()` 不再直接 `.json()` 硬转，而是先看 HTTP 层，非 200 / 302 / 非 JSON / 网络异常
分别给不同提示，并打印状态码、最终 URL、`Location`、`Content-Type` 和响应体前 200 字符：

| 现象 | 脚本提示的方向 |
|---|---|
| 302 跳转 | 会话失效被踢，重进「座位预约」页 |
| 空响应 | VPN/代理拦截或校园网未认证 |
| 返回 HTML | 被网关登录页拦截，或接口地址变了 |
| `ConnectionError` | 网络不通，先浏览器试 `chaxin.hnu.edu.cn` |

不完整的 Cookie 会写到 `session.invalid.json`（不进版本库），方便排查，**不会污染 `session.json`**。

### 会话有效期

**约 60 分钟无请求就失效**。实测：间隔 61 分钟仍可用，85 分钟已失效。
所以一次抓取大概够一晚，**每天 21:59 前重抓一次最稳**。

---

## 命令

```powershell
python get_session.py                 # 抓/刷新登录状态
python hnu_seat.py status             # 会话 + 黑名单 + 我的预约
python hnu_seat.py seats --addr hnu_lib1_3F2
python hnu_seat.py book  --addr hnu_lib1_3F1 --date tomorrow --start 480 --end 1350
python hnu_seat.py book  --addr hnu_lib1_3F2 --seats 075,077,076   # 按优先级指定座位
python hnu_seat.py now                # 立刻按 config.json 抢
python hnu_seat.py cancel --id 1234567 --name "1-3F1-119"
python autopilot.py --preheat-only    # 只预热，验证配置
python autopilot.py --once            # 等下一个开抢时刻（计划任务调这个）
python autopilot.py --daily           # 常驻，天天自动
```

---

## 配置 `config.json`

```json
{
  "targets": [
    {"addr": "hnu_lib1_3F2", "start": 0, "end": 0, "seats": ["075", "077", "076"]},
    {"addr": "hnu_lib1_3F1", "start": 480, "end": 1350}
  ],
  "date": "tomorrow",
  "fire_at": "22:00:00",
  "preheat_seconds": 5,
  "concurrency": 8
}
```

| 字段 | 说明 |
|---|---|
| `addr` | 房间代码，见下表 |
| `start` / `end` | **从 00:00 起的分钟数**：06:30=390，08:00=480，22:30=1350；写 `0` = 用房间开放时段 |
| `seats` | 只想坐固定座位时填三位座位号；**数组顺序就是优先级**，逐个尝试 |
| `date` | `today` 或 `tomorrow` |
| `fire_at` | 开抢时刻，保持 `22:00:00` |
| `concurrency` | 并发数，建议 ≤ 12 |

### 房间代码

| 代码 | 名称 | 座位数 | 开放时段 |
|---|---|---|---|
| `hnu_lib1_3F2` | 赫曦研修空间（3F） | 95 | 06:30–22:30 |
| `hnu_lib1_3F1` | 三楼中文社科文献借阅室 | 116 | 08:00–22:30 |
| `hnu_lib1_4F1` | 四楼中文自科（一） | 144 | 08:00–22:30 |
| `hnu_lib1_5F1` | 五楼中文自科（二） | 428 | 08:00–22:30 |
| `hnu_lib1_6F1` | 六楼中文自科（三） | 388 | 08:00–22:30 |
| `hnu_lib1_7F1` | 七楼中文自科（四） | 314 | 08:00–22:30 |
| `hnu_lib1_8F1` | 八楼自习室 | 352 | 06:30–22:30 |

---

## 业务规则（实测）

| 项 | 值 |
|---|---|
| 当日预约窗口 | `00:00 – 21:30` |
| **次日预约窗口** | **`22:00 – 23:45`** ← 抢座时刻 |
| 时段刻度 | 06:30=390 … 22:30=1350，步长 `BookTimeScale=120` |
| 一人一约 | 已有预约再订 → `您已预约该时段` |
| 签到窗口 | 开始前 15 分钟 ~ 开始后 15 分钟，需到馆扫码 |
| 违约 | 不去也不取消 → 记违约，累计进黑名单 |

⚠️ **`SeatStatus` 不可信**：`getMapPointInit` 返回的座位状态恒为 `2`（连刚约到手的也显示 2），
无法用来判断余量。唯一可信信号是**直接提交预约的返回**。

---

## 接口（逆向所得，供参考）

| Handler | data_type | 作用 |
|---|---|---|
| `SeatAreaHandler.ashx` | `list` | 分馆 + 预约窗口 |
| `SeatAddressHandler.ashx` | `show_list` | 区域列表（含 mapId、座位数） |
| `SeatInfoHandler.ashx` | `getMapPointInit` | 座位点位 |
| `SeatDateHandler.ashx` | `getSeatInit` | 时段刻度 |
| `SeatDateHandler.ashx` | `getCode` | 32 位十六进制挑战码 |
| `SeatDateHandler.ashx` | `seatDate` | **预约主接口** |
| `SeatDateHandler.ashx` | `cancel_seat_date` | 取消预约 |
| `SeatRecordHandler.ashx` | `current_seat_date_list` | 我的预约 |
| `SeatCheckHandler.ashx` | `checkBlackAndStopBook` | 黑名单检查 |

预约主接口参数：

```
code       = jsencrypt(挑战码)      # DES-ECB(key='TBAIHN58') + 大写Hex
seatno     = 座位码，如 HNU13F3075
seatname   = 同上
seatdate   = "today" | "tomorrow"
datetime   = "开始分钟,结束分钟"
```

`jsencrypt` 是站点 `base3jm.js` 里的函数，本项目用 `signer_node.js` 在 Node 里原样加载它
（无 Node 时降级为明文码，实测服务端接受）。

---

## 实测结论

- 签名、并发、对时、会话全链路可用，已实测成功预约
- **赫曦研修空间（3F2）竞争极激烈**：实测 22:00 开放后不到 1 秒，整间房 95 个座位全部「已被预约」
- 3F1 / 5F1 / 8F1 座位多、竞争小，随手就能约到
- 想稳拿座位，建议配「目标房间 → 兜底房间」两级 targets

---

## 免责与边界

仅供学习 HTTP 接口、加密与自动化；请遵守图书馆预约规则，**不要开大并发**（`concurrency` ≤ 12），
抢到必须到馆签到，别把账号打进黑名单。因使用产生的违约、封禁等后果由使用者自负。

`lib/base3jm.js` 是站点自己的前端加密库，为让签名与站点一致而保留；它不属于本项目版权。

---

## 文件结构

```
hnu_seat.py          核心（会话/签名/查询/预约/取消/抢座引擎）
autopilot.py         定时抢座（计划任务入口，支持 --once / --daily / --preheat-only）
get_session.py       从微信 Cookie 库提取会话
aesgcm_pure.py       纯 Python AES-256-GCM（无 cryptography 时自动启用）
sharedcopy.py        共享读被 Chromium 独占的文件（含 -wal/-journal 处理）
signer_node.js       调用站点 jsencrypt 生成签名
lib/base3jm.js       站点加密库（勿删）
config.json          目标房间/时段/座位优先级/并发
安装定时任务.ps1      一键装/卸 Windows 计划任务
新手教程.md / docs/新手教程.docx
tests/               自检脚本（python tests/run_all.py）
```

---

## 开发者

```powershell
python tests/run_all.py     # 跑全部自检，任一失败则退出码非 0
```

| 脚本 | 覆盖 |
|---|---|
| `tests/selftest_sharedcopy.py` | 共享读、`ReadFile` 错误必须抛出、`-wal/-journal` 拷贝、`-shm` 清理、空文件视为失败 |
| `tests/selftest_merge.py` | 跨库优先级、同库 `last_access_utc`、老 schema、A/B 混合顺序、前导点域归并 |
| `tests/selftest_get_session.py` | `verify()` 八个分支（正常/业务拒绝/空响应/HTML/302/500/网络/缺 requests） |
| `tests/selftest_main.py` | `main()` 五种结局的返回码与落盘行为（全部用 tempfile，不碰真实 `session.json`） |
