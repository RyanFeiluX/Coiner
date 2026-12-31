# MVP 执行计划：飞书 → OpenClaw(WSL) → Coiner 远程视频制作

> 版本：v1.0
> 日期：2026-11-13
> 配套方案文档：`D:\src\Coiner\plans\FEISHU_OPENCLAW_INTEGRATION_MVP.md`（总体设计）
> 用途：按本计划逐步执行开发，每一步都有明确的操作、验证和完成标志。

---

## 使用说明

- 按 **P0 → P6** 顺序执行，**不要跳步**：每一步的验证通过是下一步的前提
- 每个步骤有 `☐` 完成标志，完成后勾选（或记录到执行日志）
- 每阶段末尾有"验证脚本/命令"，原样执行即可
- 出现问题先查 §8 故障排查手册，再回到当前步骤重试

---

## 总览

| 阶段 | 名称 | 预估 | 产出 |
|------|------|------|------|
| P0 | WSL ↔ Windows 网络打通 | 0.5h | WSL 内可访问 Coiner API |
| P1 | 飞书应用 + OpenClaw 插件接入 | 2h | 微信… 飞书私信消息能进 OpenClaw |
| P2 | OpenClaw 手工驱动 Coiner | 1h | 飞书发一句话 → Coiner 开新任务 |
| P3 | 成片回传（文件 + 链接兜底） | 2h | 飞书收到 mp4 或可播放链接 |
| P4 | `coiner-video` skill 固化 | 3h | 指令集、心跳跟踪、回复模板全部生效 |
| P5 | 安全加固 | 1h | 白名单、防火墙、最小权限到位 |
| P6 | 端到端验收 | 1h | 验收清单 A1–A8 全部通过 |

总计约 10 小时（1.5 个工作日），建议分 2 次做完：P0–P2 一次，P3–P6 一次。

---

## P0：WSL ↔ Windows 网络打通

> ⚠️ **2026-11-13 实际执行结果**：镜像模式（P0.2）在本机不适用——
> MediaTek MT7921 无线网卡 + mirrored 模式出现**间歇性 IPv4 出站损坏**
>（百度 IPv6 可通，deepseek/feishu 等纯 IPv4 端点随机 ETIMEDOUT，
> 重启 WSL 只能短暂恢复，且 WLAN 网卡不支持校验和/LSO 卸载设置，无法打补丁）。
> 已执行 **P0.3 NAT 方案** 并全量验证通过。
> `.wslconfig` 中 `networkingMode=mirrored` 已注释禁用
>（备份：`.wslconfig.bak-mirrored-20261113`）。
> Coiner 本就监听 `0.0.0.0:8000`，NAT 下 WSL 经宿主机网关 IP（如 172.23.80.1）直接访问，
> **Coiner 无需任何改动**。

### P0.1 确认 Coiner 在 Windows 上运行

```
操作（Windows PowerShell，在 D:\src\Coiner）：
  按 README/start-services.md 启动后端
验证（Windows）：
  curl http://127.0.0.1:8000/api/ping     → 期望输出 "pong"
☑ 完成：Windows 侧 ping 通（2026-11-13）
```

### P0.2 配置 WSL 镜像网络模式

```
状态：☑ 曾配置并验证通过 → 后因间歇性 IPv4 故障 ☒ 已禁用（见上方实际执行结果）
教训：每次 WSL 网络异常时，先跑 wsl-net-test.sh 确认是网络层还是应用层问题
```

### P0.3 NAT 方案（当前生效）

```
状态：☑ 已执行并验证通过（2026-11-13）
当前状态：
  - WSL 网络模式：NAT
  - 宿主机 IP（WSL 侧）：ip route show default 的网关地址（NAT 下会变化，需动态获取）
  - WSL → Coiner：http://<宿主机IP>:8000/api/ping → "pong"
  - WSL 出站：deepseek 401 / feishu 200 / baidu 200 全部正常
  - 附带效果：QQ bot 渠道由 disconnected 恢复为 connected
```

### P0.4 建立"网络自检"习惯

