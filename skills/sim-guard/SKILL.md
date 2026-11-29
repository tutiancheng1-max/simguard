---
name: sim-guard
description: 让 agent 安全地规划、提交和报告长时间科学仿真：限定工作范围，通过 simq 排队，提交前读回已保存的模型，冻结判据，要求独立校验和可追溯的报告。只要任务涉及运行、派子 agent 跑、续跑或汇报 COMSOL、Lumerical FDTD/MODE、Fluent、MATLAB 或其他长时间求解，或者要写仿真驱动脚本、runbook 和参数扫描，就使用本 skill，即使用户没有提到它。纯文献阅读、与求解无关的画图和改文字不需要。
---

# sim-guard

长时间仿真最贵的错误，是模型设错却仍然算得出看似合理的结果，还通过了校准。本 skill 的流程就是为了尽早抓住这类错误。它的检查写在脚本里：文字可能被忽略，脚本的结果不会。

这类错误分成几大类，每类都有对应的检查，见 [references/failure-modes.md](references/failure-modes.md)。检查按错误的一般形式设计，不针对某个具体模型。

下文的 `sg.py` 指本 skill 的 `scripts/sg.py`，用它的绝对路径调用。

## 开始前

1. 确认能找到 `simq.py`（`--simq`、环境变量 `SIMQ_PY`，或项目 `simguard.project.json` 的 `simq_py`），然后运行 `python <simq.py> dispatcher status`。
2. 找不到就停下并告诉用户，指向 repo 的 README。不要改为直接启动求解器：其他研究线可能在用同一台机器和 license。
3. 派子 agent 时，先读 [references/agent-brief.md](references/agent-brief.md)，把填好的模板放进它的 prompt。子 agent 不一定会读到本 skill。

## 工作范围

除非用户明确授权：

- 只写本次的 run 目录。旧的 run 目录、已有结果和其他研究线都只读。
- 不改论文和投稿材料，不发邮件，不提交论文，不推送到远程。
- 不改已冻结的判据、预测和参数。
- 不用 `--prio` 插队，不改 `simq` 的配置或代码，不替队列登记关机，也不自行关机。
- 不删除文件。

超出范围但值得做的事，记下来报告给用户。

## 流程

### 1. 建立 run 目录

```
python sg.py init <run_dir>
```

填写 `manifest.json` 和 `gate.json`。一次运行只回答一个问题。

还在摸参数时用 `init --mode explore`：可以在 `tunable` 写明的物理范围内调参，不写判据，也不要求独立校验；但 `Overall` 只能写 EXPLORE，数字不能当结果引用，任务数不超过 `max_jobs`。调参时看过的数据写进 `calibration_data`。摸清楚以后另开一个正式运行：它的 `validation.data` 不能和上游任何一次 `calibration_data` 重复，脚本会沿所有声明过的上游（`derived_from`、`reads`、`drivers`、结果和读回文件、公共库的来源）往上查。

### 2. 先冻结判据，再看结果

在 `gate.json` 里写通过标准和独立校验方式，然后运行：

```
python sg.py freeze <run_dir>
```

先定判据，才能避免看到结果后不自觉地调整标准。如果判据确实写错了，向用户说明，得到同意后用 `freeze --amend "原因"` 更新，历史会保留。

**物理探针**：在 `gate.json` 的 `probes` 里写下运行前的手算预测。没过就不许进入后面的阶段，避免在错得离谱的模型上继续算几个小时：

```json
{"id": "P1", "name": "单尖电流", "basis": "FN 公式，代入 F=…、A=…，约 68 pA，允许差 3 倍",
 "before": ["track", "validate"], "sources": {"main": "results/main.json"},
 "expect": [{"select": "main:I_A", "op": "range", "min": 2.3e-11, "max": 2e-10}]}
```

- 选最早能拿到的量：电流、场强、总功率的量级，以及同一个常数在各处是否一致（`all_equal`，例如发射权重和能量分布用的功函数）。比值用 `ratio_within`。
- 归一化之后的曲线不能代替绝对值：它可能在量级完全不对时照样通过。
- 有探针时，`preflight` 和 `submit` 要带 `--stage 阶段名`。`sg.py probe <run_dir>` 单独判一次：0 通过，1 没过，3 还没有结果。长任务链可以在求解脚本末尾调用它，没过就以非零退出，`--after` 的任务不会发车。
- 没过时停下来找原因并报告用户。改预测等于改判据。
- 确实没有能提前判断的量，`probes` 写空列表，并写 `probes_none_reason`。

