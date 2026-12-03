---
name: refresh-ai-models
description: 抓取 nvidia / opencode / amd 的免费对话模型，过滤 embedding/rerank/guard/safety/检测/语音/纯视觉/图像生成后重写 AI-Models.txt，再按 omo.md 的规则刷新 omo.jsonc。当用户说"更新模型列表"、"刷新 AI-Models"、"重新抓免费模型"、"更新 omo 配置"、"refresh ai models" 时使用。
---

# 刷新免费模型清单 + omo 配置

两条命令完成模型侧；omo.jsonc 的最后选型由你按下面的规则判断后手改，再用校验器确认。

```bash
cd /Volumes/HD2/mirror/code/myrc

# 1) 抓取 + 实测 + 重写 AI-Models.txt（约 3-6 分钟，opencode 逐个 `opencode run`）
python3 .opencode/skills/refresh-ai-models/scripts/refresh_models.py --check

# 只抓不实测 / 只看结果
python3 .opencode/skills/refresh-ai-models/scripts/refresh_models.py --no-check --dry-run

# 2) 手改完 omo.jsonc 后校验
python3 .opencode/skills/refresh-ai-models/scripts/validate_omo.py
```

## 数据来源

| provider | 免费目录 | 元数据 |
|---|---|---|
| nvidia | `GET https://integrate.api.nvidia.com/v1/models` | models.dev |
| amd | `GET https://developer.amd.com.cn/radeon/api/v1/models` | models.dev + 接口里的 `architecture` |
| opencode | `opencode models opencode --pure` ∩ models.dev 免费项 | models.dev |

- Key 从仓库 `.env` 读取（`NVIDIA_API_KEY` / `AMD_API_KEY` / `OPENCODE_API_KEY`）。
- 档位来自 models.dev 的 `reasoning_options`：有 `effort` 就取它的 values，否则有 `toggle` 记作 `on/off`。
- opencode 没有可用的 `/models`：先用 `opencode models opencode --pure` 取本账号真实目录，再用 `opencode run -m opencode/<id> "reply with ok"` 实测。

## 过滤规则（脚本已内置）

丢弃：embedding / rerank / retriever / clip / guard / safety / moderation / detector / PII /
whisper / TTS / speech / ASR / riva / voice / audio / 图像生成（image、flux、diffusion、sdxl）/
纯视觉（paligemma、MiniCPM-V、cosmos、bevformer、streampetr、sparsedrive、calibration）/
非对话（starcoder、decision 输出）。

保留：能输出 text、且至少接受 text 或 image 的通用对话/推理模型（含 VL、omni）。
`--check` 只写入实测返回 200（nvidia/amd）或 `opencode run` rc=0 的模型；失败项写进
`# 不可用:` 注释，方便下次对照。

## AI-Models.txt 的格式

- 只更新 nvidia / opencode / amd 三段和 `# 支持图片` 段；sensenova / agnes / discovery /
  opencode-go 原样保留。
- 每个模型行都以 `#` 开头（这是清单约定，不是注释掉的失效项）。
- 行尾括号是档位：`(low/high/max)`；toggle 模型是 `(on/off)`；没有档位就不写括号。
- 头部四行（清单说明 / 验证时间 / 过滤项 / 档位来源）由脚本刷新。

## 刷新 omo.jsonc（按 omo.md）

1. 以刚更新的 `AI-Models.txt` 为模型池；`# 支持图片` 段里的模型才可用于需要读图的角色。
2. 响应速度（快→慢）：`agnes > sensenova > discovery > opencode > amd > nvidia`。
   - 每个 agent / category 的 `model + fallback_models` 按这个顺序从快到慢排。
   - 首选 `model` 必须是字符串，`reasoning` 放在同级（`"model": "...", "reasoning": "high"`）；
     fallback 里才用 `{ "model": ..., "reasoning": ... }` 对象。
   - 模型后面的 `(low/medium/high/max)` 是可用 `reasoning` 值；toggle 的 `on/off`
     不要写成 `reasoning`（写档位会报错）。
3. 尽量用上所有模型，用不完就放 fallback。尽量不要让同一个 provider 占据多个
   首选 `model`（validator 会给 WARN）。
4. 覆盖齐全：
   - agents（顺序）：sisyphus metis prometheus atlas hephaestus oracle momus explore
     librarian multimodal-looker sisyphus-junior
   - categories（顺序）：visual-engineering artistry ultrabrain deep deep-high deep-low
     quick unspecified-high unspecified-low writing git general
5. 读图角色（multimodal-looker / visual-engineering）优先选 `# 支持图片` 里的模型。
6. 不要改 `[opencode]` 之外的键；`background_task` 的并发按需同步新增 provider/model。

改完运行校验器：ERROR 必须清零；WARN 里重点看 `speed order not monotonic` 和
`provider ... is primary for N roles`，结合可用性判断是否有意为之。

## 注意

- `opencode run` 每个模型约 10-20 秒，`--check` 会开 3 并发；全部跑完再落盘，
  中途失败不会破坏原文件。要更快就 `--providers nvidia,amd` 分批跑。
- 只刷某一家用 `--providers nvidia`（可逗号分隔），其余 provider 的正文和图片段原样保留。
- 重跑前先 `git diff AI-Models.txt`，确认非目标 provider 段没被改动。
- 模型列表是"当前实测"快照，上游 500 / 区域限制会随时间变化，不要手工把失败项加回来。
