# Jarvis · Skydive (Windows)

这是您的独立语音助手程序：风格上致敬贾维斯，全程待命、开口说话、提醒空闲、自动收手。
**直接对我说话即可**：常开麦克风 → 本地 Vosk 识别 → 唤醒词"贾维斯" → 指令交给本机 Hermes 智能体（带工具）操作电脑 → 我来语音回报。

本程序为独立开发，仅在人设风格上参考了贾维斯的经典形象，不隶属于 OpenAI、ChatGPT 或任何其他程序。

## 我能做什么

| 能力 | 做法 |
|---|---|
| **说话条控制** | 按 `Ctrl+Alt+J` 唤出左下角说话条（左端是跳动的语音波纹，不再写名字），输入后回车 → 我用本机神经语音回报（英文 `en-GB-RyanNeural`，中文 `zh-CN-YunyangNeural`，自动按内容选） |
| **不打断您** | 我会排队处理多条指令，逐条完整播放；说话时底部显示 13 根细竖条组成的跳动语音波纹徽标（不写名字；排队时右侧显示 `+n`，处理中显示「正在处理，先生…」）；按 `Ctrl+Alt+.` 或点击徽标立刻停 |
| **焦点保护** | 说话条关闭后立即把焦点还给原窗口；空闲 20 秒自动收起；焦点转移时立刻收起，绝不留下打不进字的空条 |
| **问候提醒** | 检测到 `Skydive.exe` 启动时，我先问候一句："晚上好，先生。" 问候语音预渲染，秒出 |
| **空闲提醒** | 我在聆听但您离开键鼠超过 `remind_after`（默认 5 分钟）→ 右上角弹出提醒面板：**停止聆听** / **继续聆听**（后者静默 15 分钟），并念一句"贾维斯还在听，先生。" |
| **自动休眠** | 我空闲且您离开超过 `stop_after`（默认 10 分钟）→ 倒计时 30 秒（您一动键鼠就取消）→ 自动停止。每次聆听只尝试一次 |
| **安全停止** | 先把 Skydive 窗口提到前台并确认焦点在我身上才按 `Esc`，等 0.25 秒再确认再按；最多等 3 秒确认麦克风释放，然后把焦点还回去。焦点不对就放弃，绝不把 Esc 发到别的程序 |
| **系统托盘** | 说话、停止、重播、声音选择、语言切换、提醒/自动停止开关、说话条位置（左下/右下/顶部居中） |
| **单实例运行** | 已有副本在跑时再启动会自动退出 |

## 语音控制：直接对我说话

唤醒词 **“贾维斯”**（也认“小贾”“jarvis”和常见误识别），然后直接对我说指令：

- 「贾维斯，现在几点了」——一句话说完（唤醒词+指令）
- 「贾维斯」→ 我答“在，先生。” → 10 秒内说「打开记事本」
- 每次回答后还有 10 秒“接着说”的窗口（像小爱同学），不用再喊唤醒词
- 说「安静」「别说话」立刻停掉正在播报的语音

链路：麦克风(WDM-KS 独占) → 16 kHz 重采样 → 本地 Vosk 中文模型（`models/vosk-model-cn-0.22`，1.3 GB，优先；缺失则退到
small 模型）→ 唤醒词正则（含“假为师/加维斯/贾伟…”等误识别写法）→ 指令文本 → “现在几点/今天几号”这类直接本机回答；
其余用 `hermes -z <prompt> --ignore-rules -t terminal,file,web,computer_use -m deepseek-flash --provider deepseek`
无头跑一轮 Hermes → 我先显示 `◆ 正在处理，先生…` 徽标 → 再朗读（语速 `+8%`）。

速度与对齐（v2）：
- `voice_prompt.txt` 换成“和先生的另一个助手对齐”的思维规矩：短指令直接做完先给结果、先核实再下结论、不编造、速度优先、
  花钱/删除/对外发送先确认、被纠正一句话承认立刻重做；同时保留桌面操控（`computer_use`）与安全边界。
- Hermes 调用精简：`--ignore-rules` 跳过 AGENTS.md/记忆/技能注入，工具集限定为终端/文件/网页/桌面，模型用和本助手相同的
  `deepseek-flash`（provider `deepseek`）。实测“打开计算器”整条链路约 20 秒（之前 30–80 秒），纯聊天问答约 5–10 秒。
- “现在几点/今天几号/星期几”等本机瞬时回答（日志 `voice: local fast answer`）。
- 播报语速 `-4%` → `+8%`。
- 即时应答音：指令进入 Hermes 的瞬间立刻播“好的，先生。”（英文 “Right away, sir.”），语音启动时已预渲染，1.9 秒的填空音
  播完若 Hermes 还在忙，徽标自动切回「正在处理，先生…」；听到“贾维斯”后不再先答应“好的，先生。”——答得快就直接给答案，超过 `voice_ack_delay`（默认 3 秒）才随机说一句调皮话撑着，例如「别急，先生，这就给您刨根问底。」

## 本地快答包（Fast Pack，`jarvis/fastpack.py`）

不用网络、不用模型、毫秒级回答，命中的直接说，没命中的才走 Hermes（`voice_fastpack` 可关）：

