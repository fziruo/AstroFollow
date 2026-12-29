# 独立核验执行轨迹

在提交实验结果或比较不同调度器之前，可以用输入场景和结果 JSON 检查资源约束、产品交付及统计口径。核验过程无需加载调度器，也无需重新生成轨道。如果使用几何后端，传入仿真实际使用的窗口场景。

在项目根目录先生成一次运行结果，再分别做物理核验和精确回放。

```sh
python -m astrofollow run examples/survey.json --replay examples/first.jsonl -o runs/first.json
python -m astrofollow audit examples/survey.json runs/first.json
python -m astrofollow verify examples/survey.json runs/first.json
```

已有相同结构的文件时，可从 Python 直接调用核验器。

```python
import json
from pathlib import Path
from astrofollow.audit import audit

scenario = json.loads(Path("examples/survey.json").read_text(encoding="utf-8"))
result = json.loads(Path("runs/first.json").read_text(encoding="utf-8"))
report = audit(scenario, result)
print(report)
```

参数 `result` 为完整的 `astrofollow.result/v1` 对象。若通信层给结果添加外层信封，请先提取内部结果。成功时返回 `ok=True` 及决策、活动、产品数量。失败时抛出 `ValueError`。建议保留原始输入和失败记录，定位第一个不一致处。

## 两种顺序都要查

**决策顺序。** 检查场景版本、运行编号和规范化场景摘要。等待也属于决策。按批次核对时刻、编号、可选与选中 ID、先前承诺和逐项活动编号。同批动作不能争抢同一个平台、处理器、产品或观测请求。联合曝光至少有一颗星当前可用，允许其余成员先完成已承诺的活动，但转向必须有足够时间。

**执行顺序。** 按实际区间复算接触与站点预约、曝光可见性、重访、处理、下传、能源和存储。所有区间左闭右开。前一项可以在后一项开始的时刻结束。每次联合曝光对所有成员使用同一曝光区间，并且分星记录转向、耗电和产品。

例如，当前有 4 kB 数据，下一次曝光将再生成 4 kB，同批提交的压缩预计节省 2 kB。即使曝光结束时净占用可能只有 6 kB，也不能在容量 6 kB 的卫星上提前使用同批尚未承诺的释放量。若压缩已在更早的决策中获准，而且将在曝光结束前或同刻完成，则可计入释放量。

## 阈值与核算

- 姿态转移使用与仿真相同的 `slew_ms`。核验器独立检查起止、相邻承诺、无线接续和准备时长。卫星准备天线只占卫星，实际发射时才占地面站。
- 以每份产品的生成量为起点，累计压缩释放量、已发送量及剩余量。分段传输按实际时长和速率检查。只有最后一个分段到站才算交付，交付等于截止时刻算按时。逾期未传完的产品仍占用存储。
- 以每颗星的初始电量为起点，合并日照、转向、曝光、CPU、下传的所有边界，独立前向积分至仿真终点。每段将净功率乘毫秒数后除以 3,600,000 得到 Wh，并按电池容量截断。各边界均检查负电量与轨迹值，容差为绝对值 1e-9 Wh。没有动作的卫星也参与核验。
- 重新统计每项请求的访问数、生成产品数、送达数、按时数和剩余 kB，包括完全未观测的请求。联合观测一次访问可能生成多份产品。

## 如何解读统计

用 `metrics` 汇总已核验的结果。它会额外检查整次仿真的数据量守恒，以及各站接收总量与产品已发送总量是否一致。完整的字段、时序和可行性检查由 `audit` 完成。

```python
from astrofollow.metrics import metrics

audit(scenario, result)
stats = metrics(scenario, result)
print(stats["station_totals"], stats["by_team_size"])
```

| 字段 | 统计口径 |
| --- | --- |
| `generated_kb` | 所有实际生成的原始产品总量。等于 `compression_saved_kb + sent_kb + pending_kb` |
| `processed` | 完成处理的产品数，含未送达产品。按时送达的处理件和原件分别计入 `on_time_processed` 和 `on_time_raw` |
| `pending_expired_kb` | 截止时刻小于或等于仿真终点的未交付产品剩余量。已发送的部分、压缩节省量和已逾期送达的产品均不计入 |
| `stations[站名]` | `available_ms` 取本站各卫星接触窗口的并集，再扣除外部预占。实际发射时间计入 `used_ms`，包括部分传输的接收量计入 `sent_kb` |
| `station_totals` | 跨站累加可用时长、实际使用时长及接收量。`utilization` 为总使用时长除以总可用时长。不同站并行时各自贡献接收时长。分母为零时返回 `null` |
| `by_team_size` | 按每次曝光实际参与的卫星数分组，只列发生过的组别。键是人数的十进制字符串。每组报告访问数 `visits`、整组按时数 `complete_on_time_visits` 和整组按时率 `complete_on_time_rate` |

例如，`by_team_size["2"]["on_time_histogram"]` 为 `[1, 3, 2]`，表示 6 次双星观测中，分别有 1、3、2 次收到了 0、1、2 份按时送达的产品。整组按时率为 2/6，按时产品比例为 7/12。前者适合评估必须拿到全部成员数据的任务。

## 核验范围

核验器不调用仿真引擎、策略或候选生成器。它共享输入模式、摘要函数及姿态转移函数。它接受给定的可见窗口和光照表，检查已记录动作的物理可行性与结果的一致性。场景摘要用于发现输入差异，无法证明记录来源。

选项 ID 的排序、唯一性以及选中项与动作的对应关系会被核对。若要确认所有未选项、全部决策机会、菜单规定的最早开始时刻或能量限制下的最大分段量，需要用相同版本的引擎和原始答复做精确回放，再比较完整输出。两种核验均不评价调度方法的最优性。
