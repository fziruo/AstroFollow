# AstroFollow

**天基时域天文观测与数据交付仿真器 · 0.4.0 · MIT**

[English](README.md) · [版本变更](CHANGELOG.md) · [模型与验收](docs/acceptance.md) · [调度接口](docs/protocol.md)

收到点源告警之后，哪些卫星能赶到、能否同步曝光、何时可以重访、数据能否在截止前送到地面？AstroFollow 从场景和外部决策计算这些结果，同时记录卫星电量、存储、星上处理和地面站占用。程序只输出结构化数据和文本。调度算法与科学评分由使用者自行提供。

## 一张图能完成几个目标

保留点源模式，也可选用[两种天区覆盖扩展](docs/coverage.zh-CN.md)。在源码目录运行 `python demo.py` 即可查看全部对照。下面两组基准各拍两张图、下传 8,000 kB。

| 基准 | 只改变一个观测决定 | 仿真结果 |
| --- | --- | --- |
| [大视场多目标](benchmarks/coverage-v1/fields.json) | 第二次曝光从第 6.5 秒推迟到第 12.5 秒 | 满足重访间隔并覆盖新告警，达标目标从 3/5 变为 5/5 |
| [引力波概率天区](benchmarks/coverage-v1/gw.json) | 定位图修订后，第二次曝光由侧区改为东侧 | 去重覆盖从 40% 变为 90%，按时交付覆盖从 5% 变为 75% |

~~~sh
python -m astrofollow benchmark benchmarks/coverage-v1
~~~

调度器仍只返回动作编号和可选唤醒时间。候选曝光会附上预计能增加访问的目标，或按当前图可新增的概率。两个场景都用合成输入和固定答复。概率覆盖描述已拍摄区域的定位概率质量，实际探测率还需要光源与仪器模型。

## 从星座与告警构建任务

[Follow-up 01](benchmarks/v1/README.md) 提供一组固定的双轨道面、六星、四站基准。正常和限速条件使用完全相同的曝光与星上处理时刻，17 份产品中按时交付数从 8 变为 3。所有站点中断时，存储压力又使一次双星观测无法执行。这里的结果仅用于核对固定动作记录。两组下传指令分别编写，不能据此估计同一算法在不同带宽下的性能差异。

只需标准库即可检查基准。重新生成则需在 Python 3.11 环境安装可选数值依赖。

~~~sh
python -m astrofollow benchmark benchmarks/v1
python -m pip install --upgrade -r requirements-orbit.txt
python -m astrofollow campaign benchmarks/v1/open.recipe.json -o runs/new.json
python -m astrofollow validate runs/new.json
~~~

[完整配置](benchmarks/v1/open.recipe.json) 允许修改轨道面数、每面星数、轨道高度、倾角、相位和载荷分布。事件可指定次数或泊松期望，天区可取给定方向、球面圆帽或全天球。太阳参考滚转可选场景起点或各请求的发布时间。角度对同一请求的各成员和访问保持一致。需要指定单个目标的角度时先用 `--template` 导出模板，填写 `roll_deg` 后使用 `prepare`。

[构建接口](docs/campaign.md) · [星座生成](docs/constellation.md) · [事件生成](docs/alerts.md) · [自动滚转](docs/roll.md)

## 先跑一个对照

在解压后的工程目录中，使用 Python 3.11 或 3.12 运行。无需安装依赖，无需联网。

~~~sh
python demo.py
~~~

两份手写记录在完全相同的时刻曝光。第 10 秒，A 星同时有一份尚未传完的 BURST 产品和一份第 14 秒到期的 WATCH 产品。两种处理顺序的结果如下。

| 记录 | 第 10 秒的决定 | WATCH 首份送达 | BURST 星 A 送达 | 按时产品 |
| --- | --- | --- | --- | --- |
| [first](examples/first.jsonl) | 续传 BURST，同时压缩 WATCH | 15 s，逾期 1 s | 13 s | 3/4 |
| [second](examples/second.jsonl) | 先传 WATCH 原始产品 | 14 s，恰好按时 | 17 s | 4/4 |