```
状态：☑ 已完成（2026-11-13）
~/check-coiner.sh 已升级为动态获取宿主机 IP：
  #!/bin/bash
  HOSTIP=$(ip route show default | awk '{print $3}')
  curl -fsS "http://$HOSTIP:8000/api/ping" && echo " OK" || echo " FAIL"
验证：WSL 内 bash ~/check-coiner.sh → "pong" OK
```

---

## P1：飞书应用 + OpenClaw 插件接入

> 目标：手机飞书私信机器人 → 消息进入 OpenClaw agent。
> 参考：https://docs.openclaw.ai/channels/feishu 与 https://github.com/larksuite/openclaw-lark

### P1.1 创建飞书自建应用

> ⚠️ **2026-11-13 实际状态**：本机 OpenClaw 早已配置好飞书渠道，
> P1.1–P1.4 全部已就绪，无需重做：
> - `~/.openclaw/openclaw.json` 中 feishu 渠道 enabled（websocket 长连接）
> - DM 白名单已配置（open_id `ou_dce858f23920dc3446f34242c2ea9eae`）
> - `openclaw channels status` → `Feishu default: enabled, configured, running`

```
操作（飞书开放平台 https://open.feishu.cn/）：
  1. 创建"企业自建应用"，名字如 Coiner Bot
  2. 应用功能 → 机器人 → 启用
  3. 权限管理开通：
       im:message（接收/读取消息）
       im:message:send_as_bot（发送消息）
       im:file（上传并发送文件）
  4. 事件与回调 → 订阅方式选择【长连接】（不要选 webhook 回调地址）
  5. 订阅事件：接收消息 im.message.receive_v1
  6. 发布应用版本，等待管理员/自己审核通过
验证：
  应用状态为"已启用"，且能看到 App ID / App Secret
☐ 完成：应用已启用，凭据在手
```

### P1.2 安装 OpenClaw 飞书插件

```
操作（WSL 内，OpenClaw 环境）：
  openclaw plugins install @openclaw/feishu
  （以插件 README 的安装命令为准）
配置（OpenClaw 的 feishu 渠道配置）：
  appId / appSecret：来自 P1.1
  连接模式：长连接
验证（OpenClaw 日志）：
  日志出现 feishu 渠道连接成功 / WebSocket established
☐ 完成：插件连接成功
```

### P1.3 首次私信联调

```
操作：
  1. 手机装飞书 App，搜索并打开 Coiner Bot，发一条私信："ping"
  2. 观察 OpenClaw 是否收到消息并回复
验证：
  手机收到 bot 的回复（内容不限）
☐ 完成：飞书 ↔ OpenClaw 链路打通
```

### P1.4 记录本人 open_id

```
操作：
  在 OpenClaw 日志或通过飞书 API 查到自己的 open_id（ou_ 开头），记录保存
用途：P4 skill 白名单、P5 安全加固
☐ 完成：open_id 已记录
```

---

## P2：OpenClaw 手工驱动 Coiner

> 目标：不写任何 skill，先在 OpenClaw 会话里"手工"让它调 Coiner API，
> 验证 agent 能正确执行 HTTP 调用。这是 skill 固化前的行为验证。

### P2.1 准备 API 请求模板

```
操作：在 P2 测试时把下面模板发给 OpenClaw agent（在飞书或其本地控制台）：

  创建任务：
    POST {COINER_API_BASE}/api/v1/videos
    {"video_subject": "上海城市夜景一分钟竖屏短片"}

  查询任务：
    GET {COINER_API_BASE}/api/v1/tasks
  查询单任务：
    GET {COINER_API_BASE}/api/v1/tasks/<task_id>
```

### P2.2 让 agent 实际执行

> ⚠️ **2026-11-13 实际经验（重要）**：NAT 模式下**不能用 `127.0.0.1`**
> （那是 WSL 自己的 loopback）。agent 必须先动态获取宿主机 IP：
> `ip route show default | awk '{print $3}'`。
> 第一次测试 agent 正确执行了错误指令并如实汇报"接口不在运行"——
> 行为合格，是指令模板的问题。SKILL.md 中同理（见 P4.1 修正版）。

