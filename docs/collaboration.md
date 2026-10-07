# 协作与提交规范

## 分支

- `main`：可运行状态，禁止直接推送；改动一律走分支合并
- 分支命名：`feat/<主题>`、`fix/<问题>`、`perf/<主题>`、`docs/<主题>`、`chore/<主题>`，
  主题用英文短横线分隔，例如 `feat/mlx-runtime`

## 提交信息

Conventional Commits，subject 用中文，一行说清一件事：

```
feat(decision): 三原语批量推理与温度校准
fix(segmenter): 短句与后续句合并，避免碎片段卡死缓冲区
perf(asr): 全速转写时跳过实时节奏等待
```

scope 从顶层模块里选：decision / segmenter / filter / llm / asr / state / runtime /
server / cli / docs / chore。一次提交只做一件事；重构与功能不混在一起。

## 合并前检查

```bash
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
.venv/bin/python -m pytest tests/ -m "not models"     # 无模型环境
.venv/bin/python -m pytest tests/                      # 有模型环境，全量
```

四条全部通过才能合并。模型相关的集成测试在缺少 `models/fp16` 时自动跳过，
评审时注意区分"跳过"与"通过"。

## 模块边界

- `decision/` 只通过 `runtime/base.py` 的 `DecisionSession` 用推理，不直接 import
  onnxruntime
- `server/` 只消费 `pipeline.py` 暴露的事件总线与控制方法，不触碰 core 内部状态
- 平台差异收进 `config/platform/<平台>.yaml` 与 `runtime/`，业务代码保持平台无关
- 新运行时必须过 `tests/test_parity.py` 才能合入

## 大文件与凭据

- 模型、测试音频不入库（.gitignore 已覆盖），用 `scripts/download_models.py` 与
  fixtures 文案重新生成
- API 凭据只走环境变量（`OPENAI_API_KEY` / `OPENAI_BASE_URL`），代码、配置、
  测试、文档里都不允许出现可用凭据字面量
