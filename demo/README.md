# 演示脚本

录屏用的可复现材料。所有脚本只读仓库内置的真实制造包，不联网、不改仓库文件。

| 脚本 | 作用 | 是否依赖嘉立创EDA |
| --- | --- | --- |
| `prepare_recording.ps1` | 录前预跑：版本、自检、四个变异、基准全跑一遍；传 `-Project` 时顺手真实导出并打印录制要用的命令 | 传 `-Project` 时依赖 |
| `run_demo.ps1` | 一条命令把六步演示跑完（总览 → 导出 → 签核 → 缺陷注入 → 基准 → 异常处理） | 加 `-Offline` 时不依赖 |
| `mutants_demo.py` | 4 个单点缺陷注入：桥连、层偏、漏焊盘、CPL 转错 | 否 |
| `abnormal_demo.py` | 制造包缺文件、工程路径不存在，验证退出码 2 与 1 | 否 |
| `mcp_client_demo.py` | 标准 MCP 客户端调一次签核（协议级，与模型厂商无关） | 否 |
| `multivendor_demo.py` | 大模型自行决定调工具，产出多厂商接入实测记录 | 否 |

录制前先跑一次预演，它会打印 1:35 镜头要用的 `check` 命令（含刚生成的 package 路径）：

```powershell
powershell -ExecutionPolicy Bypass -File demo\prepare_recording.ps1 -Project "<工程.eprj3 的路径>"
```

```powershell
# 完整演示（离线，不打开 EDA）
powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Offline

# 真实导出（需本机安装嘉立创EDA 专业版）
powershell -ExecutionPolicy Bypass -File demo\run_demo.ps1 -Project "<工程.eprj3 路径>"

# 单独跑某一段
python demo\mutants_demo.py
python demo\abnormal_demo.py
python demo\mcp_client_demo.py
python demo\multivendor_demo.py --provider deepseek --model deepseek-flash
```

# 专项演示：多厂商接入

```powershell
# 协议级：不依赖任何模型厂商
python demo\mcp_client_demo.py

# 模型自决调用：DeepSeek 官方端点
$env:OPENAI_API_KEY="..."
python demo\multivendor_demo.py --provider deepseek --model deepseek-flash

# 模型自决调用：豆包（火山方舟 OpenAI 兼容端点）
$env:ARK_API_KEY="..."
python demo\multivendor_demo.py --provider doubao --model doubao-seed-2-1-lite-260915
```

记录写进 `out/demo/multivendor/`；仓库里已提交的脱敏记录在 [`docs/evidence/`](../docs/evidence/README.md)。凭据只从环境变量或 `.env`（已 gitignore）读取，不会写进记录。

---

录制时的分镜与旁白见 [5 分钟演示分镜](../docs/demo-script.md)。