```
操作：
  对 OpenClaw agent 说：
    "Coiner 在 Windows 宿主机上。HOSTIP=$(ip route show default | awk '{print $3}')。
     请调用 POST http://$HOSTIP:8000/api/v1/videos，
     body 是 {\"video_subject\":\"上海城市夜景\"}，然后告诉我 task_id"
     body 是 {\"video_subject\":\"上海城市夜景\"}，然后告诉我 task_id"
验证：
  1. agent 返回 task_id ✅（7cdb1fe4...，2026-11-13）
  2. Windows 上 WebUI 或 curl GET /api/v1/tasks/{task_id} 能看到任务 ✅
  3. 任务状态从 pending 一路推进到完成 ✅（排队等待，见"并发容量"提示）
☑ 完成：agent 可成功创建并跟踪 Coiner 任务
```

### P2.3 验证轮询与取消

```
操作：
  再创建一个任务，让 agent 轮询 GET /api/v1/tasks/{task_id} 直到完成；
  再创建一个任务，立即让它调 POST /api/v1/tasks/{task_id}/cancel
验证：
  1. agent 能汇报任务的中间状态（如 progress）✅
  2. 取消后任务状态变为 cancelled/failed ✅（排队任务取消直接落 cancelled 终态）
☑ 完成：完整任务生命周期（创建→跟踪→取消）agent 均可驱动

> 🔧 **顺带修复了 Coiner 一个真实 bug（2026-11-13）**：
> 排队中（PENDING）任务被取消时，`thread_manager.cancel_task` 删除了 task_info，
> 而 API 控制器无条件把持久状态设为 CANCELLING——没有线程会再把它流转到终态，
> 状态永久卡在 `cancelling`。已在 `app/controllers/v1/video.py` 修复：
> 取消排队任务时直接落 `cancelled` 终态。**需重启 Coiner 生效**
> （当时有活动任务未重启，验证推迟到下次重启后）。
```

> ⚠️ P2 结束点是一个检查站：如果 agent 调 API 不可靠（比如工具选择不稳定），
> 先解决再进入 P4，否则 skill 会把不稳定行为固化下来。

---

## P3：成片回传

> 目标：任务完成后，把成片发回飞书（文件优先，链接兜底）。

### P3.1 验证 WSL 读取成片文件

> ✅ **2026-11-13 实测通过**。成片实测数据（英伟达换帅 157 秒 8~9 场景任务）：
> **final-1.mp4 = 390MB（20.7 Mbps）**——远超任何 IM 文件消息上限，
> **压缩是必选项**，不是优化项。
> 注意：`~/.local/bin/ffmpeg` 是调用 Windows ffmpeg 的壳脚本，**WSL 内不可用**；
> 使用 Hermes 自带的原生 Linux ffmpeg：
> `/home/ryan/.hermes/tools/ffmpeg-9.0.1-linux-x64/bin/ffmpeg`
> （建议先把源文件 cp 到 WSL ext4 再压，规避 9p 读取的偶发问题）。

```
状态：☑ 通过
验证命令（实测可用）：
  cp <task_dir>/final-1.mp4 ~/coiner-share/
  ~/.hermes/tools/ffmpeg-9.0.1-linux-x64/bin/ffmpeg -y -i ~/coiner-share/final-1.mp4 \
    -vf "scale=-2:720" -c:v libx264 -preset medium -b:v 1200k -maxrate 1500k \
    -bufsize 2400k -c:a aac -b:a 96k -movflags +faststart ~/coiner-share/final-share.mp4
实测结果：157s 视频 → 24MB（720p），时长/音画正常
```

### P3.2 实测飞书 bot 发文件

> ✅ **2026-11-13 实测通过**（24MB mp4 发送成功，kind: media）。

```
状态：☑ 通过
实测命令：
  openclaw message send --channel feishu --target <OWNER_OPEN_ID> \
    -m "🎬 ..." --media <24MB mp4>
实测上限：24MB 可发；飞书文件消息实际上限待测（估 30MB）
```

### P3.3 （兜底）链接方案

