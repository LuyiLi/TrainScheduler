# TrainScheduler

一个尽量**接近直接命令行训练体验**的本地训练任务调度器。

它的目标不是一开始就做成一个很重的平台，而是先解决一个最实际的问题：

> 当你有多个训练任务要按顺序执行时，不想一直盯着终端，也不想每跑完一个再手动敲下一个命令。

---

## 文档

- 设计与实现思路：[`README.md`](./README.md)
- 实际使用说明：[`USAGE.md`](./USAGE.md)

---

## 设计目标

这个项目的第一原则只有一句话：

> **让提交训练任务这件事，和直接在命令行里运行训练命令一样简单。**

也就是说，用户应该尽量不需要：

- 写额外的 YAML 配置
- 先手动启动某个 worker
- 为调度器学习一套新的复杂命令体系
- 修改现有训练脚本
- 改造现有参数传递方式

我们希望用户的使用方式尽量接近：

```bash
python train.py --config configs/exp1.yaml --lr 1e-4
```

只是在前面加一个极薄的包装：

```bash
ts python train.py --config configs/exp1.yaml --lr 1e-4
```

其中：

- `ts` 负责把这条命令提交到后台队列
- 后台守护进程自动顺序执行任务
- 用户不需要一直保持终端打开
- 训练结束后可随时查看状态和日志

---

## MVP 目标

第一版只做**最小可用实现**，聚焦单机场景。

### MVP 要解决的问题

- 在一台机器上顺序执行多个训练任务
- 任务在后台运行，终端断开后仍继续
- 保留每个任务的日志和状态
- 可以查看队列、查看日志、取消任务
- 不要求用户提前做额外配置
- 尽可能保持原训练命令不变

### MVP 明确不做的事情

以下内容先不做，避免过度设计：

- Web UI
- 多机分布式调度
- DAG 依赖编排
- 复杂资源调度策略
- Kubernetes / Slurm 集成
- 多用户权限系统
- 自动超参搜索平台

---

## 最终希望达到的使用体验

### 1. 提交任务

原本你会这样跑：

```bash
python train.py --config configs/exp1.yaml --epochs 10
```

现在只要这样：

```bash
ts python train.py --config configs/exp1.yaml --epochs 10
```

或者训练脚本是 shell：

```bash
ts bash scripts/train.sh --model resnet50 --lr 1e-4
```

### 2. 查看队列

```bash
ts ps
```

显示类似：

```text
ID   STATUS     NAME                  SUBMITTED_AT
1    RUNNING    python train.py ...   2026-03-13 10:00:00
2    PENDING    bash scripts/...      2026-03-13 10:03:12
```

### 3. 查看日志

```bash
ts logs 1 -f
```

### 4. 取消任务

```bash
ts cancel 2
```

---

## MVP 的核心交互原则

为了满足“像直接跑命令一样简单”，第一版采用下面这几个原则。

### 原则 1：直接透传原命令

`ts` 不要求用户写任务描述文件。

它直接接收用户原本就会在 shell 里输入的命令，例如：

```bash
ts python train.py --dataset imagenet --epochs 90
```

调度器只做两件事：

1. 记录这条命令
2. 在后台按顺序执行这条命令

它**不理解训练参数的业务含义**，也不要求用户改训练代码。

---

### 原则 2：自动启动后台守护进程

用户不需要先手动执行：

```bash
ts worker start
```

MVP 的预期行为是：

- 当用户第一次执行 `ts <command...>` 时
- 如果本地守护进程不存在，则自动在后台拉起
- 然后把任务放入队列

这样用户只需要记住一个动作：

```bash
ts <原训练命令>
```

而不是先“启动服务”，再“提交任务”。

---

### 原则 3：串行优先，稳定优先

第一版只做：

- 单机
- 单队列
- FIFO
- 一次只跑一个训练任务

这样做的原因很简单：

- 实现最简单
- 最稳定
- 最符合“多个实验顺序跑”的常见需求
- 不容易因为并发把 GPU / CPU / IO 打爆

后续如果需要，再扩展成按 GPU 空闲情况并发执行。

---

### 原则 4：每个任务单独保存日志与元数据

