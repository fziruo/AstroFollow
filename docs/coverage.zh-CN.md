# 从点源观测到天区覆盖

普通点源请求使用自己的赤经、赤纬、滚转角和时间窗。要模拟一张照片包含多个目标，或根据引力波定位图计算搜索进度，可在场景顶层加 `extensions`。省略它就沿用原来的点源模式。两项扩展可以各自启用，也可以和普通点源放在同一个场景里。

## 先复现实验

在源码根目录用 Python 3.11 及以上版本运行。两个基准都使用合成数据、手工指定的可见窗口和固定答复，标准库即可离线复核。

~~~sh
python demo.py
python -m astrofollow benchmark benchmarks/coverage-v1 -o runs/coverage.json
~~~

| 场景与记录 | 改动 | 曝光和下传 | 科学目标完成情况 |
| --- | --- | --- | --- |
| [大视场](../benchmarks/coverage-v1/fields.json) · [early](../benchmarks/coverage-v1/early.jsonl) | 东侧从 6.5 秒开始拍 | 2 次曝光，2 份按时送达 | 3/5 个目标达标，4/6 次有效访问 |
| 同一场景 · [revisit](../benchmarks/coverage-v1/revisit.jsonl) | 东侧从 12.5 秒开始拍 | 2 次曝光，2 份按时送达 | 5/5 个目标达标，6/6 次有效访问 |
| [引力波](../benchmarks/coverage-v1/gw.json) · [side](../benchmarks/coverage-v1/side.jsonl) | 第二次拍侧区 | 2 次曝光，1 份按时送达 | 已曝光和已交付覆盖均为 40%，按时覆盖 5% |
| 同一场景 · [east](../benchmarks/coverage-v1/east.jsonl) | 第二次拍东侧 | 2 次曝光，1 份按时送达 | 已曝光和已交付覆盖均为 90%，按时覆盖 75% |

每条记录都只含动作编号与决策标识。核验会重建资源和产品记录，再用相同的覆盖模型重新计算目标归属和概率，并精确回放。另有[手算对照和校验清单](../benchmarks/coverage-v1/README.md)。

## 大视场的一次曝光怎么算

两个半径 2° 的视场在赤经 0° 两侧重叠。西侧从第 0 秒拍到第 4 秒，覆盖 FLASH、VARIABLE、REPEAT。REPEAT 要求拍两次，两次之间至少空出 6 秒，因此第二次最早可在第 10 秒开始。ALERT 到第 8.5 秒才发布。东侧若从第 6.5 秒拍到第 10.5 秒，只有 TRANSIENT 符合要求。若从第 12.5 秒开始拍，三个目标都符合要求。

~~~sh
python -m astrofollow run benchmarks/coverage-v1/fields.json --replay benchmarks/coverage-v1/revisit.jsonl -o runs/revisit.json
python -m astrofollow verify benchmarks/coverage-v1/fields.json runs/revisit.json
~~~

在 `runs/revisit.json` 里，`actions` 记录真实曝光和下传，`products` 只有两份。`extensions.fields.credits` 的六行逐次标出目标和来源曝光的 `event` 编号。一个星组同步拍摄一次，每颗星各产出一份产品，同一目标最多增加一次访问。星组所有成员的产品都送达才算交付。

配置中 `fields.pointings` 把请求 ID 映射到视场半径，单位为度，范围为 (0, 90]。`targets` 中每个目标给出方向、发布和关闭时刻、最短单次曝光、访问次数和重访间隔。整次曝光须在目标时间窗内，开始时必须已满足间隔。按曝光结束时刻、开始时刻和事件号依次归属，达到次数后停止计数。若后来同一目标的另一张图更早传回，已归属访问的交付状态仍以原图为准。[完整字段与例子](fields.md)

## 引力波搜索中的两个变化

第 4 秒拍完西侧，按初图已覆盖 60%。第 8 秒定位图修订，同一个视场在新图上仅占 35%。这一步没有新曝光。东侧在新图上占 75%，其中 20 个百分点已经由西侧覆盖，所以第二张图新增 55 个百分点，最终覆盖 90%。

