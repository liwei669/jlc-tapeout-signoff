# 评审期复跑记录

规则要求持续提交；评审期内每次复跑都在这里留一行，方便评审看到"结论可重复、环境可追溯"，也方便自己发现回归。

记录口径：

- **命令**写整条，别人能照抄；
- **结论**写 verdict 与关键数字（问题数、召回、耗时）；
- **耗时**只作参考，机器负载不同，结论与召回必须稳定；
- 出现回归时不要删旧记录，把差异写清楚并追加修复记录。

## 复跑记录

| 日期 | 版本 / 提交 | 命令 | 结论 | 备注 |
| --- | --- | --- | --- | --- |
| 2026-12-08 | v0.2.0 / `d500010` | `python tools/pre_submit_check.py --online` | 20 项全通过 | 提交前自检；工作区干净、CI 绿、在线示例 200 |
| 2026-12-08 | v0.2.0 / 全新克隆 | `python -m unittest discover -p "test_signoff*.py"`；`python -m signoff selftest`；`python -m signoff benchmark` | 135 用例 OK；selftest PASS；36/36 召回 100% | 新克隆 + 新 venv，详见 `docs/evidence/fresh-clone-check.md`（那时是 133 用例，之后新增 explain 相关用例） |
| 2026-12-08 | v0.4.0 / `50a9292` 全新克隆 | `git clone` + 新 venv + `unittest` / `repo_audit` / `selftest` / `benchmark` | 149 用例 OK；自检通过；selftest PASS；40/40 召回 | Python 3.15.0，详见 `docs/evidence/fresh-clone-check.md` |
| 2026-12-08 | 未发布 / 多层优化 | `python -m signoff check <4 层板 package>`（H616、超级电容点焊机） | PASS_WITH_WARNINGS warn=6 info=1；FAIL error=1 warn=172 | 内层参与建模，巨型短路按建模失效降级；耗时 9.8s / 10.1s，详见 `docs/evidence/multilayer-boards.md` |

## 待办模板（复制一行改日期即可）

```text
| YYYY-MM-DD | v0.4.0 / <提交短哈希> | python -m signoff benchmark | 干净板 PASS 0 条；40/40 100% | <本机/CI、异常说明> |
```

## 回归判定口径

- `benchmark` 召回低于 **40/40 或 100%**：视为功能回归，必须定位到具体变异体类型；
- `selftest` 不是 `PASS 无问题`：先比对 `report/` 里输入文件 SHA256 与仓库样本是否一致；
- `check` 好板出现 error/blocker：同样先核对输入哈希，再查最近改动是否影响判定；
- 耗时超过 2s 但结论正确：只记录，不作为回归。