每个任务都应该拥有独立目录，方便排查和复现。

例如：

```text
~/.train-scheduler/
  jobs.db
  runs/
    job_000001/
      output.log
      meta.json
      command.sh
    job_000002/
      output.log
      meta.json
      command.sh
```

这样出现问题时，只需要进入对应任务目录看日志即可。

---

## MVP 功能范围

### 必做功能

#### 1）提交任务

命令形式：

```bash
ts python train.py --config configs/a.yaml
```

行为：

- 自动记录命令、工作目录、环境变量摘要
- 生成 job id
- 放入 SQLite 队列
- 若后台守护进程不存在则自动拉起
- 返回 job id 给用户

示例输出：

```text
Job submitted: 3
Status: PENDING
Log dir: ~/.train-scheduler/runs/job_000003
```

---

#### 2）查看任务列表

```bash
ts ps
```

至少显示：

- job id
- 状态
- 提交时间
- 启动时间
- 简短命令

---

#### 3）查看任务详情

```bash
ts show 3
```

显示：

- 完整命令
- 当前状态
- 工作目录
- PID（若正在运行）
- 日志目录
- 提交 / 开始 / 结束时间
- 退出码

---

#### 4）查看日志

```bash
ts logs 3
```

或持续跟随：

```bash
ts logs 3 -f
```

---

#### 5）取消任务

```bash
ts cancel 3
```

规则：

- 如果任务还没开始：直接标记为 `CANCELED`
- 如果任务正在执行：向进程组发送终止信号，必要时强制杀死

---

## MVP 内部设计

### 1. 总体架构

最小版本只包含三个核心部分：

#### CLI 入口

负责接收用户命令：

- `ts <command...>` 提交任务
- `ts ps` 查看队列
- `ts show <id>` 查看详情
- `ts logs <id>` 查看日志
- `ts cancel <id>` 取消任务

#### SQLite 存储

用于持久化保存：

- 任务元数据
- 状态
- PID
- 日志目录
- 时间戳
- 退出码

#### 后台守护进程

负责循环执行：

1. 从队列里取下一个待运行任务
2. 启动训练进程
3. 记录 stdout / stderr
4. 监控退出状态
5. 更新任务状态
6. 跑下一个任务

---

### 2. 存储位置

建议默认放在用户 home 目录下：

```text
~/.train-scheduler/
```

这样无论在哪个项目目录里执行，都能共用同一个本地调度器。

建议目录：

```text
~/.train-scheduler/
├── jobs.db
├── daemon.pid
├── daemon.log
└── runs/
    ├── job_000001/
    ├── job_000002/
    └── ...
```

---

### 3. 任务状态

MVP 只保留最必要的状态：

- `PENDING`：已提交，等待执行
- `RUNNING`：正在执行
- `CANCELING`：已请求取消，正在终止进程
- `SUCCEEDED`：执行成功
- `FAILED`：执行失败
- `CANCELED`：已取消

这几个状态足够支撑第一版。

---

### 4. 任务信息字段

MVP 一条任务至少需要保存以下字段：

- `id`
- `status`
- `command_json`
- `command_text`
- `cwd`
- `submit_time`
- `start_time`
- `end_time`
- `pid`
- `exit_code`
- `run_dir`
- `stdout_log`
- `stderr_log`（MVP 中可为空，统一写入 `output.log`）
- `error_message`

如果实现方便，还可以额外保存：

- `env_json`：环境变量快照
- `git_commit`
- `git_branch`

但这些不是第一版必须项。

---

### 5. 任务执行方式

后台执行使用 `subprocess.Popen(...)`。

执行要求：

- 在任务原始 `cwd` 下运行
- stdout 重定向到 `stdout.log`
- stderr 重定向到 `stderr.log`
- 以独立进程组启动，便于整体取消
- 保存 PID 到数据库

这样就能最大程度保持和用户直接运行命令时一致的行为。

---

### 6. 守护进程恢复策略

MVP 对恢复的要求不需要太复杂，但至少要有基本一致性。

当守护进程重启时：

- 扫描数据库中状态为 `RUNNING` 的任务
- 检查其 PID 是否仍存在
- 如果不存在，则标记为 `FAILED`