| 类别 | 例子 |
|---|---|
| 问候闲聊 | 「你好」「在吗」「谢谢」「你是谁」「听得到吗」 |
| 时间日期 | 「现在几点」「今天几号」「今天星期几」 |
| 桌面/下载/文档 | 「桌面几个文件」「桌面最新的是什么」「桌面有什么」「下载里最新的是什么」 |
| 算数 / 随机 | 「一百加二十」「抛硬币」「骰子」「随机数」「我的IP」 |
| 系统状态 | 「内存」「C盘剩多少」「电脑状态」 |
| 备忘 / 待办 / 计时 | 「记一下 明天交报告」「我的备忘」「加个待办 买牛奶」「我的待办」「完成第1个待办」「开始计时」「计时多久了」 |
| 剪贴板 | 「剪贴板里是什么」「这段多少字」 |
| 找文件 | 「找一下 报告」 |
| 开应用 / 文件夹 / 快捷方式 | 「打开记事本」「打开计算器」「打开桌面文件夹」「打开微信」（桌面和开始菜单里的 .lnk 都能按名字开） |
| 天气 | 「今天天气」「明天天气」「冷吗/带伞吗」；换城市说「我在北京」——IP 定位（本机走代理时可能定到 Los Angeles），结果缓存 30 分钟到 `weather_cache.json` |

实现细节：本地类（不含天气）在 `_voice_command` 里**同步**跑 `race_answer(text, allow_network=False)`，命中就直接说、连“好的，先生。”都不播；
天气在 Hermes 线程里异步跑（先播“好的，先生。”再报结果）。备忘/计时数据存 `work.json`。
注意：脚本把 Hermes 工具集写成 `terminal,file,web`（没有 `computer_use`），这里保留成了 `terminal,file,web,computer_use`，
否则上一版的桌面操控权限会丢；要更省可自行在 `voice_toolsets` 里去掉。

## 局域网：发现、唤醒、语音控制自己的其他机器

主电脑（本机）说：

| 说法 | 作用 |
|---|---|
| 「扫描局域网」 | 扫本机所有 /24 网段（排除代理 TUN 的 198.18/15），填充 ARP 表并并行探测 18765 端口的 Jarvis 代理，回答“发现 N 台机器，已装代理可控制的：…” |
| 「唤醒 shufang」 | 发 Wake-on-LAN 魔术包（9/UDP 广播），需要 lan.json 里有该机器的 MAC（扫描时会自动记下） |
| 「让 shufang 报状态」 | 让代理回报主机名、用户、已开机时长 |
| 「让 shufang 打开记事本 / 打开计算器 / 打开画图 / 打开任务管理器 / 打开浏览器」 | 白名单程序，代理端直接启动 |
| 「让 shufang 锁屏」 | 代理端 `LockWorkStation()` |

**其他每台自己的机器**上装一次代理（`lan_agent.py`，只依赖标准库）：

```bat
python lan_agent.py --name shufang                    :: 启动，窗口会打印 IP、令牌和要填的 lan.json 片段
python lan_agent.py --name shufang --install-startup  :: 同时写开机自启（启动文件夹里的 JarvisLanAgent.bat）
```

我监听 `0.0.0.0:1****5`：`GET /hello`（不做鉴权，供发现）→ `{"agent":"jarvis-lan","name":"shufang"}`；
`POST /cmd` 必须带 `X-Token`，只认三种动作（`open` 白名单程序 / `lock` / `status`），**没有任意命令执行**。

把代理打印的片段填进主电脑的 `lan.json`（和主程序同目录）：

```json
{"machines": {"shufang": {"ip": "19*.16*.0.0", "mac": "", "token": "代理窗口里那串"}}}
```

`lan.json` 和 `lan_agent_state.json` 里有令牌，已列进 `.gitignore`，**不要提交、不要发给别人**。
实测：本机起 testbox 代理 → 「扫描局域网」报“发现 7 台机器，已装代理可控制的：testbox”；
「让testbox 报状态」→“DESKTOP-P17B6SV（li）在线，已开机 68小时44分”；「让testbox 打开记事本」真的拉起记事本；
无令牌/错令牌 403、未知动作和非白名单程序 400（`tests/test_lan_agent.py` 全过）。

### v10：按名字/服务分类 + 走正规通道连接

| 说法 | 作用 |
|---|---|
| 「分类局域网」/「扫描并分类」 | 扫 ARP + 反查主机名 + 并行探 11 个常见端口（1***5 代理、3389 远程桌面、445 共享、22 SSH、80/443 网页、9100 打印、5000/5001 NAS、32400 媒体、554 摄像头），归类成 打印机 / NAS / 服务器 / 游戏机 / 电视盒子 / 手机平板 / 路由器 / 摄像头 / 办公电脑 / 未知设备，存进 `lan.json` |
| 「连接 xxx」 | 有配对令牌的走代理报状态；3389 开 `mstsc` 远程桌面（账号密码用我自己的，不破解）；445 开 `\\ip` 文件共享；80/443/5000 开管理网页；都没有就直说没有正规通道 |
| 「扫描并连接」 | 扫全网并逐个尝试上述通道，回报“可直接连上的 N 台：…；待处理 M 台：…” |