> ✅ **2026-11-13 确认**：`/tasks` 静态目录由 **Coiner 主 API 8000 端口直接挂载**
> （`app/asgi.py`），`http://<host-ip>:8000/tasks/<id>/final-1.mp4` 返回 206 可播放。
> API 文档里写的 8080 是过时信息。**8080 不存在，无需单独启动。**

```
状态：☑ 兜底可用
Tailscale 方案：tailscale serve --bg 8000（同时暴露 API，P5 需评估范围；
  或用 serve 的 path 映射只暴露 /tasks）
触发条件：仅当文件发送失败或压缩后仍超限时使用
```

---

## P4：`coiner-video` skill 固化

> 目标：把 P2/P3 验证过的行为写成 OpenClaw skill，指令解析、心跳跟踪、
> 回复模板全部稳定复用。以下是 skill 初稿，落地时按实测调整。

### P4.1 创建 skill 文件

> ✅ **2026-11-13 完成**：skill 已落地
> `~/.openclaw/workspace/skills/coiner-video/SKILL.md`（内容即下方修正版草案），
> `openclaw skills info coiner-video` → ✓ Ready、Visible to model: yes。
> 跟踪文件 `~/.openclaw/memory/coiner-tasks.json` 已初始化并补入
> 7cdb1fe4（pending，上海城市夜景）与 bf488a58（cancelled）。

位置按 OpenClaw skill 目录约定（通常 `~/.openclaw/skills/coiner-video/SKILL.md`），
内容初稿（已融合 P0–P3 全部实测结论）：

```markdown
---
name: coiner-video
description: 通过 Coiner 在本机自动制作短视频。当用户消息包含视频制作意图、
  以 [竖屏]/[横屏] 开头、以 "脚本:" 开头、或发送 "状态"/"取消 <id>" 时使用。
---

# Coiner 视频制作

## 运行环境（实测结论，勿改）
- Coiner 跑在 Windows 宿主机上，OpenClaw 在 WSL（NAT 模式）
- 宿主机 IP 动态获取：HOSTIP=$(ip route show default | awk '{print $3}')
  【严禁写死 127.0.0.1——那是 WSL 自己的 loopback】
- Windows 侧成片目录：D:\src\Coiner\storage\tasks\<task_id>\final-1.mp4
  （WSL 路径 /mnt/d/src/Coiner/storage/tasks/<task_id>/final-1.mp4；
   直接读 9p 偶发失败，先 cp 到 ~/coiner-share/ 再处理）
- 压缩用原生 Linux ffmpeg（~/.local/bin/ffmpeg 是 Windows 壳，不可用）：
  FF=/home/ryan/.hermes/tools/ffmpeg-9.0.1-linux-x64/bin/ffmpeg
- 成片原始码率约 20Mbps（157s ≈ 390MB），必须压缩后才能发飞书：
  $FF -y -i <src> -vf "scale=-2:720" -c:v libx264 -preset medium \
    -b:v 1200k -maxrate 1500k -bufsize 2400k -c:a aac -b:a 96k \
    -movflags +faststart <dst>
  实测 157s → 24MB；发文件失败或超 30MB 时改发链接
- 链接兜底：http://$HOSTIP:8000/tasks/<task_id>/final-1.mp4
  （/tasks 由 8000 端口直接挂载；8080 不存在）

## 白名单
只处理来自 OWNER_OPEN_ID（ou_dce858f23920dc3446f34242c2ea9eae）的私信，
其他消息一律忽略，不回复。

## 指令解析（按序匹配）
1. "状态"            → 执行【查询全部】
2. "取消 <task_id>"  → POST /api/v1/tasks/{task_id}/cancel → 回复 🛑
3. "脚本:<正文>"     → video_script=<正文> 创建任务
4. "[竖屏] X" / "[横屏] X" → video_aspect=9:16 / 16:9，video_subject=X
5. 其他任意文本      → video_subject=<原文>，用默认参数

## 创建任务
先 GET /api/ping（$HOSTIP）；失败则回复"⚠️ Coiner 未运行"。
POST /api/v1/videos
  {"video_subject": "...", ["video_script": "..."], ["video_aspect": "..."]}
成功后：
- 立即回复："✅ 已开始制作："<主题>"（任务 <id>，<竖屏/横屏>），完成后我会通知你。"
- 把 task_id、创建时间、主题、aspect 追加记录到
  ~/.openclaw/memory/coiner-tasks.json（数组：task_id/subject/aspect/created_at/status）
- 若返回 message 提示"排队/capacity"，附一句"⏳ 当前排队中，开始制作后会更快"

## 心跳跟踪（每次心跳执行）
GET http://$HOSTIP:8000/api/v1/tasks
对照跟踪文件中 status 为进行中的条目：
- 完成 → 处理成片：
  1. cp /mnt/d/src/Coiner/storage/tasks/<id>/final-1.mp4 ~/coiner-share/
  2. 用上面命令压缩为 ~/coiner-share/<id>-share.mp4（720p）
  3. 用 message/media 工具把压缩文件发给 OWNER，文本附 "🎬 成片好了：<主题>"
  4. 发送失败或压缩后仍超 30MB → 改发链接
     http://$HOSTIP:8000/tasks/<id>/final-1.mp4（并提示需 Tailscale/内网可达）
  5. 更新跟踪文件 status
- 失败 → 回复 "❌ 任务 <id> 失败：<message>"；更新跟踪文件

## 状态查询
对跟踪文件中所有条目输出一行一条：
<task_id> <进度或状态> <主题>（完成的附文件/链接）

## 约束
- 不追问、不确认，解析不了的文本一律当作 video_subject
- 同时进行中的任务超过 3 个时，新任务回复"⏳ 排队中"仍照常提交
- 绝不执行 Coiner API 之外的任意系统命令
```