独立校验的选择见 [references/validation.md](references/validation.md)。“和旧结果一致”不算：旧结果可能带着同一个错误。

### 3. 写驱动脚本

- 优先复制本 skill 的 `assets/templates/<求解器>/`，它们把建模和求解分成两个阶段。其他来源要来自 `approved_templates` 或干净的来源，并记入 `derived_from`。带有 `DO_NOT_REUSE` 标记的目录不能复用。
- 多次运行共用的代码不要一代代复制。用 `sg.py lib publish <目录> --module 名字 --note "..."` 发布成只读版本，在 `manifest.libs` 里写 `名字/v1`；要改就发布新版本。`preflight` 会核对文件没被改过、代码里引用的版本和 `manifest.libs` 一致，并把它们写进回执。
- 读别的运行的数据（例如回归对照）可以，但要写进 `manifest.reads` 或 `derived_from`。代码里提到没声明的运行目录会提醒；项目配置 `strict_cross_run: true` 时直接拒绝。
- 按求解器读取注意事项：[references/comsol.md](references/comsol.md)、[references/lumerical.md](references/lumerical.md)。
- 脚本读取 `SIMQ_CORES` 设定线程数。长任务要能续跑。
- 用文献公式前，先复现原文的一张图或一个数，记入 `manifest.literature`。原文公式也可能和它自己的图不一致。
- 声称某个输入有影响（或没有影响）时，用响应测试证明：改它，看输出是否按预期变化。关闭某项物理效应也是一种响应测试。参数名可能和实际行为不符。写进 `manifest.response_tests`，数字从结果文件里读，脚本判定：

  ```json
  {"id": "R1", "knob": "焦耳热=off", "expect": "ratio", "ratio": [0, 0.01],
   "baseline": {"file": "on/result.json", "key": "dT"}, "perturbed": {"file": "off/result.json", "key": "dT"}}
  ```

  `expect` 可以是 `changes`、`unchanged`、`increases`、`decreases`、`ratio`。
- 内存先用小测试实测，再写入 `resources`。内存可能随线程数增长，线程多不一定更快。

### 4. 读回已保存的模型

把模型保存后再检查保存下来的文件。建模代码看起来对，不代表模型里的值对。在 `manifest.readback` 里写读回源和期望，由 `preflight` 核对：

```json
"readback": {
  "sources": {"model": "prepared.mph", "rb": "readback.json"},
  "expect": [
    {"select": "model:param/lambda0", "op": "approx", "value": 1550, "rel": 1e-9},
    {"select": "model:physics/*/*/c", "op": "isotropic", "physics_op": ["CoefficientFormPDE"]},
    {"select": "model:material/*/*/relpermittivity", "op": "diagonal"},
    {"select": "rb:source.wavelength_m", "op": "range", "min": 1.5e-6, "max": 1.6e-6}
  ],
  "allow": [{"key": "model:material/film/def/relpermittivity", "reason": "薄膜确实是单轴各向异性"}]
}
```

- 读回源可以是 `.mph`（直接读文件，不需要 COMSOL）或求解器导出的 JSON。先用 `sg.py readback <文件> --list` 看有哪些键。
- 比较方式：`equals`、`differs`、`one_of`、`approx`、`range`、`nonzero`、`finite`、`present`，以及张量的 `isotropic`、`diagonal`、`symmetric`、`no_partial_default`。
- `select` 没匹配到任何值时判 FAIL：键写错了不能当作没问题。
- `.mph` 读回源默认还会检查所有张量是否只设了一部分分量（`no_partial_default`），不需要知道物理场的名字。
- 期望值从 `gate.json` 或设计文档来，不要从模型里抄。

所以建模阶段要先于 `sg.py submit` 运行：用 `simq submit --script build.py ... --max-h 0.5` 提交；开启了 `require_preflight` 的队列再加 `--smoke`。几分钟内的调试也可以用交互式 MCP。

任务显示 `done` 只表示退出码为 0，不代表求解成功。有些求解器出错时退出码也是 0，所以脚本要检查日志和产物，并在写报告前确认结果文件来自这一次运行。

### 5. 通过检查后提交

```
python sg.py submit <run_dir> --script run.ps1 --sw comsol --est 3
```

