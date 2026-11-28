# TODO 运行名

Overall: TODO

`Overall` 只能写 PASS、PARTIAL、FAIL 或 BLOCKED。必查项没做或没通过时，不能写 PASS。

## 判据结果

逐条回答 `gate.json`：每条判据正好一行，id 和 gate.json 完全一致，结论只能写 PASS、FAIL 或 NOT_DONE。

| id | 实测值 | 阈值 | 结论 |
|---|---|---|---|
| TODO | | | |

## 检查

状态只能写 PASS、FAIL、NOT_DONE 或 NA。写 PASS 或 NA 时必须给证据或原因。independent_validation 不能写 NA；readback 只有没有求解器模型时才能写 NA。

| check | 状态 | 证据 |
|---|---|---|
| resolution_convergence | NOT_DONE | |
| independent_validation | NOT_DONE | |
| readback | NOT_DONE | |

## 结论和限制

TODO 这次结果能说明什么、不能说明什么。每个关键数字注明是估计值、上限还是下限，以及它依赖哪些理想化条件。

## 偏离计划和按推荐执行的决定

TODO 没有就写“无”。

## 来源

TODO job id、模型和脚本路径。
