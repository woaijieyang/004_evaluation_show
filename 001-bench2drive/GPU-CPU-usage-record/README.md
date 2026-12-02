# GPU-CPU-usage-record

独立资源记录模块，使用 Python 标准库、Linux `/proc` 和可选的 `nvidia-smi`，不依赖模型框架。

## 使用

通过可视化 `b2d-show.sh run` 启动时自动记录。手动观察已有的自有进程：

```bash
python GPU-CPU-usage-record/monitor.py \
  --pid <测评进程PID> --output <本次任务目录>/usage --interval 2
```

输出 `samples.jsonl`（完整时间序列）和 `latest.json`（最新一条）。目标进程退出后自动结束；PID 与启动时钟共同防止 PID 重用。

## 指标含义

| 指标 | 范围和单位 |
|---|---|
| process_cpu_percent | 本 worker 进程树；单核满载为 100%，多核可超过 100% |
| process_rss_mb | 本 worker 进程树 RSS 之和，MiB；共享页面可能重复计数 |
| host_cpu_percent / host_memory_used_mb | 整台服务器，包含其他任务 |
| device_util_percent / device_memory_used_mb | 整张 GPU，包含其他用户；不能当成本模型的独占占用 |
| owned_memory_mb / owned_processes | 属于当前 worker 进程树的 GPU 进程和显存；任一自有进程的显存为N/A时合计为null，页面显示“未记录”；没有自有GPU进程时为0 |

采样间隔默认 2 秒；第一次 CPU 样本没有前一时刻，CPU 利用率不代表稳定负载。
GPU 工具缺失或超时会记录 `gpu_error`，CPU/RAM 记录继续，不影响测评进程。
不会保存其他用户的命令、进程名或任务细节。

## 在可视化项目中的组织

```text
GPU-CPU-usage-record/                # 监控实现与说明
└── monitor.py                     # 采样、PID身份校验、历史读取
runs/<时间-模型-数据-数量>/
└── workers/<worker-id>/
    └── GPU-CPU-usage-record/
        ├── samples.jsonl          # 此worker完整资源历史
        └── latest.json            # 最新采样
```

页面按照完整任务聚合多个 worker，避免将不同 GPU 分成不同测评任务。


## 多worker与历史关联

页面默认显示当前路线所属worker，可手动切换；同一任务多个GPU的记录不会混成一个进程。
CPU曲线按所选时刻显示最近180次采样，完整原始历史仍保存在samples.jsonl和离线包。
默认GPU选择本worker占用最多的设备，不把GPU0几MiB的辅助上下文误当成主GPU。
空闲显存使用驱动报告的memory.free，不用total减used推算，因为驱动还可能保留reserved显存。

GPU查询与CPU采样分离，gpu_sampled_at表示GPU实际采样时间；CPU/RAM默认2秒采样。
gpu_capacity(min_free_mib, exclude_ids)只提供通用容量接口，不内置模型显存规则或模型加载代码。

当前worker最多返回180个样本，其余worker只返回最近1个。实时摘要优先读取latest.json，历史按64 KiB块从samples.jsonl尾部回读，避免每次扫描整段历史；离线包按180条分块加载。原始samples.jsonl完整保留。