这样可以避免出现“数据库显示在运行，但进程早没了”的脏状态。

---

## 为什么不是 `submit -- python train.py ...`

虽然很多调度器会设计成：

```bash
scheduler submit -- python train.py ...
```

但这个形式对你的目标来说还是太“像一个新系统”了。

你的要求是：

> 使用时像直接使用命令行训练一样简单，无需额外针对这个东西的操作。

所以第一版明确采用：

```bash
ts python train.py ...
```

也就是：

- 不强迫用户学习“submit”这个概念
- 不强迫用户写额外描述文件
- 不强迫用户先启动 worker

这会让调度器更像一个“透明的命令包装层”，而不是一个全新的平台。

---

## 推荐技术栈

MVP 推荐使用：

- Python 3.11+
- `argparse`：命令行入口
- `sqlite3`：任务存储
- `subprocess`：执行训练命令
- `os` / `signal`：进程检测与终止

选择理由：

- Python 和训练脚本生态一致
- 完全基于标准库即可落地
- 开发成本低
- 单机任务队列完全够用
- 方便后续扩展 Web API / GPU 调度

---

## 建议的最小项目结构

```text
TrainScheduler/
├── README.md
├── pyproject.toml
└── trainscheduler/
    ├── __init__.py
    ├── cli.py
    ├── db.py
    ├── models.py
    ├── daemon.py
    ├── runner.py
    └── utils.py
```

说明：

- `cli.py`：实现 `ts` 命令入口
- `db.py`：初始化和访问 SQLite
- `models.py`：状态常量与数据结构
- `daemon.py`：后台轮询执行队列
- `runner.py`：真正启动和监控训练进程
- `utils.py`：路径、时间、显示等辅助逻辑

---

## MVP 版本的开发顺序

建议严格按下面顺序做，不要一开始铺太大。

### 第 1 步：CLI 命令透传

目标：

```bash
ts python train.py --epochs 10
```

能被正确解析成“一个待执行任务”。

要求：

- 支持任意外部命令
- 支持附带任意参数
- 不破坏用户原有命令形式

---

### 第 2 步：SQLite 持久化

目标：

- 提交后能写入数据库
- `ts ps` 能看到任务
- 有基本状态字段

---

### 第 3 步：后台 daemon

目标：

- 自动在后台运行
- 能按顺序取任务执行
- 一次只跑一个任务

---

### 第 4 步：日志与 show/logs

目标：

- 每个任务有独立日志目录
- `ts show <id>` 能看元信息
- `ts logs <id> -f` 能持续看输出

---

### 第 5 步：取消任务

目标：

- 能取消等待中的任务
- 能终止运行中的任务

做到这一步，MVP 就已经能真正用于日常训练任务排队了。

---

## 第一版验收标准

如果满足下面几点，就说明这个最小实现已经达标：

### 用户体验上

- 用户只需要把原命令前加 `ts`
- 无需写 YAML
- 无需手动启动 worker
- 无需改训练脚本

### 功能上

- 提交任务后会进入队列
- 多个任务能自动顺序执行
- 关闭当前终端后任务继续运行
- 能查看队列和日志
- 能取消任务

### 工程上

- 状态存储在 SQLite 中
- 日志按任务独立保存
- 守护进程重启后不会留下错误的运行状态

---

## 后续扩展方向

MVP 跑稳之后，再按需求逐步增加：

### V2

- GPU 感知调度
- 同时运行多个任务
- 资源锁

### V3

- 自动重试
- 超时控制
- 任务优先级

### V4

- Web UI
- REST API
- 通知系统（飞书 / 钉钉 / 邮件）

但这些都应建立在 MVP 的“简单、稳定、透明”之上。

---

## 当前结论

这个项目的第一版不应该追求“大而全”，而应该追求：

- 足够轻
- 足够稳
- 足够像直接跑命令

所以本项目的最小实现路线确定为：

> **做一个本地单机、自动后台运行、顺序执行任务、并且以 `ts <原命令>` 作为主要交互方式的训练调度器。**

这是最符合当前需求，也最容易快速落地的方案。
