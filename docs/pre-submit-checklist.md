# 提交前清单

用途：视频录完后，照这份清单逐项确认再点提交。仓库侧的检查不用人工判断，跑一条命令即可：

```powershell
python tools\pre_submit_check.py --online
```

## 一、比赛要求对照

| 比赛要求 | 本仓库对应 | 证据位置 | 状态 |
| --- | --- | --- | --- |
| 独立公开仓库、持续提交 | 只含投板签核工具，按里程碑提交（v0.1.0 / v0.2.0 / v0.3.0 / v0.4.0 四个 Release） | https://github.com/liwei669/jlc-tapeout-signoff | 已就绪 |
| 中文 README 与目标验收表 | `README.md`（含 30 秒速览）+ `docs/acceptance.md` | 首屏、验收表 | 已就绪 |
| 至少 3 个可运行测试用例 | 149 个离线用例 + `selftest` / `check` / `benchmark` 三条命令 | `test_signoff_*.py`、`docs/usage.md` | 已就绪 |
| 真实 I/O | 三块 2 层真实工程 + 十块多层样例工程导出并判定；内置 CH224K 真实制造包可离线复现 | `docs/acceptance.md`、`docs/benchmark.md` | 已就绪 |
| 异常处理 | 制造包缺文件 → `SIGNOFF_CRASH`（blocker）+ 退出码 2；路径错 → 1；导出超时给残留进程提示 | `demo/abnormal_demo.py`、`signoff/collect.py` | 已就绪 |
| 局限性说明 | 2 层铜限制（多层板显式声明）、门控、IPC 覆盖率、栅格精度、样本数量 | README 第 7 节、`docs/tapeout-signoff.md` | 已就绪 |
| 两个话题标签 | 写在 `docs/submission.md` 的视频简介模板里 | `docs/submission.md` | 已就绪（提交页要粘贴） |
| 多厂商模型（加分） | DeepSeek 与豆包各一条真实调用记录，工具与厂商解耦 | `docs/evidence/multivendor/` | 已就绪 |
| 演示视频 | 尚未录制；提词卡与预演脚本已就绪 | `docs/record-card.md`、`demo/prepare_recording.ps1` | **待录制** |

## 二、本次自检输出（2026-12-08，20 项全通过）

```text
[PASS] 工作区干净
[PASS] 当前分支为 main  (main)
[PASS] 必备文件齐全
[PASS] 首屏含在线示例链接  (liwei669.github.io/jlc-tapeout-signoff)
[PASS] 首屏含 30 秒速览  (30 秒了解)
[PASS] 首屏含一条离线命令  (signoff selftest)
[PASS] 首屏含 MCP 说明  (MCP)
[PASS] 提交文案含话题 #嘉立创EDA AI生态热身赛
[PASS] 提交文案含话题 #嘉立创EDA CLI API AI硬件开发工具生态热身赛
[PASS] 提交文案含仓库地址
[PASS] 验收表有结论分布
[PASS] 演示视频状态（提示，不计为失败）  (仍标未达成，录完视频后更新)
[PASS] 仓库一致性自检通过  (仓库自检通过：链接、数字、版本、脱敏、关键文件均一致)
[PASS] 仓库公开
[PASS] 仓库简介已填写
[PASS] GitHub Topics ≥5  (当前 10 个)
[PASS] 至少两个 Release  (v0.4.0、v0.3.0、v0.2.0、v0.1.0)
[PASS] 最新 CI 通过  (d500010 success)
[PASS] 在线示例可访问  (https://liwei669.github.io/jlc-tapeout-signoff/ -> HTTP 200)
[PASS] 在线示例页含说明横幅

合计 20 项，失败 0 项。
```

## 三、提交前的六步操作

1. **录制视频**：按 `docs/record-card.md` 的镜头走；录前 `powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1 -Project "<工程.eprj3>"` 预演一遍，它会打印 1:35 镜头要粘贴的命令。
2. **上传视频**：简介用 `docs/submission.md` 里的模板，**最后一行必须带两个话题标签**。
3. **回填链接**（录完把视频链接发我，或自己改三处）：
   - `README.md` 第 6 节验收表「演示视频」一行 → 改为已达成并附链接；
   - `docs/acceptance.md` 的「演示视频」行 → 同上；
   - `docs/submission.md` → 在视频信息一节填上链接。
4. **复跑自检**：`python tools\pre_submit_check.py --online`，应 20 项全通过（视频状态一项会提示"已标记达成"）。
5. **填写比赛页**：仓库地址、视频链接、简介与话题标签，按 `docs/submission.md` 复制。
6. **提交后保持提交**：评审期到 2027-02-12，期间每次更新都提交并跑一次自检；演示视频里的结论与仓库当前 `HEAD` 要保持一致。

## 四、提交后建议

- 在 `docs/results.md` 记录评审期复跑结果（模板与回归判定口径已就绪），保持提交记录连续且可复核。
- 若拿到 4 层板工程，按 README 第 7 节把「内层未校验」升级成实际建模后再录一版补充视频。
- 每轮改动后跑 `python tools\repo_audit.py`，避免文档数字漂移把可信度打掉。
