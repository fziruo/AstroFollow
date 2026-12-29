# 接入自己的调度器

一次仿真只需要场景和一串合法答复。仿真器检查承诺是否可执行并更新资源，外部调用方决定何时曝光、压缩、下传或等待。没有默认选择、价值排序、随机破平或后台自动传输。

## 1. 选择接入方式

**同一 Python 进程。** `simulate(scene, decide)` 校验并复制场景，每遇到非空菜单就调用一次 `decide(view)`。返回值是完整轨迹。下面使用手写记录演示调用约定。换成自己的回调时只需保留输入输出协议。

~~~python
from pathlib import Path
from astrofollow import simulate, verify, metrics
from astrofollow.exchange import parse, read

scene = read("examples/survey.json")
records = iter(Path("examples/first.jsonl").read_text(encoding="utf-8").splitlines())

def decide(view):
    reply = parse(next(records))
    assert reply["decision_id"] == view["decision_id"]
    return reply

trace = simulate(scene, decide)
assert next(records, None) is None
verify(scene, trace)
print(metrics(scene, trace)["on_time"])  # 3
~~~

**独立进程。** 让你的程序启动子进程，将其标准输出、标准输入分别接入读取端、写入端。终端也可手动逐行回答。

~~~sh
python -m astrofollow run examples/survey.json --interactive -o runs/live.json
~~~

1. 读一行 UTF-8 JSON。`schema` 为 `astrofollow.view/v1` 时，读取 `options` 和 `conflicts`，写入一行答复并立即刷新。调用端的调试日志应与通信管道分开。
2. 重复读写，直到收到 `{"type":"result","result":{...}}`。最后一行无需答复，不必关闭输入才能收到。指定 `-o` 时也会收到此行，磁盘上只保存内层结果。
3. 检查子进程退出码。非法答复、缺失答复或输入有误会中止执行，诊断写入标准错误。输出文件在完整执行和核验成功后替换，不用输入文件作为输出路径。接口为阻塞式，进程超时与重启由调用端控制。

可运行的双向通信示例见 [test_external_client_reads_each_view_before_answering](../tests/test_exchange.py)。客户端只向仿真器发动作编号和可选唤醒时间。外部求解器可以保留在独立的可执行程序、环境或私有工程中。这里没有远程服务或代码上传功能。

**固定答复。** `replay(scene, replies)` 接收字典迭代器。CLI 的 `--replay` 接收 JSON Lines 文件，每次决策恰好一行，空行、多余记录或漏答均报错。`recorded(trace)` 按决策顺序提取答复。`extract` 会先核验。改选后时钟和可选动作可能变化，原记录的后缀未必能继续用。

## 2. 已准备好的场景

可复制 [survey.json](../examples/survey.json) 修改。原始 TLE 输入另走 [prepare](geometry.md)，自行算好的可见性可直接使用以下格式。`validate` 用于检查结构、数值和待机可行性，不要求每个请求都能得到满足。

| 字段 | 约定 |
| --- | --- |
| `schema` / `run_id` | `astrofollow.scenario/v1` 与调用方指定的运行标识。基本 ID 使用 1 到 96 个 ASCII 字母、数字、短横线或下划线。 |
| `epoch_utc` / `horizon_ms` | UTC 起点如 `2024-01-01T00:00:00Z`。之后的时刻和时长均为相对起点的整数毫秒。所有日历按时间升序，无重叠，位于时域内，采用左闭右开区间。 |
| `acquisition_ms` / `continuation_ms` | 捕获或重新捕获的耗时、同星同站同过境不中断的续传耗时。后者不大于前者。由无线回到观测也计捕获耗时。 |
| `lookahead_ms` | 从决策到实际曝光或发射开始的最大提前量，含准备和等待。若小于捕获时间，首次下传无法进入菜单。设为零仅适用于无需提前准备的动作。 |
| `satellites` | 按卫星 ID 索引。每星有 `role`、`capacity_kb`、`sunlit`、`power`、`attitude` 和 `processor`。光照日历以外视为阴影。功耗与姿态字段见[物理模型](physics.md)。 |
| `processor` | 无处理能力时填 `null`。否则给出整数速率 `rate_kb_s` 或 `rate_kb_min`，二选一。体积比 `size_ratio` 在 (0,1] 内，保真系数 `fidelity` 在 [0,1] 内。50 MB/min 可直接填 50000 kB/min。 |
| `stations` / `links` | 每个站有一条接收通道，`reserved` 表示外部预占。链路数组每条含 `sat`、`station`、`rate_kb_s` 和 `windows`。每对端点至多一条。 |
| `requests` | 观测请求数组，可为空。相同天体事件可对应多条请求。 |
| `metadata` | 可选的 JSON 对象，参与场景摘要，不发送到在线视图。 |
| `extensions` | 可选的[大视场与引力波模块](coverage.zh-CN.md)。`fields` 和 `gw` 可单独或同时启用，各自引用不同的请求。 |

名称中的 `kb` 表示十进制千字节 kB，`rate_kb_s` 表示 kB/s。数据量和速率为正整数，传输与处理时长向上取整到毫秒，压缩后的数据量向上取整到 kB。