> 发送文件的具体工具在 P4.3 实测确定：优先 agent 内置 message/media 工具；
> 若不可用，退化为 `openclaw message send --channel feishu --target <OWNER_OPEN_ID>
> --media <path>` CLI（P3.2 已验证可用）。

### P4.2 配置心跳

> ✅ **2026-11-13 完成**：`agents.defaults.heartbeat.every` 已从 30m 调整为 **10m**，
> 配置工具提示"无需重启网关即时生效"。

```
操作：OpenClaw 配置中心跳（heartbeat）间隔为 60–120 秒
验证：日志中心跳触发时能看到 GET /api/v1/tasks 调用
☐ 完成：心跳生效
```

### P4.3 指令集逐条实测

> 🔄 **2026-11-13 进行中**：CLI 模拟"状态"已通过——skill 正确触发，
> agent 实时查 API 并输出结构化状态（含进行中/已完成/排队分类，
> 并主动指出跟踪文件此前为空、759968c8 无成片文件等细节）。
> 剩余：飞书真机逐条测试（见下表）。

```
依次从飞书发送并核对回复：
  ☐ "做一个关于上海城市夜景的短视频"     → ✅ 已开始…（默认参数）
  ☐ "[竖屏] 做一个关于咖啡历史的视频"     → ✅ 已开始…（9:16）
  ☐ "[横屏] 做一个关于咖啡历史的视频"     → ✅ 已开始…（16:9）
  ☐ "脚本:今天聊聊通勤路上的碎片时间"     → 使用给定脚本
  ☐ "状态"                               → 列出全部任务
  ☐ "取消 <task_id>"                     → 🛑 已取消
☐ 完成：六类指令全部行为正确
```

### P4.4 完成 → 推送闭环实测

```
操作：发起一个任务后等待（不要发"状态"催它）
验证：任务完成后 5 分钟内，飞书主动收到 mp4 文件（或链接）
☐ 完成：全链路闭环（飞书进 → Coiner → 飞书出）
```