西侧产品第 20 秒到期，第 22 秒送达。东侧产品第 26 秒按时送达，包含了重叠的 20 个百分点。因此按时覆盖为 75%。这个数值描述按时送达的图像覆盖了多少定位概率质量，实际探测成功率还取决于源亮度、曝光深度和仪器性能。

~~~sh
python -m astrofollow run benchmarks/coverage-v1/gw.json --replay benchmarks/coverage-v1/east.jsonl -o runs/east.json
python -m astrofollow metrics benchmarks/coverage-v1/gw.json runs/east.json
~~~

`extensions.gw.maps` 表示**同一个事件**依时间先后发布的多版图。每个元素有 `id`、`release_ms` 和 `pixels`。每个像素含本版唯一的 ID、赤经、赤纬和非负概率质量 `probability`，全图质量之和在 1 的 ±1e-9 内。更换网格也能重算历史视场。若发布时间正好等于曝光结束时刻，先采用新图再计入这次曝光。

- `updates` 记录修订前覆盖和历史曝光在新图上的覆盖。
- `exposures` 保留每次曝光结束时的图版本、整个视场的质量与边际新增量。
- `summary` 在当前图上分别计算已曝光、已完整交付、已按时交付的视场并集。三者都按像素去重。[完整定义](gw.md)

可选的[本地 FITS 导入器](skymap.md)能把一张 HEALPix 定位图转换为 `maps` 中的一个元素。固定分辨率支持 RING 和 NESTED 的 PROB，多分辨率支持 NUNIQ 的 UNIQ 与 PROBDENSITY。多分辨率图先按像素面积将密度换为质量，再对输入区域归一化。裁剪过的输入会得到该区域内的条件概率。[格式参考](https://lscsoft.docs.ligo.org/ligo.skymap/io/fits.html)

~~~sh
python -m pip install ".[skymap]"
python -m astrofollow skymap event.fits.gz --map-id update1 --release-ms 8000 -o runs/update1.json
~~~

用自己的可信本地文件替换 `event.fits.gz`。文件及解压内容各限 64 MiB，最多 262,144 个输入像素。导入后可在仅安装标准库的环境复放。每个像素的质量集中在中心，窄视场或较粗网格需检查分辨率敏感性。在线视图包含整张当前图，大图会增加计算、内存和通信开销。

## 接入自己的调度器

1. 在 `requests` 定义允许选择的指向、星组、曝光与资源开销。若从轨道生成窗口，可编辑 `campaign --template` 的 `scenario.extensions`，再运行 `prepare`。普通点源保持原坐标，无需先划网格。
2. 在一个或两个扩展的 `pointings` 中引用已有请求。每个请求最多属于一个扩展。这里的 `visits` 约束该指向能曝光多少次，科学目标的访问要求单独定义。普通请求、视场请求和搜索请求共享卫星、存储、地面站和电量。
3. 用 [Python 回调或 JSON Lines](protocol.md) 读取 `view.extensions`。仅已发布的信息可见。`option.fields.targets` 给出当前可能新增访问的目标，`option.gw.marginal_probability` 给出按当前图可能新增的覆盖。每个选项都以已完成曝光为基准，多个选项同时执行时要考虑彼此重叠。
4. 按原协议返回 `run_id`、`decision_id`、`select` 和可选的 `wake_ms`。没有内置优先级、选择规则或求解器。目标重访允许开始时刻和当前候选所需的提前转向时刻都会触发复查。若调度器需要其他决策时刻，可主动指定唤醒时间。菜单为空时不会发送快照。

两种扩展共用球面圆形视场，按指向中心的可见日历判定整幅图可用。滚转影响机动耗时，圆形足迹本身不随滚转改变。模型未细分视场边缘的地球遮挡、探测器缺口、灵敏度或曝光叠加。在真实仪器上使用前，应为相应限制提供保守的可见窗口和相匹配的足迹模型。
