# 参考项目、依赖和样例来源

## 设计背景

早期工作在天文观测约束和几何建模上参考过 [M4OPT](https://github.com/m4opt/m4opt/tree/61a1497e5623dc30dff5211cd9ffd6a729425691)。其[来源说明](https://github.com/m4opt/m4opt/blob/61a1497e5623dc30dff5211cd9ffd6a729425691/licenses/README.rst)还列出了 [NASA Dorado Scheduling](https://github.com/nasa/dorado-scheduling) 的相关贡献。在此标明这条参考关系。

本工程按执行语义重新实现，未随包分发上述项目的源码、网格程序、求解器、星表或原有实验数据。后续若直接引入或修改第三方文件，应另行核对对应版本、文件来源与许可声明。本项目采用 [MIT](../LICENSE)。外部库的许可和来源见[第三方清单](../THIRD_PARTY.md)。

## 运行依赖

核心执行、核验、合成样例和文本通信采用 Python 标准库。可选几何模块通过独立安装的库计算窗口。

| 项目 | 用途 |
| --- | --- |
| [python-sgp4](https://pypi.org/project/sgp4/) | 从 TLE 传播卫星位置 |
| [Astropy 卫星坐标示例](https://docs.astropy.org/en/stable/coordinates/satellites.html)与[时间系统](https://docs.astropy.org/en/stable/time/index.html) | TEME、ITRS、GCRS 转换，历元和经过时长，太阳、月球及测站位置 |
| [Astropy IERS 数据](https://docs.astropy.org/en/stable/utils/iers.html) | 默认 IERS-B，可显式选择本地 IERS-A，记录预测标记。准备时关闭自动下载 |
| [NumPy](https://numpy.org/) | 分块向量运算 |

[参考环境](../requirements-orbit.txt)列出本次几何计算的版本。源文件包和 wheel 都不内嵌这些第三方包或地球定向表。

## 输入与记录

- `survey.json` 与两份答复为人工设置的边界样例。
- `orbit.json` 的两条合成根数可用[测试](../tests/test_geometry.py)给出的参数重新生成。`orbit-prepared.json` 是从该配置计算的窗口，保留输入指纹和依赖版本。`orbit.jsonl` 为手写答复。
- `generate` 使用独立的伪随机流产生测试窗口、星组和请求。它不读取目录外的观测文件。所有示例只用于软件验证。

- Follow-up 01 基准从合成星座和自设告警分布生成，记录每个场景的配置、窗口、答复和核验指纹。详见[基准说明](../benchmarks/v1/README.md)。