| 请求字段 | 含义 |
| --- | --- |
| `id`、`source_class` | 唯一请求 ID 与源类别。可选 `event_id` 和非负 `priority` 供调用方使用。内核不按类别或优先级分配任务。 |
| `ra_deg`、`dec_deg`、`roll_deg` | 固定指向，赤经在 [0,360)，赤纬在 [-90,90]，滚转在 [-360,360]，单位为度。 |
| `release_ms`、`close_ms` | 最早可知时刻、曝光最迟结束时刻。告警前无权预约。关闭后允许继续处理和交付。 |
| `exposure_ms`、`exposure_w`、`volume_kb` | 一次曝光时长、每星曝光附加功率、每颗参与卫星生成的原始产品大小。 |
| `visits`、`gap_ms` | 要求的访问次数、前一次曝光结束至下一次曝光开始的最小间隔。 |
| `teams`、`visibility` | 每个子数组是一个合法星组，组内同时曝光，组间为可选关系。可见日历恰好覆盖所有参与星。`role` 是标签，角色组合约束由场景提供方落实到 `teams`。 |
| `ttl_ms` | 每次曝光结束至相应产品交付的期限。等于截止时刻送达算按时。超时后不会自动释放存储。 |

## 3. 在线快照与答复

启用天区扩展时，`view.extensions` 只包含当时已发布的目标和定位图信息。候选曝光可带 `fields.targets` 或 `gw.marginal_probability`。仿真器按同一批已完成的曝光计算每个候选的预期覆盖，仍保留零增量选项。多个候选可能覆盖同一区域。答复格式保持不变。终局 `result.extensions` 包含归属和覆盖明细，`metrics` 中的 `extensions` 仅含各模块汇总。

快照带有 `run_id`、`decision_id`、`epoch_utc`、`now_ms`、`horizon_ms` 与公开设备、准备耗时和日历。`requests` 只含已发布的请求，另给出 `completed` 和 `earliest_ms`。`products` 包含已生成产品。`running` 列出未结束的承诺，含等待实际开始的预约。`last_platform` 是每星最后承诺的平台活动，可能仍在进行。`charge_wh` 和 `used_kb` 是当前电量和已用存储。站点的 `reserved` 只含外部占用，本次已承诺但未完成的下传见 `running`。

`options` 以 ID 排序，每项给出种类、时间和资源。`conflicts` 列出不能同批提交的 ID 对。使用本轮收到的 ID，不依赖其拼接规则。同一 ID 可在不同决策重复出现。下面是双星样例的首个答复。

~~~json
{"run_id":"synthetic_orbit","decision_id":"1@0","select":["obs/PULSE/A+B"]}
~~~

- `select` 可包含多个兼容动作，顺序不影响提交。整批复查平台、请求、处理器、产品、地面站和叠加电量。冲突会拒绝整批。无法自行改写时间、大小或成员。
- `select: []` 表示本轮等待。可附加 `wake_ms`，指定相对历元的毫秒数，必须严格晚于当前且不超过时域终点。它只增加一个重查点，早到事件仍会触发决策。菜单为空时无需回答。
- `expose` 使用可见区间交集，并考虑已承诺工作、姿态转换、重访、存储和能量。至少一名成员当前空闲才可预约。允许其他成员先完成已有承诺。平台一旦预约，不能再向准备前的间隙插入别的任务。
- `process` 立即在本星单路 CPU 启动，只适用于完整、从未发送、未经处理的产品。可以和曝光或另一产品的下传并行。压缩结束才释放节省的空间。
- `transmit` 需要本星平台当前空闲。准备阶段只占卫星，发射区间才占站点。每段发送受剩余量、站点空隙和电量限制。结束时释放本段空间，末段完成才计交付。若发生等待、换站、过境中断或插入观测，后续需重新捕获。

同一时刻先结清已结束活动，再发布新请求，最后产生一次快照。时域终点只结算。决策时钟包括窗口及其提前边界、发布、重访、承诺结束和外部唤醒，有待办事项时最长每 60 秒重查。菜单按各星组或产品与链路组合给出候选，采用窗口内最早可尝试的开始时刻。它没有穷举连续时间内所有可能起点和分段长度。比较不同方法时应锁定同一输入、时钟与版本。

同一产品可有多个接收时段。首次可行分段沿用无后缀的 ID，后续可行分段用 `@开始毫秒` 区分。每个时段仍只能选择该时段给出的发送量。相邻的两条接触记录按不同过境处理，同一次过境的连续片段应事先合并。曝光也要完整落在各参与者的单一可见区间内。

## 4. 轨迹与评测

`astrofollow.result/v1` 保存 `scenario_sha256`、`decisions`、`actions`、`products`、`summary`、`energy`。`at_ms` 是预约时刻，`start_ms` 是实际曝光、处理或发送的起点。`event` 按承诺顺序编号。等待也写入决策日志。`verify` 在[独立核验](audit.md)后精确重放全部答复。

`metrics(scene, trace)` 对已核验记录报告请求、访问、产品三个口径。联合观测完成一次访问，可能生成多份产品。`complete_on_time_visits` 只计算全组产品均按时的访问。首次响应从发布算到首次曝光开始，交付时延从曝光结束算到全部送达。分母为零返回 `null`。站点利用率的分母为扣除外部预占后的接触窗口并集。平台利用率计实际准备、曝光和发射时长，CPU 单独统计。

自定义科学评分可作为外部函数接收 `scene, trace, metrics(scene, trace)`，在 `verify` 成功后调用。自行记录评分版本。终局数据含未观测请求的汇总，不应反馈给同一次在线决策。Python 回调的深拷贝防止误改状态，无法隔离同进程代码或文件权限。严格在线测评需由调用方隔离场景文件、随机种子和未发布信息。共享答复和轨迹仍可能暴露选择偏好。
