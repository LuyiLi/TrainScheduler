# TrainScheduler 使用说明

这份文档面向**实际使用**，默认你已经拿到了当前仓库代码，并且想把它当成一个轻量的本地训练任务后台调度器来用。

TrainScheduler 的目标只有一个：

> 让你提交训练任务时，尽量和直接在命令行里运行训练命令一样简单。

因此最核心的用法就是：

```bash
ts python train.py --config configs/exp1.yaml --epochs 10
```

而不是学习一套很重的新平台命令。

---

## 1. 当前版本能做什么

当前 MVP 支持：

- 单机本地运行
- 多个任务按提交顺序依次执行
- 自动在后台启动 daemon
- 每个任务单独保存日志
- 查看任务列表、详情、日志
- 在**开始前**取消任务
- 在**运行中**取消任务
- 自动记录任务提交时的工作目录 `cwd`
- 保证脚本实际运行目录与提交时一致

当前版本**暂不支持**：

- GPU 资源调度
- 多任务并发
- Web UI
- 自动重试
- shell 复合命令（如 `&&`、`|`、重定向等）的透明解析

---

## 2. 安装

推荐使用 Python 3.11 及以上。

在仓库根目录执行：

```bash
pip install -e .
```

安装完成后就会得到一个命令：

```bash
ts
```

如果你暂时不想安装，也可以直接在仓库目录里使用：

```bash
python3 -m trainscheduler <args>
```

例如：

```bash
python3 -m trainscheduler python3 train.py --epochs 10
```

---

## 3. 最常用的基本命令

### 3.1 提交任务

直接把原训练命令前面加上 `ts`：

```bash
ts python train.py --config configs/exp1.yaml --epochs 10
```

或者：

```bash
ts torchrun --nproc_per_node=1 train.py --config configs/exp1.yaml
```

或者 shell 脚本：

```bash
ts bash scripts/train.sh --model resnet50
```

提交后会输出类似：

```text
Job submitted: 3
Status: PENDING
CWD: /path/to/your/project
Log dir: /home/yourname/.train-scheduler/runs/job_000003
```

---

### 3.2 查看任务列表

```bash
ts ps
```

默认会显示：

- 所有未结束任务（如 `PENDING` / `RUNNING` / `CANCELING`）
- 最近 5 条已结束历史（如 `SUCCEEDED` / `FAILED` / `CANCELED`）

如果你想查看完整历史：

```bash
ts ps --all
```

示例输出：

```text
ID    STATUS      PID     SUBMITTED                 COMMAND
3     RUNNING     12345   2026-03-13T21:00:00+08:00 python train.py --config configs/exp1.yaml
2     CANCELED    -       2026-03-13T20:58:12+08:00 python train.py --config configs/exp2.yaml
1     SUCCEEDED   12301   2026-03-13T20:52:44+08:00 python train.py --config configs/base.yaml
```

---

### 3.3 查看任务详情

```bash
ts show 3
```

可查看：

- 完整命令
- 当前状态
- 运行目录
- 提交时间 / 开始时间 / 结束时间
- PID
- 退出码
- 日志文件位置
- 是否已请求取消

---

### 3.4 查看日志

查看完整日志：

```bash
ts logs 3
```

持续跟踪日志：

```bash
ts logs 3 -f
```

如果任务还没真正开始，可能会提示：

```text
No log output yet: ...
```

这表示任务还没开始执行，属于正常情况。

---

### 3.5 取消任务

取消等待中的任务：

```bash
ts cancel 3
```

取消运行中的任务：

```bash
ts cancel 3
```

对于用户来说命令一样，系统会自动判断：

- 如果任务还在排队：直接标记为 `CANCELED`
- 如果任务正在运行：先发终止信号，再在必要时强制结束

---

## 4. 工作目录保证机制

这是当前版本一个非常关键的特性。

当你在某个目录下执行：

```bash
ts python train.py --epochs 10
```

TrainScheduler 会自动记录你提交任务时的当前目录，也就是 shell 中的 `cwd`。

比如你是在：

```bash
/home/luyi/project/exp1
```

里提交的任务，那么真正后台执行时，也会在：

```bash
/home/luyi/project/exp1
```

中运行。

这意味着：

- 相对路径行为保持一致
- `./data`、`./configs`、`./outputs` 等相对路径不会跑偏
- 效果尽可能接近“你当时就在这个目录里直接执行命令”

这也是为什么本工具不把任务统一切到调度器目录执行。

---

## 5. conda 环境怎么使用

### 5.1 推荐方式一：先激活环境，再提交任务

最自然的方式是：

```bash
conda activate myenv
ts python train.py --epochs 10
```

当前 MVP 在提交任务时会保存当时的环境变量快照，因此通常能保持：

- `PATH`
- `CONDA_PREFIX`
- `CONDA_DEFAULT_ENV`
- 以及其他 shell 环境变量

因此如果你提交时已经在正确的 conda 环境里，后台执行时通常也会沿用那个环境。

---

### 5.2 推荐方式二：显式使用 `conda run`

如果你想让环境更明确、更稳，推荐直接这样提交：

```bash
ts conda run --no-capture-output -n myenv python train.py --epochs 10
```

这种方式的优点：

- 不依赖 daemon 启动时在哪个环境
- 不依赖当前 shell 是否正确初始化 conda
- 指定环境更明确
- 对后台任务更友好

