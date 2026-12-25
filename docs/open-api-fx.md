# 汇率接口对接文档（内网）

本文档给需要从 PC Reselling Manager（下称 PCR）读取**日元 → 人民币汇率**的内网系统使用。
接口只读、无副作用，返回 PCR 定时抓取到的最新一条中国银行牌价。

---

## 1. 接入前准备

| 事项 | 说明 |
| --- | --- |
| 网络 | 调用方与 PCR 主机在同一内网（或可路由的网段）即可，**不需要也不建议走公网** |
| 地址 | `http://<PCR主机内网IP>:9910`（端口以 PCR 的 `conf.ini` → `[server] port` 为准，默认 9910） |
| 协议 | HTTP（内网明文）。PCR 本身不提供 HTTPS |
| 密钥 | 向 PCR 管理员申请，**一个调用方系统一把**，见第 2 节 |
| 防火墙 | PCR 主机需放行入站 9910。管理员以管理员身份运行一次 `open_firewall.bat` 即可 |

**连通性自检**（不需要密钥，不访问数据库）：

```bash
curl http://<PCR主机内网IP>:9910/api/health
# {"ok":true}
```

这一步超时、且 PCR 控制台里没有任何日志，基本就是 PCR 主机的 Windows 防火墙没放行 9910。

> 地址请直接用 9910（后端端口）。开发环境下的 9911 是前端开发服务器，它虽然也会把 `/api`
> 转发到后端，但开发服务器随时可能关掉，不适合作为系统间对接的地址。

---

## 2. 申请密钥

由 PCR 管理员在网页上操作：**汇率 → 外部接口** 标签页 → 「新增系统」，填写调用方系统名称
（例如「报价系统」），生成一把 UUID 格式的密钥，复制给调用方。

- 每个系统单独一把，PCR 按密钥分别统计「今日调用 / 累计调用 / 最后调用时间」。
- 管理员可以随时**停用**（立刻 401，统计保留）、**重置**（换新密钥，旧的立刻失效）或**删除**。
- 密钥不会过期，不需要定期刷新。

---

## 3. 接口说明

### 3.1 获取最新汇率

```
GET /api/v1/open/fx/latest
```

**鉴权**（二选一）：

| 方式 | 写法 | 建议 |
| --- | --- | --- |
| 请求头 | `X-API-Key: <密钥>` | **推荐** |
| 查询参数 | `?key=<密钥>` | 仅用于只能填一个网址的场合（如表格软件的「从网页导入」）。密钥会出现在访问日志和浏览器历史里 |

没有其他参数。

**请求示例**：

```bash
curl -H "X-API-Key: 3f2a9c1e-xxxx-xxxx-xxxx-xxxxxxxxxxxx" \
     http://<PCR主机内网IP>:9910/api/v1/open/fx/latest
```

**成功响应**（HTTP 200，`Content-Type: application/json`）：

```json
{
  "rate": 4.6512,
  "unit": 100,
  "base": "JPY",
  "quote": "CNY",
  "source": "boc_spot_sell",
  "published_at": "2026-12-25 10:30:00",
  "stale": false
}
```

### 3.2 字段说明

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `rate` | number | **`unit` 日元 = 多少人民币**。例如 `4.6512` 表示 100 日元 = 4.6512 元 |
| `unit` | integer | 计价单位，目前恒为 `100` |
| `base` | string | 基础货币，恒为 `"JPY"` |
| `quote` | string | 报价货币，恒为 `"CNY"` |
| `source` | string | 这个数取自哪一列牌价，见 3.3 |
| `published_at` | string | 牌价的发布时间（北京时间，无时区后缀）。`stale=false` 时是 `YYYY-MM-DD HH:MM:SS`；`stale=true` 时只有日期 `YYYY-MM-DD` |
| `stale` | boolean | `false`：中行定时抓取到的实时牌价（正常情况）。`true`：PCR 还没有任何定时抓取记录，退而返回本地日汇率缓存里最近的一条，可能是几天前的，**调用方应据此提示或拒用** |

**换算公式**（务必带上 `unit`，不要直接拿 `rate` 当「1 日元 = ? 元」）：

```
人民币 = 日元 × rate ÷ unit
日元   = 人民币 × unit ÷ rate
```

例：`rate = 4.6512`，30,000 日元 = 30000 × 4.6512 ÷ 100 = **1395.36 元**。

### 3.3 `source` 取值

返回哪一列由 PCR 管理员在「汇率」页选定（与 PCR 自身当天折算用的是同一列），调用方无法通过参数指定。