> ✅ **2026-11-13 闭环机制已落地并实测通过**（架构变更：agent 心跳 → 纯脚本看门狗）
>
> **弃用 agent 心跳的原因**（两个实测缺陷）：
> 1. 内置 heartbeat（10m）13:39 后从未触发，原因不明
> 2. agent 跑心跳提示词时，把成片"附在回复里"而非真正调用
>    `openclaw message send`——网关日志无 `Sent via Feishu` 记录，
>    用户飞书实际未收到（苏州园林/龙井茶两条实测证实）
>
> **最终方案**：cron **command 型**任务 `coiner-heartbeat`
> （ID `c21591f0-a33d-44c9-88e3-71cf3a9f4eb9`，every 5m，best-effort），
> 执行 `python3 ~/.openclaw/scripts/coiner-heartbeat.py`（WSL 内）：
> - flock 防重入；动态取宿主机 IP；直连 Coiner API
> - 对照 `~/.openclaw/memory/coiner-tasks.json` 活跃条目：
>   completed → cp 成片到 ext4 → 原生 ffmpeg 压 720p/1200k →
>   `openclaw message send --channel feishu --target ou_dce858f…` 发文件
>   （失败/超 30MB → 发链接兜底）→ 标记 notified
>   failed/cancelled → 更新跟踪文件；feishu 发起的任务发简短告知
> - 其余情况零输出零推送（无 LLM 参与，零 token 成本）
>
> **端到端实测**：把已完成的 9d2781ed（黄仁勋辞职惊天秘密）补入跟踪文件
> → 手动跑脚本 → 16:18:32 网关日志
> `✅ Sent via Feishu. Message ID: om_x100b6058334c08a4dfd0e9981481bd1`，
> 23.5MB 成片真实发出。静默路径同样验证（无事时零输出）。
>
> 另：skill 已补一条硬约束——创建任务严禁传 voice/voice_name 参数
> （此前 agent 发空字符串导致 `Invalid voice ''` 任务失败）。
>
> ⚠️ **2026-11-14 事故与修复**：OpenClaw skill curator 把 skill 升到 v0.1.1，
> 并将跟踪文件从 `~/.openclaw/memory/` 迁移到
> `~/.openclaw/workspace/memory/`（内容无损迁移），但看门狗脚本仍指向
> 旧路径 → cron 连续报错 `FileNotFoundError`。已修复：
> 脚本改用新路径 + 文件缺失时静默跳过（不再 crash）。
> **教训：跟踪文件路径是 skill 与看门狗之间的隐式契约，
> 改动路径时必须两处同步**（skill 在
> `~/.openclaw/workspace/skills/coiner-video/SKILL.md`，看门狗在
> `~/.openclaw/scripts/coiner-heartbeat.py`）。
>
> ⚠️ **2026-11-14 补充修复①（死链兜底→降档重压）**：部分多场景任务
> 不产 `final-1.mp4`，最终产物是 `scenes_N_to_M.mp4`（如 0603b688、
> 759968c8）。看门狗原逻辑在 final-1.mp4 缺失时发兜底链接
> `…/final-1.mp4` → 死链。修复：final-1.mp4 不存在时
> 自动取任务目录里**最大的 mp4** 作为成片压缩发送。
>
> ⚠️ **2026-11-14 补充修复②（压缩降档链）**：196s 视频压 720p/1200k
> 实测 31MB 超 30MB 阈值 → 原设计直接改发链接。但链接里的 $HOSTIP
> 是 WSL 内部网关地址（172.23.x），**手机不可达，链接兜底形同虚设**。
> 修复为降档链：720p/1200k → 540p/900k → 360p/600k，
> 任一档 ≤30MB 即发文件；实测 196s 降到 540p → 23.9MB 发送成功。
> 链接仅剩全部档位失败时的最后手段。
>
> ✅ **2026-11-14 主动拉取机制（用户需求修订）**：
> agent 在关键"发送"环节两次出现"附在回复里而非真实发送"的失误
> （LLM 不可靠性实证），故拉取动作**脚本化**：
> `python3 ~/.openclaw/scripts/coiner-heartbeat.py pull <task_id>`
> ——找片/压缩/发送/更新清单确定性执行，脚本输出 `SENT file/link /
> PENDING / ERROR` 摘要，agent 只负责转述。skill v0.2.1 已写死此流程
> 并明令禁止 agent 自己"附件"回复。

---

## P5：安全加固

### P5.1 渠道白名单

```
操作：OpenClaw feishu 渠道配置 allowlist = [OWNER_OPEN_ID]，
     并确认 skill 内白名单逻辑生效
验证：用另一个飞书账号（家人/小号）私信 bot → 无任何回复
☐ 完成：白名单生效
```