如果你用的是 `micromamba`，也可以类似写成：

```bash
ts micromamba run -n myenv python train.py --epochs 10
```

---

### 5.3 当前不建议这样写

当前版本**不支持**把下面这种 shell 复合写法直接当成普通命令透明执行：

```bash
ts conda activate myenv && python train.py --epochs 10
```

原因是：

- `conda activate` 依赖 shell 初始化
- `&&` 是 shell 语法，不是普通命令参数
- 当前 MVP 为了保持实现简单稳定，直接执行的是命令数组，不是完整 shell 字符串

所以请优先使用：

```bash
conda activate myenv
ts python train.py ...
```

或者：

```bash
ts conda run --no-capture-output -n myenv python train.py ...
```

---

## 6. 数据存储位置

默认会把任务数据存到：

```text
~/.train-scheduler/
```

目录结构大致如下：

```text
~/.train-scheduler/
├── jobs.db
├── daemon.pid
├── daemon.log
└── runs/
    ├── job_000001/
    │   ├── output.log
    │   ├── meta.json
    │   └── command.sh
    └── job_000002/
        ├── output.log
        ├── meta.json
        └── command.sh
```

其中：

- `jobs.db`：任务状态数据库
- `daemon.pid`：后台 daemon 的 PID
- `daemon.log`：daemon 自身的日志
- `runs/job_xxxxxx/`：每个任务的独立运行目录

---

## 7. 任务状态说明

当前版本会出现的状态主要有：

- `PENDING`：已提交，等待执行
- `RUNNING`：正在执行
- `CANCELING`：已经请求取消，正在终止进程
- `SUCCEEDED`：执行成功
- `FAILED`：执行失败
- `CANCELED`：已取消

通常状态流转如下：

```text
PENDING -> RUNNING -> SUCCEEDED
PENDING -> CANCELED
RUNNING -> CANCELING -> CANCELED
RUNNING -> FAILED
```

---

## 8. daemon 相关命令

正常情况下你**不需要手动启动 daemon**，因为第一次提交任务时会自动拉起。

但如果你想查看或手动控制，也可以使用：

查看状态：

```bash
ts daemon status
```

手动启动：

```bash
ts daemon start
```

停止 daemon：

```bash
ts daemon stop
```

前台运行 daemon（调试时有用）：

```bash
ts daemon run
```

---

## 9. 使用建议

### 建议 1：尽量提交“单条可执行命令”

推荐：

```bash
ts python train.py --config configs/a.yaml
```

不推荐直接依赖复杂 shell 拼接：

```bash
ts python train.py ... && python eval.py ...
```

如果你确实要做多步操作，建议写成脚本：

```bash
ts bash scripts/train_then_eval.sh
```

---

### 建议 2：重要任务优先使用绝对路径或稳定相对路径

虽然当前版本已经保证 `cwd` 不乱，但训练命令本身仍然建议保持清晰，尤其是：

- 数据集路径
- 输出目录
- checkpoint 路径

---

### 建议 3：如果你依赖特定环境，优先用 `conda run`

这样最不容易出现“我以为是这个环境，实际不是”的问题。

---

## 10. 常见问题

### Q1：为什么我提交后马上看日志，提示没有日志？

因为任务可能还在排队，或者还没来得及真正开始执行。

可以先看：

```bash
ts show <job_id>
```

或者：

```bash
ts ps
```

确认状态是否已经进入 `RUNNING`。

---

### Q2：为什么任务没有立刻执行？

当前版本是**单队列串行执行**。也就是说：

- 一次只跑一个任务
- 后提交的任务要等待前面的任务完成或取消

这是 MVP 的设计选择，目的是优先保证简单和稳定。

---

### Q3：任务取消后为什么状态会先显示 `CANCELING`？

这是正常的。

表示系统已经收到你的取消请求，正在终止对应进程。等进程真正退出后，状态会变成：

```text
CANCELED
```

---

### Q4：直接关闭当前终端后，任务会停吗？

不会。当前版本的 daemon 是后台进程，训练任务由它管理，因此即使你关闭提交任务时的终端，任务仍会继续。

---

## 11. 当前版本的限制

为了保持 MVP 简洁稳定，目前有这些限制：

- 不做 GPU 自动分配
- 不做多任务并发
- 不做 shell 复杂语法解析
- 不做自动重试
- 不做 Web UI

这不是 bug，而是当前版本刻意保留的边界。

---

## 12. 一套推荐用法

如果你现在想稳定地用起来，推荐下面这套流程。

### 普通 Python 环境

```bash
pip install -e .
cd /path/to/your/project
ts python train.py --config configs/exp1.yaml --epochs 10
ts ps
ts logs 1 -f
```

### conda 环境

```bash
conda activate myenv
cd /path/to/your/project
ts python train.py --config configs/exp1.yaml --epochs 10
```

或者更稳一点：

```bash
cd /path/to/your/project
ts conda run --no-capture-output -n myenv python train.py --config configs/exp1.yaml --epochs 10
```

---

## 13. 当前结论

TrainScheduler 当前 MVP 最适合下面这类场景：

- 你在单机上做实验
- 你有多个训练任务要排队执行
- 你不想一直盯着终端
- 你希望尽量维持原命令使用习惯

它不是一个大平台，而是一个尽量**轻、稳、透明**的本地训练后台调度器。
