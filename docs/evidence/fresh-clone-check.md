# 全新克隆复现记录（2026-12-08）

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
| 单板签核 | `python -m signoff check signoff/fixtures/ch224k --out out/check` | `结论：PASS  无问题`，产出 report.json / md / html / board.png / signoff.pdf（1681 ms，含冷启动） |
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