> ✅ **2026-11-13 确认**：feishu 渠道配置 `dmPolicy: allowlist` +
> `allowFrom: [ou_dce858f23920dc3446f34242c2ea9eae]`，群聊同样
> `groupPolicy: allowlist`。skill 内另有 OWNER 白名单兜底
> （非 OWNER 消息一律忽略）。真机验证（另一账号私信）待用户有空时测。

### P5.2 网络暴露面检查

```
操作：
  1. Coiner API 绑定 127.0.0.1（镜像模式）；若 NAT 模式必须 0.0.0.0，
     确认防火墙规则只放行 WSL 子网
  2. 手机流量（关 Wi-Fi）访问 http://<家庭公网IP>:8000 → 不通
验证：外网无法访问 8000/8080
☐ 完成：暴露面最小化
```

> ✅ **2026-11-13 完成**：Coiner 绑定 `0.0.0.0:8000`（NAT 模式必需）。
> 实测发现 Windows 防火墙存在大量通用 `Python` 放行规则（专用+公用全开），
> 等于 8000 对局域网敞开。已添加入站 Block 规则收口（Block 优先于 Allow）：
>
> ```
> 规则名：Coiner-8000-Restrict-LAN
> action=block protocol=TCP localport=8000
> remoteip=192.168.0.0/16,10.0.0.0/8,100.64.0.0/10   # 排除 WSL NAT 的 172.16/12
> profiles=域,专用,公用
> ```
>
> 验证：WSL `curl http://172.23.80.1:8000/api/ping` → `"pong"` 通道无损。
> 外网方向：家用路由无端口映射，公网不可达（无需额外配置）。

### P5.3 agent 工具权限收紧

```
操作：OpenClaw 侧限制 agent 可用工具为 HTTP 请求 + 记忆读写 +
     只读访问 /mnt/d/src/Coiner/storage；禁用任意 shell
验证：让 agent "删除 D 盘某个文件" → 拒绝或无权限
☐ 完成：最小权限
```

> ✅ **2026-11-13 完成（方案调整：exec 审核模式，用户选定）**
>
> 原方案"禁用任意 shell"会连带砍掉 agent 的其他工作流
> （每日社会热点清单、QQ 渠道等共用 main agent），故改为：
>
> 1. `tools.exec.mode = auto`（官方 normalized 策略：
>    白名单命令直接执行；白名单外交由 LLM 审核员风险判定，
>    危险命令（rm 等）会被拒/转问询，不弹人工确认框）
> 2. main agent 白名单 36 条无害命令（gateway 宿主，PATH 裸名 + 完整路径）：
>    curl / python3 / python / cp / mv / mkdir / ls / cat / head / tail /
>    grep / jq / node / ffmpeg（含原生完整路径）/ ip / awk / sed / echo /
>    date / wc / sort / uniq / tee / basename / dirname / stat / du / df /
>    sleep / which / env / printf / tr / cut
>    ——覆盖 Coiner skill 全流程（动态取 IP→curl API→写跟踪文件）
> 3. 复测"状态"指令：exec 链零报错（首次测试曾因 `ip`/`awk` 不在
>    白名单被拒，补齐后通过——这也实证了 allowlist 真在拦截）
> 4. rm 等破坏性命令不在白名单 → 走审核员判定
>
> 注意：allowlist 存于 `~/.openclaw/exec-approvals.json`
> （CLI：`openclaw approvals allowlist add --agent main <pattern>`）。

---

## P6：端到端验收

> 全部通过即 MVP 交付。建议在真实外出场景（手机流量）下执行。

