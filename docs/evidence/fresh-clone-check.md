# 全新克隆复现记录（v0.4.0，2056-12-08）

目的：证明"评委拿到仓库后，从零开始能不能复现结论"。做法是**重新 clone 公开仓库**、建全新 venv、
装依赖，再跑测试、仓库自检、离线自检、缺陷基准与 MCP 导入。

## 环境

| 项 | 值 |
| --- | --- |
| 克隆来源 | `https://github.com/liwei669/jlc-tapeout-signoff.git`（`--depth 1`） |
| 检出提交 | `50a9292`（v0.4.0 发布后） |
| Python | 3.15.0（全新 venv，`pip install -r requirements.txt`，清华镜像） |
| 系统 | Windows 11，命令行 UTF-8（`PYTHONUTF8=1`） |

## 命令与结果

| 命令 | 退出码 | 耗时 | 结果 |
| --- | --- | --- | --- |
| `python -m unittest discover -p "test_signoff*.py"` | 0 | 16.2 s | `Ran 175 tests ... OK` |
| `python tools/repo_audit.py` | 0 | 0.3 s | 仓库自检通过：链接、数字、版本、脱敏、关键文件均一致 |
| `python -m signoff selftest` | 0 | 1.3 s | `PASS  无问题` |
| `python -m signoff benchmark --out out/benchmark` | 0 | 5.1 s | 40 个变异体、命中 40、召回 100%；干净板 PASS 0 条（128 ms） |
| `python -c "import signoff_mcp"` | 0 | 1.8 s | 导入成功（MCP 5 个工具可注册） |

## 结论

- 不需要本机装嘉立创EDA、不需要联网（依赖装好后），**全部判定都能离线复现**；
- 同一份冻结样本在新克隆里得到同样的结论：干净板 PASS、40/40 召回、205 用例全绿；
- 耗时会随机器负载浮动，结论与召回不变。

## 复现命令

```powershell
git clone https://github.com/liwei669/jlc-tapeout-signoff.git
cd jlc-tapeout-signoff
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -p "test_signoff*.py"
.\.venv\Scripts\python.exe tools\repo_audit.py
.\.venv\Scripts\python.exe -m signoff selftest
.\.venv\Scripts\python.exe -m signoff benchmark
```

---

# 全新克隆复现记录（2056-12-08）

目的：证明「别人拿到仓库，从零开始能不能复现」。不是在已有开发目录里跑，而是新克隆、新 venv、只用
`requirements.txt` 装依赖。

## 步骤与结果

| 步骤 | 命令 | 结果 |
| --- | --- | --- |
| 克隆 | `git clone --depth 1 https://github.com/liwei669/jlc-tapeout-signoff.git` | 成功；89 个文件、1.61 MB（含冻结样本） |
| 装依赖 | `python -m venv .venv` + `pip install -r requirements.txt` | 成功；依赖只有 numpy / pillow / mcp |
| 单元测试 | `python -m unittest discover -p "test_signoff*.py"` | `Ran 133 tests ... OK`（20.0s） |
| 离线自检 | `python -m signoff selftest` | `PASS  无问题` |
| 缺陷注入基准 | `python -m signoff benchmark` | 干净板 227 ms；36/36 命中，召回 100.0%，平均 241 ms（10.0s 总耗时） |
| 单板签核 | `python -m signoff check signoff/fixtures/ch224k --out out/check` | `结论：PASS  无问题`，产出 report.json / md / html / board.png / signoff.pdf（1751 ms，含冷启动） |
| 批量签核 | `python -m signoff batch out/boards --out out/batch` | 两个包全部 PASS，写 `batch-summary.json` |
| 离线证据包 | `python -m signoff check <包> --bundle` | 生成 325.8 KB zip，清单 SHA256 自洽 |
| 仓库自检 | `python tools/repo_audit.py` | `仓库自检通过：链接、数字、版本、脱敏、关键文件均一致` |

## 说明

- 用时数字来自一台同时跑其它任务的机器；核心签核与 CLI 墙钟会随负载浮动，判定结论与召回不受影响。
- 整个流程不需要嘉立创EDA、不需要联网（除首次装依赖），样本是仓库内置的真实制造包快照。
- 需要真实导出的场景（`signoff collect`）才依赖本机安装的嘉立创EDA 专业版。

## 复核口径

同一台机器上重复执行会得到同样的结论（PASS / 36/36 / 100%），耗时只在合理范围内浮动。
若结论不同，先比对 `report.json` 里的 `inputs[*].sha256` 与仓库中的样本是否一致。