| 值 | 含义 |
| --- | --- |
| `boc_spot_sell` | 中国银行 现汇卖出价（默认） |
| `boc_cash_sell` | 中国银行 现钞卖出价 |
| `boc_spot_buy` | 中国银行 现汇买入价 |
| `boc_cash_buy` | 中国银行 现钞买入价 |
| `boc_mid` | 中国银行 折算价 |
| `ecb` | 欧洲央行参考价（经 Frankfurter 换算），**只会在 `stale=true` 时出现** |

调用方如果对牌价口径有要求，应校验 `source`，与预期不符时告警，而不是静默使用。

---

## 4. 错误响应

错误时返回 JSON：`{"detail": "<中文说明>"}`。

| HTTP 状态 | 场景 | 调用方处理建议 |
| --- | --- | --- |
| `401` | 没带密钥、密钥错误、密钥已被停用或重置 | 不要重试，联系 PCR 管理员确认密钥 |
| `503` | PCR 里一条汇率都没有（新建的库、定时抓取一直没成功过） | 稍后重试；持续出现请联系 PCR 管理员 |
| `500` | PCR 内部异常（如数据库不可用） | 稍后重试，保留上一次成功取到的值 |
| 连接超时 / 拒绝 | PCR 未运行、主机关机、防火墙未放行 | 同上 |

```json
{"detail": "缺少或无效的 API 密钥"}
```

---

## 5. 数据时效与调用频率

- PCR 后台**每小时**抓一次中行牌价（失败 10 分钟后重试）。中行只在工作日的营业时段内更新牌价，
  周末与节假日 `published_at` 会停在最后一个交易时段，这是正常现象，不代表接口异常。
- 本接口**只读 PCR 的数据库，不会实时去请求中行**，所以调用再频繁也拿不到比「最近一次抓取」更新的数。
- 建议调用方**每 10～30 分钟取一次并在本地缓存**，业务里读缓存；没必要每次业务请求都调一次。
- 判断数据是否过旧，请看 `published_at` 与 `stale`，而不是看接口调没调通。例如：
  `stale=true`，或 `published_at` 距今超过 3 天（考虑长假可放宽），即视为不可信。
- PCR 没有做限流，但每次调用都会被计数（包括返回 401/503 的那次），管理员能看到每个系统的调用量。

---

## 6. 调用示例

### Python

```python
import requests

PCR_URL = "http://<PCR主机内网IP>:9910/api/v1/open/fx/latest"
API_KEY = "3f2a9c1e-xxxx-xxxx-xxxx-xxxxxxxxxxxx"


def jpy_to_cny(amount_jpy: float) -> float:
    resp = requests.get(PCR_URL, headers={"X-API-Key": API_KEY}, timeout=5)
    resp.raise_for_status()
    data = resp.json()
    if data["stale"]:
        raise RuntimeError(f"PCR 汇率不是实时牌价（{data['published_at']}）")
    return amount_jpy * data["rate"] / data["unit"]
```

### JavaScript（Node 18+ / 浏览器）

```js
const res = await fetch('http://<PCR主机内网IP>:9910/api/v1/open/fx/latest', {
  headers: { 'X-API-Key': '3f2a9c1e-xxxx-xxxx-xxxx-xxxxxxxxxxxx' }
})
if (!res.ok) throw new Error((await res.json()).detail)
const { rate, unit, stale, published_at } = await res.json()
const cny = 30000 * rate / unit
```

> 从浏览器前端直接调用时：PCR 默认允许任意来源跨域（不带凭证），可以直接调；但密钥会暴露在前端代码里，
> 建议由调用方的后端代为请求。

### 只能填网址的场合

```
http://<PCR主机内网IP>:9910/api/v1/open/fx/latest?key=3f2a9c1e-xxxx-xxxx-xxxx-xxxxxxxxxxxx
```

---

## 7. 安全说明

- 接口只返回一个公开的银行牌价，不涉及 PCR 的任何业务数据；密钥泄露的影响仅限于「别人也能读这个牌价」，
  且管理员可随时重置。
- 内网明文 HTTP 下，同网段的设备理论上能截获密钥。请勿把 9910 端口映射到公网；
  如确有公网需求，应另行加反向代理与 HTTPS，不在本文档范围内。
- 密钥请存放在调用方的配置文件或环境变量里，不要写死在代码仓库中。

---

## 8. 联调检查清单

1. `curl http://<IP>:9910/api/health` 返回 `{"ok":true}` → 网络与防火墙通了。
2. 带密钥请求 `/api/v1/open/fx/latest` 返回 200 → 密钥有效。
3. 返回里 `stale` 为 `false`、`source` 是预期的牌价列 → 数据口径正确。
4. 让 PCR 管理员在「汇率 → 外部接口」里看一眼本系统名下的「今日调用」是否在增长 → 计数正常。