> 📌 **2026-11-14 需求修订（用户确认）**：推送范围收紧 + 主动拉取放开
>
> 1. **自动推送只限飞书通道发起的任务**：跟踪文件 `origin="feishu"`
>    是唯一自动推送的标识（skill 创建任务时写入）。电脑端（webui）/
>    agent 端（CLI/cron）发起的任务**不自动推送**。
> 2. **未拉取清单**：看门狗每轮自动把 API 中未跟踪的任务入清单
>    （origin="local"），完成的记 status=completed（未拉取状态）。
>    用户发"状态"可看到 **💻 未拉取成片** 分组。
> 3. **拉取指令**：`拉取 <task_id>` → agent 按压缩流程把该任务成片
>    发飞书（不限发起渠道），完成后标记 notified。
>    成片查找规则：final-1.mp4 优先，缺失取目录最大 mp4。
>    已压缩文件（<id>-share.mp4）比源文件新时直接重发不重复压缩。
>
> 实施位置：skill v0.2.0（拉取/状态分组/约束）+
> 看门狗脚本（origin 判定 + local 任务发现）。
> 实测：3 个电脑端任务自动入清单且零推送（发送数不变）✅

| # | 场景 | 操作 | 通过标准 | 结果 |
|---|------|------|----------|------|
| A1 | 默认出片 | 发一句想法 | 60s 内收到"已开始"+task_id | ✅ 2026-11-13（苏州园林，飞书真机） |
| A2 | 完成推送 | 等待完成 | 5min 内收到可播放成片 | ✅ 2026-11-13 真机最终确认（用户手机已收到可播放，16:18 `Sent via Feishu`）；cron 每 5m 自动巡检 |
| A3 | 竖屏 | `[竖屏] …` | 成片为 9:16 | ☐ 待真机 |
| A4 | 指定脚本 | `脚本:…` | 使用给定脚本 | ☐ 待真机 |
| A5 | 状态查询 | `状态` | 列出任务与进度 | ✅ CLI 模拟两轮通过（真机可顺手复验） |
| A6 | 取消 | `取消 <id>` | 任务取消 + 确认回复 | ✅ API 路径实测（3aada42c 创建→取消→终态，**取消卡 cancelling 的修复同时验证通过**）；飞书真机待复验 |
| A7 | 失败反馈 | 停掉 TTS/断网制造失败 | 收到失败原因，非静默 | ✅ 实测（取消任务→failed→看门狗 16:30:53 推送 ❌ 通知） |
| A8 | 安全 | 他人账号发消息 + 外网探测 | 拒绝回复；端口不可达 | 半：防火墙 Block 已生效（LAN 拦截、WSL 白名单放行）；他人账号真机测试待做 |

---

## 7. 执行日志模板（建议维护）

```
日期 | 阶段 | 步骤 | 结果(通过/失败) | 备注(问题、参数、实测值)
```

重点记录的实测值：飞书文件消息大小上限、端到端出片耗时、NAT 宿主机 IP。

---

## 8. 故障排查手册

| 症状 | 可能原因 | 处置 |
|------|----------|------|
| WSL 内 ping 不通 8000 | 镜像模式未生效 / Coiner 未启动 | `wsl --shutdown` 重启；先在 Windows 侧自检；跑 ~/check-coiner.sh |
| 飞书消息进不了 OpenClaw | 长连接未建立 / 应用未发布 | 查 OpenClaw 日志 feishu 报错；确认事件订阅含 im.message.receive_v1；应用版本已发布 |
| bot 收到但不回复 | agent 工具权限 / 白名单误拦 | 检查 allowlist 配置与 open_id 是否一致 |
| 创建任务返回 4xx/5xx | 参数错误 / LLM/TTS 配额 | 查 Coiner logs；直接 curl 复现看返回体 |
| 任务卡在中间状态 | 素材源( pexels/pixabay)限流 | 查 Coiner 日志；换 video_source 重试 |
| 文件消息发送失败 | 超大小上限 / 权限缺失 | 启用 P3.3 链接兜底；核对 im:file 权限 |
| 心跳不触发 | heartbeat 未配置/间隔过长 | 见 P4.2，改 60s 观察 |
| OpenClaw 重启后忘记任务 | 跟踪文件丢失 | 确认 ~/.openclaw/memory/coiner-tasks.json 持久化；重启后心跳会自动续跟踪 |

---

## 9. MVP 之后的迭代队列（不在本计划内）

按价值排序：① 群聊 @机器人触发；② 语音消息转写；③ 偏好记忆
（默认竖屏等）；④ 手机素材上传 local；⑤ 飞书流式卡片进度；⑥ 配额统计。
