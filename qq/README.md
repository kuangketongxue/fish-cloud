# QQ 群消息 → 日报网站

用 QQ 小号（NapCat）收群消息，每天定点让 AI 整理成日报，再生成一个能看的网页。

> ⚠️ 风险先说：第三方客户端违反 QQ 用户协议，**小号有被封的可能**。
> 所以：用注册过一段时间的老号；**别短时间加很多群**；服务只绑本机、必须设 access_token。

## 一、装 NapCat（在你要常驻的那台机器上）

采集进程必须**一直开着**——NapCat 收消息是实时的，进程关了消息就没了。

### 不想花钱的话，只有这几条路

| 方案 | 费用 | 说明 |
|---|---|---|
| **Oracle Cloud 永久免费档** | **0 元** | ARM 4 核 24G，24 小时在线。**要信用卡验证身份（不扣费）**。注册完跑 `bash qq/setup-vm.sh <群号>` 一条命令装好 |
| 你的电脑 | 0 元 | 装 NTQQ + NapCat 即可，但**电脑要一直开着** |
| 收工 | — | 没有别的免费 + 常开的路了：GitHub Actions 跑不了 QQ 客户端 |

> 为什么必须常开：QQ 没有「服务器把群消息推给你」的接口，只能你的程序一直挂着收。

有云服务器的话（Oracle 免费档或任何 Ubuntu），直接：

```bash
bash qq/setup-vm.sh 942287881
```

脚本会装好 Docker + NapCat + 采集器 + 每天 10:00 的日报定时任务。

### 手动装（Windows / 本机）

| 位置 | 说明 |
|---|---|
| 你的 Windows 电脑 | 装 NTQQ + NapCat，零成本，但电脑要一直开机 |
| Linux 服务器 | Docker 跑 NapCat，24/7，月付几十块 |

NapCat 官方：https://napneko.github.io/ （GitHub: NapNeko/NapCatQQ）

装好后：

1. 用**小号**扫码登录
2. 进 NapCat 的 WebUI → 「OneBot 配置」
3. 加一条**反向 WebSocket**：`ws://127.0.0.1:8080/ws`
4. 设一个 **access_token**（随便一串，越长越好）
5. **只绑 127.0.0.1**，不要把端口暴露到公网
   （2025-09-05 有大量 OneBot 服务因为裸奔在公网被批量利用，导致 Bot 账号和群被封）

## 二、配置

```bash
cp qq/config.example.yaml qq/config.yaml
```

填两个东西：

```yaml
napcat:
  ws_url: "ws://127.0.0.1:8080/ws"
  token: "你刚设的那串 token"
group_id: 123456789      # 要采集的群号
```

模型 key 跟大肥鱼共用，走环境变量：

```bash
export FISH_API_KEY=sk-xxxx     # Windows: set FISH_API_KEY=sk-xxxx
```

## 三、跑起来

```bash
pip install websockets requests pyyaml

# 1) 常驻采集（一直开着）
python -m qq.collector

# 2) 每天定点整理 + 出网页
python -m qq.digest
```

`digest` 会：
- 读过去 24 小时的群消息
- 让 AI 整理成日报（要点 / 热点 / 有价值信息 / 值得关注的人 / 一句话总结）
- 存 `qq/digests/YYYY-MM-DD.md`
- 生成网页 `qq/site/index.html`

想改时间就改 `config.yaml` 的 `daily.hour`，或者直接挂个定时任务。

## 四、把网页发出去

`qq/site/index.html` 是纯静态页，直接扔到 Cloudflare Pages 就行
（你手上就有 Next.js + Pages 那套栈，也可以改成动态读库）。

想本地先看：直接用浏览器打开那个 html。

## 五、安全红线

1. **access_token 必须设**，服务只绑 `127.0.0.1`
2. **不暴露公网**——OneBot 裸奔被利用是有公开案例的
3. **小号别乱加群**——新号短时间加多个群会触发风控
4. 群消息是别人的隐私，**网页别公开**，只给自己看
