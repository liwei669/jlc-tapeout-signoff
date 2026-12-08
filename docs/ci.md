# CI 说明：触发条件、失败邮件与开发期降噪

本仓库的 CI 在 `.github/workflows/tests.yml`，push 到 `main`、提交 PR、手动触发都会跑。
矩阵是 `Windows/Ubuntu × Python 3.10/3.13` 共 4 个任务，跑单元测试、仓库自检、离线自检与缺陷基准。

## 为什么会一直收到失败邮件

GitHub 对**每个失败的 workflow run** 给触发者发一封邮件。开发期代码不完整时，每次 push 到
`main` 都会触发一次失败 → 4 个任务失败 → 邮件连着来。这是行为设计，不是配置错了。

## 开发期的三种降噪做法

按推荐顺序：

### 1. 功能分支开发（推荐）

`tests.yml` 的 push 触发只监听 `main`：

```yaml
on:
  push:
    branches: ["main"]
```

所以推到 `dev`、`feature/xxx` 这类分支**不会**触发 CI，也不会发失败邮件。等一个功能完成、
本地测试通过后再合到 `main` 或开 PR；PR 会跑同一套矩阵，绿了再合。

```powershell
git switch -c dev/layer-model
# 日常提交都在 dev 上，随便推
git push -u origin dev/layer-model
```

### 2. 暂时禁用工作流

功能没收尾、又想直接推 `main` 时，把工作流关掉，完成后再开：

- 网页：仓库 → Actions → 左侧 `tests` → 右上 `...` → **Disable workflow**；
- 或命令行：`gh workflow disable tests` / `gh workflow enable tests`（启用后点一次 `Run workflow` 补跑）。

禁用期间 push 不产生 run，也就没有失败邮件；代价是这段时间没有 CI 保护，合并前记得手动补跑。

### 3. 单次跳过

提交信息里带 `[skip ci]`（或 `[ci skip]` 等关键字）时，GitHub 不会为这次 push 创建 run：

```powershell
git commit -m "wip: 层间连通草稿 [skip ci]"
```

只适合纯 WIP 提交；它不会留下绿色状态，评审看提交记录时这一段是没有 CI 结果的。

## 通知层（不改 CI 也能少收邮件）

GitHub 网页 → 右上头像 → **Settings → Notifications → Actions**：

- 关掉 *Send notifications for failed workflows* 类开关，或只保留 *Include notifications for Actions
  I've triggered* 里的必要项；
- 已经发出的邮件可以在邮件里点 *Unsubscribe* 或到通知设置里退订同一类。

## 我们这边已经做过的减噪

- `concurrency: group: ${{ github.workflow }}-${{ github.ref }}` + `cancel-in-progress: true`：
  连续 push 只保留最新那次 run，旧任务自动取消，不会一次排队出一串失败；
- `fail-fast: false`：矩阵里一个任务失败了，其它任务继续跑完，一次就能看到全部失败点，不用重试多轮；
- Windows 上统一 `PYTHONUTF8=1`，避免中文输出导致的假失败。

## 提交前的本地自测（比等 CI 快）

```powershell
python -m unittest discover -p "test_signoff*.py"
python tools\repo_audit.py
python tools\pre_submit_check.py --online
```

三条都通过再推 `main`，基本不会红。

## 常见失败与处理

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| Windows 任务在中文输出处 `UnicodeEncodeError` | 控制台编码 | 工作流已设 `PYTHONUTF8=1`；本地脚本同理 |
| 路径断言不一致（`RUNNER~1` vs `runneradmin`） | Windows 8.3 短路径 | 断言两边都 `Path.resolve()` |
| `repo_audit.py` 报链接/数字不一致 | 文档与代码漂移 | 按报错修文档；自检脚本自身文本用 `:(exclude)` 排除 |
| 只有某一个 Python 版本失败 | 版本特性 | 本地用对应版本复跑，或先看 `requires-python` 与依赖下限 |

## 分支模型建议

- `main`：只接受 CI 绿的提交，评审看 `main`；
- `dev/*`、`feature/*`：随便推，不触发 CI；
- 发版：`main` 上打 tag（v0.2.0、v0.3.0…），Release 说明从 CHANGELOG 抄。