实测（本机 19*.16*.*.*/*，10 台邻居）：`分类局域网` 6.8 秒 → “局域网共 11 台，已按名称和服务分类…”；
`扫描并连接` 6.9 秒 → “可直接连上的 3 台：…管理网页可达、testbox[办公电脑] 代理已连接，可语音控制；待处理 8 台…”；
`连接testbox` → 走代理报状态成功；`连接不存在机器` → “还没发现不存在机器，先说扫描并分类”。
这两条要扫网（约 7 秒），所以和扫描一样走异步路径（先“好的，先生。”再报结果），不卡 UI。

同样把 `net use` 的 `text=True` 去掉（中文 Windows 输出是 GBK，会抛 UnicodeDecodeError）；
分类/连接也改用本机扫网助手（扫默认路由的那个 /24、排除代理 TUN，且把本机 IP 一并探测）；
端口探测每个主机内部并行（原来每台串行 11 个端口，每个 0.4 秒）；`连接` 分支对已配对代理改为“有令牌即可”；
「扫描并连接」的“已连接”措辞改成“可直接连上”（原来把“管理网页可达”也叫已连接，不准确）；
本机有多张虚拟网卡（1*.2*2.2*2.* 等）时只取默认路由那张，避免同一个代理被报两遍。

### v11：本地自我进化

在本机学，只存 `evolve.json`，不出网：

| 说法 | 作用 |
|---|---|
| 「以后我说 xxx 就是 yyy」 | 记成别名，之后说 xxx 直接按 yyy 办（本机秒答） |
| 「忘记 xxx」 | 删掉这个别名 |
| 「把 xxx 归为 电视 类」 | 改 `lan.json` 里该机器的分类，以后扫描按这个算 |
| 「进化报告」/「你学到了什么」 | 报开关状态、学会几个说法、最常用 3 个、还没学会本地处理的 3 个（并提示用“以后我说…就是…”教我） |
| 「开启自我进化」/「关闭自我进化」 | 开关（关掉后已学到的保留） |

实测：语音说「以后我说看时间就是现在几点」→ 日志 `fastpack(local) reply via local`，`evolve.json` 写入
`{"enabled": true, "aliases": {"看时间": "现在几点"}}`；再说「看时间」→ “先生，现在18点16分。”；「进化报告」→
“自我进化开，学会1个你的说法。最常用：现在几点(1次)”；「忘记看时间」后再问「看时间」→ 不再本地答（回落 Hermes）。
别名指向联网动作（如“找人”→ 扫描局域网）也验证过：同步路径返回 None → 异步路径解析别名后执行并答出扫描结果。
我整份覆盖会退回旧版且丢了 `allow_network`；这里是合并——原 `race_answer` 改名 `_race_answer_inner`，
新的 `race_answer(text, timeout, allow_network)` 保留学习逻辑并把 `allow_network` 传下去。`evolve.json` 已加进 `.gitignore`。

对 Muse v8 原版的修正：`arp -a` 输出是 GBK，Muse 的 `text=True` 解码直接抛 `UnicodeDecodeError`（已改成 mbcs 解码）；
探测改为并行（原来串行每台 1 秒）；本机 IP 用 `route print -4` 默认路由接口判断（这台机器默认路由走代理 TUN 198.18.0.1，
原来的 UDP-connect 取到的是 198.18.0.1，会扫错网段）；结果按名字去重。Muse 的 v8 脚本会把 fastpack.py 整个覆盖回旧版
（丢掉上面三处修复），所以这里是合并而不是覆盖。

- 提示词模板：`voice_prompt.txt`（`{{COMMAND}}` 是识别出的指令），改我就能改贾维斯的人设和纠错规则。
- 安全：说出的话在本机识别，只有识别后的文字会发给 Hermes；贾维斯自己播报时麦克风自动静音，不会被自己唤醒。
- 本机注意事项：这台机器的麦克风只有 **WDM-KS 内核流** 能出数据（MME/DS/WASAPI 全是 0 回调），所以程序启动时会自动
  探测可用设备并把序号写进日志；WDM-KS 是独占打开——**贾维斯开着语音控制时别的软件可能用不了麦克风**，可在托盘里
  关掉“语音控制 ‘贾维斯’（麦克风）”。`--status` 可以看选中的麦克风。
- 改设备/换模型：`--mic-device N`（写进 config 的 `mic_device`）；删掉 `models/vosk-model-cn-0.22` 就退回小模型。
- 首次启动加载大模型约 15 秒，之后才进入监听（日志里出现 `[voice-in] listening`）。

## 桌面操控权限（和 Codex 的电脑操作一样）

贾维斯不是只会开应用的“命令转发器”——我能**看屏幕、动鼠标、敲键盘**，走的是和 Codex/Skydive 同一层的电脑操控：

- 每条语音指令都会跑 `hermes -z`，我继承 Hermes 的 `cli` 工具集，其中 **`computer_use` 已启用**（cua-driver 0.76.3 在本机
  `AppData\Local\hermes\tools\cua-driver-0.76.3-win32-x64\`）。工具能力：截屏看屏幕、鼠标点击/拖动、键盘输入、滚动、
  切换和摆放窗口——就是 Codex 那套电脑操作。
- 验证过：`hermes -z "用 computer_use 截屏，告诉我最前面的窗口是什么程序"` 和走语音链路 `--simulate-voice "用桌面控制
  看看现在屏幕上最前面是什么程序"` 都能真的截屏并答对（日志 `voice reply in 83.9s`）。
- `voice_prompt.txt` 已经把权限写进去了：图形界面里的事（“屏幕上现在是什么”“点一下那个按钮”“在这个软件里输入……”
  “把窗口挪一下”“设置里打开深色模式”）先截图看清再动手，不要只描述步骤；能用终端更快完成的就走终端。
- 安全边界（写在提示词里）：删除/覆盖文件、发消息、付款、关未保存的东西这类不可逆操作先问一句“先生，确定要……吗？”；
  不输密码、银行卡号、验证码；失败就直说。
- 权限级别：以当前登录用户（非管理员）身份操作，**管理员（UAC 提权）窗口点不到**；要操控那种窗口，得用管理员身份
  启动 `run.py`。单次指令最长等 480 秒（GUI 多步任务会比纯终端慢，实测一次截屏问答约 84 秒）。
- 换/mock：`hermes tools list` 能看到 `computer_use` 是否启用；`hermes tools disable computer_use` 可一键收回这个权限
  （之后贾维斯就只剩终端/文件/网页这些工具）。

测试：

```bash
.venv\Scripts\python.exe tests\test_listener.py          # 离线喂 wav，验证唤醒/指令切分（PASS）
.venv\Scripts\python.exe tests\test_quiet_wake.py        # 小声+噪声下前端要把“贾维斯”救回来（PASS）
.venv\Scripts\python.exe tests\make_wake_wavs.py         # 重新生成测试用 wav
.venv\Scripts\python.exe run.py --simulate-voice "打开记事本"   # 跳过麦克风，直接走完整指令链路
```

## 运行

```bash
git clone https://github.com/qq996741212/jarvis-skydive.git
cd jarvis-skydive
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 语音识别模型（不进 git，约 1.4 GB 下载）：放到 models\ 下解压
mkdir models && cd models
curl -LO https://alphacephei.com/vosk/models/vosk-model-cn-0.22.zip
unzip vosk-model-cn-0.22.zip
cd ..

.venv\Scripts\pythonw.exe run.py            # 无控制台窗口
```

还需要：ffmpeg（`PATH` 里，或 `C:\Users\<你>\AppData\Local\hermes\tools\ffmpeg-*\bin\ffmpeg.exe`）和 `hermes` CLI（语音指令交给我执行）。

开机自启：把 `run.py` 的快捷方式（目标填 `.venv\Scripts\pythonw.exe`，参数 `run.py`，起始位置本目录）放进
`shell:startup`。

### 常用参数

| 参数 | 说明 |
|---|---|
| `--status` | 打印当前检测状态（是否在聆听、Skydive 进程、键鼠空闲）后退出 |
| `--remind-after S` / `--stop-after S` / `--countdown S` / `--snooze S` | 临时覆盖计时（不写入 config.json） |
| `--no-auto-stop` / `--no-speak` / `--no-greet` / `--no-monitor` | 本次运行关掉相应功能 |
| `--speak "文本"` | 启动后念一句（试音） |
| `--speak-and-exit "文本"` | 不启动界面，念完即退（探针） |
| `--simulate` | 假装 Skydive 在聆听（UI 测试提醒流程） |
| `--simulate-away` | 假装您离开了（配 `--simulate` 测自动停止） |
| `--no-voice` | 本次运行关掉麦克风语音控制 |
| `--simulate-voice "文本"` | 把文本当作说出的指令，走完整条链路（不用麦克风） |
| `--mic-device N` | 强制指定麦克风设备序号（写进 config） |

## 让 Skydive 使用说话条

在 ChatGPT → 设置 → 集成 → Skydive → 自定义指令里粘贴 `skydive-custom-instructions.md` 里的段落（中文/英文两版）。
Skydive 每次回复后会按 `Ctrl+Alt+J`、把要说的话打进 JARVIS 条、回车；看到 `● JARVIS SPEAKING` 消失再进行下一步。

## 配置

`config.json`：

| 键 | 默认 | 含义 |
|---|---|---|
| `voice_en` / `voice_zh` | `en-GB-RyanNeural` / `zh-CN-YunyangNeural` | edge-tts 声音（托盘可换，另有 Thomas/Sonia/Libby、云希/晓晓/云健） |
| `rate` | `-4%` | 语速微调 |
| `lang` | `zh` | Jarvis 自己的台词语言（提醒、问候、结果提示） |
| `greeting` | `true` | Skydive 启动时问候 |
| `remind_after` | `300` | 键鼠无操作且 Skydive 在聆听 → 弹出提醒（秒） |
| `stop_after` | `600` | 键鼠无操作达到该值且 Skydive 在聆听 → 自动停止倒计时（秒） |
| `countdown` | `30` | 自动停止倒计时（秒） |
| `snooze` | `900` | 点“继续聆听”后的静默期（秒） |
| `speak_reminder` | `true` | 提醒时念一句 |
| `auto_stop` | `true` | 走开后自动停止 |
| `monitor` | `true` | 是否监视 Skydive |
| `bar_position` | `bottomLeft` | 说话条位置：`bottomLeft` / `bottomRight` / `topCenter` |
| `voice_control` | `true` | 麦克风语音控制（唤醒词“贾维斯”） |
| `voice_followup` | `10` | 回答后免唤醒继续说话的秒数 |
| `wake_words` | `["贾维斯","小贾","jarvis"]` | 唤醒词列表（另有一组常见误识别写法内置） |
| `mic_device` | `null` | 强制 sounddevice 输入设备序号；`null`=启动时自动探测 |
| `mic_auto_gain` | `true` | 小声说话时自动抬电平（`MicFrontEnd`，见下）；关掉就退化成原始麦克风流 |
| `mic_agc_target` | `0.09` | 自动增益的目标 RMS（占满量程比例，约 -21 dBFS）；正常音量不动，只抬小声 |
| `mic_agc_max` | `20.0` | 旧键（没写 `mic_level` 时用）；现在上限由 `mic_level` 换算 |
| `speaker_volume` | `100` | **贾维斯的音量**（0–100）：只压他自己播报的音量（mp3 走 MCI `setaudio`，wav 走 ffmpeg 压一份副本），不动系统音量 |
| `speaker_gain_db` | `8.0` | TTS 原始输出偏轻（@12% 语速 mean 约 -27 dB），播前统一用 ffmpeg `volume=+8dB,alimiter` 抬亮再缓存；`0` = 原声。实测峰值 0.41 → 0.96 |
| `duck_others` | `true` | **声音置顶**：开口前把正在出声的其它程序（网易云/浏览器/抖音…）音量压到 `duck_level`，说完立刻还原；状态存 `cache/duck_state.json`，中途被杀下次启动会还原 |
| `duck_level` | `22` | 压到的百分比（实测 1.0 → 0.22，播完回 1.0） |
| `mic_level` | `50` | **我的音量 / 麦克风灵敏度**（0–100）：换算成自动增益上限 `2 + level×0.38` 倍（0→2×，50→21×，100→40×），越大越能听到小声 |
| `mic_denoise` | `true` | 谱减降噪（先压掉稳态本底噪声，再自动增益，喂 Vosk 前） |
| `asr_engine` | `whisper` | 语音识别引擎：`whisper`（faster-whisper，方言口音/普通话都更准）或 `vosk`（旧引擎） |
| `whisper_model` | `medium` | whisper 模型：`medium`（1.5 GB，本地在 `models/whisper/medium/`）；`small` 更快但「浏览器」会听错 |
| `whisper_device` / `whisper_compute` | `cuda` / `float16` | 3060 Ti 上 0.2–0.7 秒一句；没有 CUDA 就自动退 CPU int8（约 4 秒一句） |
| `whisper_prompt` | `null` | 识别偏置提示词（唤醒词+常用指令），`null` 用内置那份 |
| `voice_fast_answers` | `true` | “现在几点/今天几号”等直接本地答，不走 Hermes（毫秒级） |
| `voice_lean` | `true` | Hermes 调用走精简模式：`--ignore-rules`（不注入规则/记忆/技能）+ 限定工具集 |
| `voice_toolsets` | `terminal,file,web,computer_use` | 精简模式下启用的工具集（加上 `computer_use` 才有桌面操控） |
| `voice_model` / `voice_provider` | `deepseek-flash` / `deepseek` | 语音指令默认用的模型与 provider（改成 `null` 就用 Hermes 默认模型）；实测 deepseek-flash 约 7 秒，megaseek 约 30–70 秒，所以快的放默认 |
| `voice_fallback_model` / `voice_fallback_provider` | `null` / `null` | Hermes 层面的第二 provider（已弃用 megaseek：实测 20 秒+）；留空即不启用 |
| `kilo_fallback` | `true` | 主线路全挂时的免费备胎：Kilo Gateway 匿名通道（不用 key，只有 `:free` 模型） |
| `kilo_base` | `https://api.kilo.ai/api/gateway` | Kilo Gateway 地址（匿名请求**不要**带 Authorization 头，带假 key 会 401） |
| `kilo_models` | `["upstage/solar-mini-4-5-free", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free", "kilo-auto/free", "reflection/beam-contributor"]` | 备胎按顺序试的免费模型（限流 429 就换下一个） |
| `voice_ack` | `true` | 慢的时候才垫一句调皮话（默认不再说“好的，先生。”）：指令发出后先安静，等过 `voice_ack_delay` 还没答案才说一句（随机挑） |
| `voice_ack_delay` | `3.0` | 等多久（秒）才开口打圆场；答得快于这个时间就一句都不插 |
| `voice_ack_text` | `null` | 写了一句固定开场白 → 恢复老行为：指令一发出立刻说它；`null`=用“等久了才调皮一句” |
| `voice_fastpack` | `true` | 本地快答包（时间/桌面/算数/备忘/开应用/天气…），命中就不走 Hermes |
| `voice_direct` | `true` | 聊天类问题（不含“打开/删除/屏幕…”等动作词）直连 DeepSeek API 流式回答，逐句朗读，首句约 2–3 秒 |
| `voice_direct_base` | `https://api.deepseek.com` | 直连流式通道的 base_url（key 取 `DEEPSEEK_API_KEY`） |

### 推理时间：还能再快吗

实测（本机，deepseek-flash）：

| 路径 | 首句可听到的时间 | 说明 |
|---|---|---|
| hermes -z | 4–7 秒（回答 3 句时 4.3 秒才出整段） | ①进程启动约 1.4 秒 ②提示词 5305 token（其中 5120 走缓存）+ 工具 schema 预填充 ③`hermes -z` **不流式**，整段输出才打印 |
| 直连 API 非流式 | 2.4–3 秒（冷启动 10 秒） | 省掉进程启动和 hermes 包装 |
| 直连 API 流式（现采用） | **首 token 2.0 秒**，整段 2.2 秒 | 逐句推给 TTS，第一句一到就开播 |

所以现在 jarvis 分成三条路：
1. **本地快答包 / 时间日期**：毫秒级，不联网（原样）。
2. **直连流式聊天**（`voice_direct`）：指令里没有动作词（打开/删除/屏幕/设置/文件/天气…）时，直接 `POST https://api.deepseek.com/chat/completions`（`stream: true`），
   每收到一个句号/问号就 `voice_sentence` 入队开播；配 1.9 秒的“好的，先生。”填空，首句基本无缝接上；失败自动回落 hermes。
   动作词判定见 `JarvisApp._TOOL_HINTS`（宁严勿松：误判为“要工具”只是慢几秒，误判为“不要工具”就会答“我做不了”）。
3. **hermes -z（带工具）**：要开应用/点屏幕/改文件这类才走，延迟 6 秒–2 分钟不等（看工具调用次数）。

顺手修了 `voice.py` 的集流体：多条排队时不再在句子之间报 idle（徽标不闪、防止“接着说”窗口提前打开）。
没效果的尝试：`--reasoning none/minimal` 没降延迟（4.7–6.7 秒，纯噪声）；少开工具集也没显著差别（5305→更少 token 但 API 侧命中缓存了）。

### 本地内核 jarvis-brain（Qwen3-1.7B + LoRA，Ollama）

`jarvis/fastpack.py` 里有 `BRAIN_MODEL = "jarvis-brain"`（环境变量 `JARVIS_BRAIN_MODEL` 可覆盖，置空即关闭），
`brain_answer(text, system=…)` 走 Ollama `http://127.0.0.1:11434/api/chat`，**必须带 `"think": false`**（Qwen3 默认先思考，140 token 会被思考吃光、正文为空）。
`app.py → _ask_fast` 顺序：本地快答包 → **jarvis-brain（仅聊天类）** → DeepSeek 直连流式 → hermes 带工具 → Kilo 免费备胎。配置项 `voice_local_brain`（默认 true）。

- 全流程在 `C:\Users\li\jarvis-brain`（详见那里的 README.md）：484 条对话 → LoRA r=16/alpha=32、3 epoch、283 秒、loss 1.74
  → merge → f16 GGUF 3.44 GB → Q4_K_M 1.03 GiB（1,107,414,624 字节）→ `ollama create jarvis-brain -f Modelfile`。
- 实测：`brain[jarvis-brain]: reply in 0.08–0.17s`（热态首字 0.01–0.05s，223 token/s），`ollama ps` 100% GPU，显存 1.6 GB；冷启动加载 2.9s。
- 人设：称呼先生、≤3 句、先结论；删除/付款/对外发送只问“确认吗”，没确认绝不说“已发送/已删除/已付款”（训练 SYSTEM 里写死了这一条，5 次采样 25/25 合规）。
- 局限：模型不知道当前时间和天气，会编；贾维斯里时间和天气由本地快答包先答，不会问到我。
- 登录自启：启动文件夹里的 `JarvisBrain-Ollama.lnk` 隐藏运行 `ollama serve`；用户 PATH 已加 `C:\Users\li\jarvis-brain\tools\ollama`。
- 底座 Qwen/Qwen3-1.7B 是 Apache-2.0，署名见 `C:\Users\li\jarvis-brain\NOTICE.md`。

### v13 合并说明：快答包不换，只取速度补丁

脚本自带一份 `fastpack.py`（754 行、31.6 KB，base64 内嵌）。逐行对比后比我们的**更旧**：没有
`allow_network`、没有 mbcs 解码 `arp -a`、没有剪贴板 ctypes 严格原型、没有局域网 `_discover/_subnet_sweep`
和「扫描并连接」，时间分支也没收同音字。所以**不覆盖**，我们的 `jarvis/fastpack.py`（338 字节数据包）原样保留。

真正有用的补丁（已按我们的结构改写后合入）：

| v13 补丁 | 我们的实现 |
|---|---|
| 采集块 50ms → 20ms | `listener.py` `blocksize=max(256, sr // 50)` |
| 唤醒后等 6 秒 → 1.5 秒 | `_deadline = time.monotonic() + 1.5`（唤醒后 1.5 秒无后续就当作“只喊了名字”） |
| 常用短句不等整句结束就派发 | `EARLY_PHRASES = (现在几点, 今天几号, 星期几, 桌面有什么, 桌面几个文件, 内存还剩多少)`；partial 里一出现就 `_dispatch`，并 `rec.Reset()` 吞掉这一句的 final（避免重复执行） |
| TTS 直接播 mp3（跳过 ffmpeg） | `voice.py` `_render` 直接返回缓存的 `.mp3`，`_play` 用 MCI `type mpegvideo`；旧的 `.wav` 缓存仍可用。实测 `mode during mp3 playback: playing` |
| UI 泵 60ms → 16ms | `root.after(16, self._pump)` ×2 |
| 语速 +8% → +12% | `config.json rate` |
| 短提示词 | `voice_prompt.txt` 2228 → 1020 字节（保留：称先生、1–2 句口语无 Markdown、先做后答先结论、核实再下结论、不编造、工具含 computer_use、花钱/删除/发送先确认、同音错字按意图理解） |

没采纳的：v13 的 `_ask_fast` 里再播一句“在，先生，马上办。”——我们已经有 `voice_ack`（“好的，先生。”）在
指令一进来就播，不重复；`rate=+12%` 会换缓存键，启动时 prewarm 会重新合成那几句问候。

实测（重启后，扬声器 60–65% 音量播 TTS 模拟说话）：
- 「贾维斯」→ `wake (partial)` … 0.6 秒后 `wake only`（原来要等 6 秒）；
- 接着「现在几点了」→ `early dispatch: 现在几点` → 本地时间答案，没有再出现第二条 `command:`（无重复派发）；
- 「贾维斯，现在几点了」整句 → 唤醒命中后本地毫秒级回答。

### 唤醒不灵时看哪里（v3 实测记录）

用户反映“呼叫没反应”，日志里 42 分钟没有任何 `wake` 行。复现发现两个原因，都已修：

1. **麦克风增益 90%** → 启动时自动把当前麦克风输入音量拉到 100%（`_boost_mic()`，日志 `mic gain raised`）。
   实测：35–45% 扬声器音量播“贾维斯”能唤醒；30% 及以下单喊“贾维斯”Vosk 直接不出字（硬限制，只能靠近说）。
2. **低音量时 Vosk 丢掉首字**：35% 时“贾维斯”被识别成“维斯”。`WAKE_RE` 现在把首字设为可选
   `(?:贾|假|加|嘉|佳|家|瓦)?(?:维|为|伟|威|微|唯|围|纬|雷)(?:斯|师|思|丝|司|士|死|肆|四)`，
   并收 `贾维/小贾/阿维/jarvis` 等；`config.json → wake_words` 也会被原样当作唤醒词。
3. 诊断日志：`[voice-in] heard (no wake): …`（没命中的整句，2 秒节流）和 `near wake? partial: …`（含近似音的部分结果）。
   下次再没反应，先看这两行：完全没有 → 声音没进麦克风；有文字但没命中 → 唤醒词表要加词。
4. 语音识别同音字（“现在几点”→“精彩极点”）：`_direct_system`/`_ask_kilo` 提示词明确要求按最合理意图理解；
   `fastpack` 的时间分支把“精彩极点/现在极点了”等口语误识别也收进来了。
5. **小声说话听不到**（补做）：Vosk 的输入电平太低就不出字，实测（TTS 人声按 dBFS 衰减 + 本机录的
   -38 dBFS 房间本底噪声）原始麦克风流在 **-42 dBFS** 就丢掉“贾维斯”，只剩“现在 几点”。现在 `listener.py`
   在喂 Vosk 之前加了一段 `MicFrontEnd`：
   - **谱减降噪**：320 点 FFT / 10 ms 跳（sqrt-hann OLA，hop=N/2 严格可重构），逐频点 Wiener 增益
     `1 - 1.0*噪声/P`，下限 0.3，时间/频率平滑；噪声谱只在“像噪声”的帧里慢更新。
   - **自动增益**：20 ms 块 RMS 追 0.09（约 -21 dBFS），上限 20 倍，正常音量增益保持 1.0 不动，
     静音（< -62 dBFS）不放大；块内线性斜坡。
   - 实测：**-44 dBFS 起裸流丢唤醒词、开前端能听回“贾维斯 现在 几点”**（离线 `tests/test_quiet_wake.py`，
     白噪声 -38 dBFS、seed=13 时裸流=“哪 几 种” → 前端=“贾维斯 现在 几点”，电平抬 8.4×）；
     真机回环（100% 音量播 TTS）：关前端只得“现在 几点”，开前端 `wake (partial): 贾维斯 精彩` 并派发指令。
   - 日志出现 `[voice-in] mic boost x7.1 (输入音量偏低)` 就说明正在给小声抬电平；关掉用
     `config.json → mic_auto_gain: false`（或 `mic_denoise: false` 只保留增益）。
   - 另外注意：WDM-KS 裸流不走 Windows 音量/增强节点，所以 `_boost_mic()`（拉到 100%）和系统“麦克风加强”
     对这条流基本无效——灵敏度只能在这条软前端上调。

### 备胎：Kilo Gateway 匿名免费通道（不用 key）

主线路（deepseek 直连 / hermes）都失败时：

- **聊天类**（不含动作词）：`_ask_kilo()` 走 `https://api.kilo.ai/api/gateway/chat/completions`，`stream: true`，
  不带 Authorization 头，按 `kilo_models` 顺序试，逐句流式朗读；全挂才说“连不上大脑”。
- **动作类**（“把音量调到…”）：Kilo 没有工具，不会假装做——直接说“执行通道出了点问题，我这会儿没法操作电脑。”
- 实测（`--simulate-primary-fail` 把两条主线路都弄坏）：「用一句话介绍长城」→ `direct stream failed` → `kilo[upstage/solar-mini-4-5-free]: first sentence in 4.4s`；
  「把系统音量调到百分之三十」→ `hermes failed in 2.1s` → 道歉语（已渲染成 wav 确认播出）。
- 免费模型实测（`C:\Users\li\test_fast_free.py kilo`，15 个 `:free` 模型）：`upstage/solar-mini-4-5-free` 最稳最快（首字 1.6–5.4 秒，支持工具调用），
  `particle-ai/particle-1:free` 单次最快但很容易 429，`kilo-auto/free` ~6 秒，推理型 nemotron/flint 只吐思考不给正文，
  其余几个 400/429/503。免费通道额度按 IP 算、没公布数字，提示词可能被上游记录用于训练——别发敏感内容。

### 语音 API：两个 provider（deepseek 付费 / MegaSeek 免费中转）

- **deepseek / deepseek-flash**（默认）：`DEEPSEEK_API_KEY`，实测简单问答约 7 秒。
- **megaseek / deepseek-v4.1-flash**（备胎）：`MEGASEEK_API_KEY`（`msk-` 开头），base_url `https://api.megaseek.dev/v1`。
  我在 Hermes 的 `config.yaml → providers.megaseek` 里已配好，key 在 `%LOCALAPPDATA%\hermes\.env`。
  - 免费档：每天 1 亿 token，**北京时间 08:00 重置**；限速 10 请求/分钟、3 并发。响应头直接带额度：
    `x-quota-limit: 100000000`、`x-quota-used`、`x-quota-remaining`、`x-quota-reset`（unix 秒，即 08:00 CST）。
  - 重新注册（key 失效时）：打开 megaseek.dev → 临时邮箱注册（密码单独设）→ 进 dashboard → 创建一个 `msk-` 开头的 key →
    填进 `%LOCALAPPDATA%\hermes\.env` 的 `MEGASEEK_API_KEY=`（行尾不要留空格），
    `hermes -z "Reply OK" --ignore-rules -t terminal -m deepseek-v4.1-flash --provider megaseek` 验证。
  - **我是推理模型**：裸问一句 “OK” 也要 12–20 秒（`reasoning_tokens` 25–80），带管家提示词 30–70 秒，`reasoning_effort`
    调到 none/low 也降不下来多少 → 所以默认用快的 deepseek-flash，MegaSeek 当备胎。
  - **第三方中转站，不是 DeepSeek 官方**：别传敏感内容，别买我的付费 Pass。注意 Cloudflare 会挡 Python 默认 UA
    （403 `error code: 1010`），自己写请求时要带 `User-Agent`（Hermes 自带没问题）。

## 怎么判断 Skydive 的状态（以及局限）

- **在聆听**：读 `HKCU\…\CapabilityAccessManager\ConsentStore\microphone`，看是否有 Skydive / OpenAI 相关进程的
  `LastUsedTimeStart` 非零且 `LastUsedTimeStop` 为零（即麦克风正被占用）。不需要任何额外权限。
- **启动问候**：`Skydive.exe` 进程出现（我在 `OpenAI.Codex_<…>` 包目录 `app\resources\skydive\` 里）视为“正在连接”。
- **工作/空闲**：无法像 macOS 那样读 Skydive 面板，所以用**键鼠空闲时长**代替——Skydive 在操作时会注入输入、
  你操作时也会重置空闲，所以“空闲”同时意味着 Skydive 没事干。`remind_after` 同时也充当“你还在用电脑”的门槛。
- **局限**：安静地不操作键鼠、只说话让 Skydive 干活时，可能被误判为空闲（提醒会弹，但 30 秒用户活动宽限 / 自动停止要
  键鼠真的长时间无操作，误伤概率低）。`--status` 可随时核对检测结果。
- 停止后焦点会还给原窗口；Skydive 的 `Esc Esc` 行为以官方文档为准（macOS 文档写的，Windows 版实现相同）。

## 测试

```bash
.venv\Scripts\python.exe tests\hotkey_probe.py "Good evening, sir."   # 走真实热键，校验焦点切换
.venv\Scripts\python.exe tests\screen_probe.py                        # 说话条 / 徽标 / 停止的像素校验
.venv\Scripts\python.exe tests\win_probe.py <pid>                     # 列出进程的顶层窗口
.venv\Scripts\python.exe run.py --simulate --simulate-away --remind-after 2 --stop-after 3 --countdown 2
```

日志：`jarvis.log`。

## 文件

```
run.py                     启动入口
lan_agent.py               LAN 代理（其他自己的机器上装：/hello 发现 + /cmd 令牌鉴权白名单）
voice_prompt.txt           语音指令交给 Hermes 时的提示词模板（{{COMMAND}}）
models/                    Vosk 中文模型：vosk-model-cn-0.22（大，首选）+ vosk-model-small-cn-0.22（备用）
jarvis/app.py              主程序：状态机、托盘、HUD（说话条/徽标/提醒面板）、语音指令调度
jarvis/listener.py         麦克风 → Vosk 流式识别 → 唤醒词/指令切分 → 回调
jarvis/voice.py            edge-tts + ffmpeg + MCI 播放（可停止、可排队、可预渲染）
jarvis/watcher.py          麦克风占用注册表读取、Skydive 进程检测
jarvis/winutil.py          Win32：前后台窗口、焦点、SendInput、进程、单实例互斥
jarvis/hotkeys.py          RegisterHotKey 热键线程
tests/                     探针（热键、像素、窗口、监听状态机）
reference/                 上游 macOS 项目副本（仅参考，MIT）
```