`--script` 的相对路径按 run 目录解析。它会先跑全部检查，通过后才调用 `simq`，并把 job id 记入 manifest。其余参数原样传给 `simq`，例如 `--after <id>`、`--max-h 10`。

检查不通过时要修复问题。不要改清单来迎合检查，也不要绕开 `sg.py`。确实是误报时，向用户说明；已知安全的写法可以加行内注释 `simguard: allow <规则 id>`，并写明原因。

提交后可以结束或做别的，求解进程不依赖你。回来时用 `simq status`、`tail`、`health`，或 `wait <id> --timeout 540`。判断任务是否卡住要用 `simq health`，不要只看日志。任务失败时，用 `sg.py diagnose <job id>` 分类，再读日志确认。状态 `lost` 表示运行器中断，需要重新提交；提交时给了 `--resume-script` 的任务会自动续跑。

多个算例或多个阶段时，用 `scripts/sweep.py`，先读 [references/sweep.md](references/sweep.md)。

### 6. 写报告

```
python sg.py report <run_dir>
```

先填完两个文件再运行：

- `REPORT.md` 给人读：先讲物理上发生了什么，放一张主图，不用代号，任务号和哈希不放这里。“没通过和没做”一段要列出所有没过的判据、探针和没做的检查，脚本会和 `AUDIT.md` 对照，漏一条都不合格。
- `AUDIT.md` 放核对表：`判据结果` 表每条判据正好一行，结论写 PASS、FAIL 或 NOT_DONE；`检查` 表每项都给状态和证据。两个文件的 `Overall` 必须相同。

没做的检查就写 `NOT_DONE`：报告的价值在于让读者知道哪些还没验证。`independent_validation` 不能写 `NA`。`readback` 只有在没有求解器模型（如纯 Python 后处理），且 manifest 写了 `readback.not_applicable` 和原因时才能写 `NA`。

下面任何一种情况，脚本都不接受 `Overall: PASS`：必查项没做或没通过；有判据或探针不是 PASS；结果文件里有 NaN；`manifest.result_expect` 不满足。

`result_expect` 用和读回同样的规则检查结果，另外有两种跨多个值的比较：

```json
"result_expect": [
  {"op": "sum_approx", "keys": ["result:R", "result:T", "result:A"], "value": 1, "rel": 1e-3},
  {"op": "converged", "keys": ["result:T_coarse", "result:T_fine"], "rel": 0.01}
]
```

`converged` 发现各级结果完全相同时也会报错：那样的收敛检查不可能失败，什么也没证明。

报告里的每个数字都要说清是估计值、上限还是下限。理想化条件下得到的数字不能当作预期值。

### 7. 基线和取代

- `sg.py supersede <旧> --by <新> --reason "..."`：旧运行标成已被取代。旧数字仍可做回归对照，但不要再当当前结果引用。
- `sg.py promote <run_dir> --slot 用途 --approved "用户原话"`：设为当前基线，写进项目根的 `CURRENT_BASELINE.md`。**只有用户明确说用这一个，才能运行**；原基线记入历史。
- `sg.py baseline`：查看每条基线是否仍然有效。

## 遇到决定时

- 可撤回的技术选择，例如网格加密顺序：按你的推荐继续，写进报告的“按推荐执行的决定”，并告诉用户。不要让机器空等。
- 改判据、冻结的预测或参数，以及扩大范围、删除文件、对外发送：停下来等用户。
- 求解器或数值失败：先诊断，同一问题最多重试 2 次，然后如实报告。慢本身不算故障。
- 结果不通过：写 `FAIL` 并报告，不要调参数直到通过。

## 发现错误后

如果发现已有结果可能受错误影响：

1. 不要静默修复。告诉用户。
2. 运行 `sg.py taint <有错的 run 目录> --reason "..."`。它会写 `DO_NOT_REUSE.md`，并沿着 `derived_from`、`reads` 和 `libs` 列出所有派生的运行，包括派生的派生；没声明派生但有完全相同代码文件的运行（按哈希）单独列出，要逐个确认。把清单和其中的数字报告给用户。
3. 按 [references/failure-modes.md](references/failure-modes.md) 开头的步骤，把这次的错误归到一类，加一条能自动抓住它的检查，写进项目的 `simguard.project.json`。
4. 故意做一个带这个错误的版本，确认新检查会失败。抓不住错误的检查不算防线。