两次都完成了 4 次要求访问中的 3 次。一次双星同步曝光生成两份产品，另两次单星曝光各生成一份。FADE 仍未观测。**全部已生成产品都按时送达，也可能有任务没拍到。** 对照用于检查计数口径和动作效果。

第三段样例使用随包提供的[轨道窗口](examples/orbit-prepared.json)。两星在第 0 至 30 秒同步曝光，通过同一地面站分时下传，第 65 和第 100 秒各交付一份产品。三段演示都会做物理核验与精确回放。

## 生成、执行、复核

~~~sh
python -m astrofollow validate examples/survey.json
python -m astrofollow run examples/survey.json --replay examples/first.jsonl -o runs/first.json
python -m astrofollow verify examples/survey.json runs/first.json
python -m astrofollow metrics examples/survey.json runs/first.json -o runs/metrics.json
python -m astrofollow extract examples/survey.json runs/first.json -o runs/commands.jsonl
~~~

`run` 需要手写记录或外部答复。`audit` 独立核验执行记录，`verify` 还会检查未选菜单和决策机会。`-o` 写入 UTF-8 文件，成功时替换同名输出。建议分开存放各次运行。

| 使用目标 | 入口 |
| --- | --- |
| 输入自己的事件、星组与窗口 | [场景字段与决策协议](docs/protocol.md) · [完整示例](examples/survey.json) |
| 接入 Python 函数或独立调度进程 | [调用示例](docs/protocol.md#1-选择接入方式) · [双向通信测试](tests/test_exchange.py) |
| 生成 14、42、126 星等合成输入 | [生成器与参数](docs/synthetic.md) |
| 从双行轨道根数生成几何窗口 | [轨道、日照、规避角与地面站](docs/geometry.md) |
| 了解约束和结果口径 | [姿态与电量](docs/physics.md) · [独立核验](docs/audit.md) |
| 评估首版能力、验证范围和参考来源 | [功能与验收](docs/acceptance.md) · [来源说明](docs/references.md) |

### 自己提供调度器

~~~sh
python -m astrofollow generate --seed 7 --satellites 14 --requests 24 -o runs/scene.json
python -m astrofollow run runs/scene.json --interactive -o runs/result.json
~~~

第二条命令会等待答复。每次读一行当前可见状态，写一行包含 `run_id`、`decision_id` 和 `select` 的 JSON。调度器可在自己的进程内运行，仿真器无需读取算法源码、参数或训练数据。`--replay` 只适用于对应场景和决策序列。新场景不能直接套用旧答复。

### 自己计算轨道窗口

轨道计算可在独立环境中使用 `python -m pip install ".[orbit]"`。上面的 `--upgrade` 命令在安装时更新地球定向和闰秒数据，之后的仿真仍可离线运行。[参考环境](requirements-orbit.txt)注明了历史基准使用的时间表版本。表版本会写入场景元数据，严格对比时请使用随包提供的冻结输入。从本地 FITS 导入定位图另有[可选依赖](docs/skymap.md)。

~~~sh
python -m astrofollow prepare examples/orbit.json -o runs/prepared.json
python -m astrofollow run runs/prepared.json --replay examples/orbit.jsonl -o runs/orbit-result.json
python -m astrofollow verify runs/prepared.json runs/orbit-result.json
~~~

轨道计算使用本机数据，历元须在离线表的覆盖范围内。示例轨道与源均为合成。粗步长可能漏掉短窗口或短遮挡。`generate` 生成的是资源和窗口压力测试输入，几何传播使用独立的 `prepare`。

## 测试和边界

~~~sh
python -m unittest discover -v
~~~

标准库可运行内核、通信、全部基准回放和审计测试。缺少轨道或 FITS 依赖时会跳过相应测试。源码包带完整示例、文档和测试。wheel 只安装库与命令行工具。

扩展采用圆形视场和指向中心的可见窗口，概率图按像素中心判定。接力连续覆盖、探测器成像、真实任务标定仍在范围之外。未集成可视化、求解器或专用科学打分。代码与自建样例采用 [MIT 许可证](LICENSE)，署名 fziruo。详见[来源与致谢](THIRD_PARTY.md)。
