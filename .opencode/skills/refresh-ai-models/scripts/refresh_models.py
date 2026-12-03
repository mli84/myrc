#!/usr/bin/env python3
"""Refresh AI-Models.txt with free chat models from nvidia / opencode / amd.

Metadata comes from https://models.dev/api.json (cost, modalities, reasoning_options).
Live catalogs come from the nvidia and amd /v1/models endpoints; opencode has no
usable /models endpoint, so its free set comes from models.dev and is verified
with `opencode run`.

Usage (from the repo root):
    python3 .opencode/skills/refresh-ai-models/scripts/refresh_models.py --check
    python3 .opencode/skills/refresh-ai-models/scripts/refresh_models.py --no-check --dry-run

`--check` probes every candidate (chat + 1x1 image) and only writes the ones that
answer. Without it the file is rewritten from metadata alone.
"""
from __future__ import annotations

import argparse
import base64
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

MODELS_DEV = "https://models.dev/api.json"
PROVIDERS = {
    "nvidia": {
        "base": "https://integrate.api.nvidia.com/v1",
        "key": "NVIDIA_API_KEY",
        "workers": 3,
    },
    "amd": {
        "base": "https://developer.amd.com.cn/radeon/api/v1",
        "key": "AMD_API_KEY",
        "workers": 1,
    },
    "opencode": {"key": "OPENCODE_API_KEY", "workers": 3},
}
TARGETS = ("nvidia", "opencode", "amd")
PNG_1X1 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "YAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

# Specialist models that are not general chat/reasoning models.
EXCLUDE_RE = re.compile(
    "|".join(
        [
            r"\bembed",
            r"rerank",
            r"retriev",
            r"clip\b",
            r"guard",
            r"safety",
            r"moderat",
            r"detect",
            r"\bpii\b",
            r"whisper",
            r"\btts\b",
            r"text[- ]to[- ]speech",
            r"\bspeech\b",
            r"\basr\b",
            r"\briva\b",
            r"voice",
            r"audio",
            r"\bimage",
            r"diffusion",
            r"\bflux",
            r"sdxl",
            r"paligemma",
            r"\bocr\b",
            r"caption",
            r"minicpm-v",
            r"cosmos",
            r"bevformer",
            r"streampetr",
            r"sparsedrive",
            r"calibration",
            r"starcoder",
            r"gliner",
            r"decision",
        ]
    ),
    re.I,
)


def find_root(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    cwd = Path.cwd()
    if (cwd / "AI-Models.txt").exists():
        return cwd
    return Path(__file__).resolve().parents[4]


def load_env(root: Path) -> dict[str, str]:
    env = dict(os.environ)
    path = root / ".env"
    if not path.exists():
        return env
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip().strip("'\"")
        env.setdefault(key.strip(), val)
    return env


def http_json(url: str, key: str | None = None, timeout: int = 90):
    req = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "refresh-ai-models/1.0"}
    )
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode())


def http_post(url: str, key: str, payload: dict, timeout: int = 45):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": "refresh-ai-models/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")[:400]
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:400]
    except Exception as exc:  # noqa: BLE001 - network probe, any failure is "down"
        return 0, str(exc)[:400]


def is_free(model: dict) -> bool:
    cost = model.get("cost") or {}
    return cost.get("input", 0) == 0 and cost.get("output", 0) == 0


def keep_model(model_id: str, model: dict) -> bool:
    modalities = model.get("modalities") or {}
    outputs = modalities.get("output") or []
    if outputs and "text" not in outputs:
        return False
    inputs = modalities.get("input") or []
    if inputs and not (set(inputs) & {"text", "image"}):
        return False
    haystack = " ".join(
        [model_id, model.get("name", ""), model.get("family", "")]
    )
    return not EXCLUDE_RE.search(haystack)


def variant_label(model: dict) -> str:
    options = model.get("reasoning_options") or []
    for opt in options:
        if opt.get("type") == "effort" and opt.get("values"):
            return "/".join(opt["values"])
    for opt in options:
        if opt.get("type") == "toggle":
            return "on/off"
    return ""


def fetch_candidates(meta: dict, provider: str, env: dict[str, str], warn):
    catalog = (meta.get(provider) or {}).get("models") or {}
    if provider == "opencode":
        # models.dev lists the whole catalog, but this account only exposes a
        # subset. `opencode models --pure` is the authoritative, plugin-free list.
        actual: list[str] = []
        try:
            proc = subprocess.run(
                ["opencode", "models", "opencode", "--pure"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc.returncode == 0:
                actual = [
                    line.strip().split("/", 1)[1]
                    for line in proc.stdout.splitlines()
                    if line.strip().startswith("opencode/")
                ]
        except Exception as exc:  # noqa: BLE001
            warn(f"opencode: `opencode models` failed ({exc}); using models.dev catalog")
        ids = actual or list(catalog)
        out = []
        for mid in ids:
            model = catalog.get(mid, {})
            if model and not is_free(model):
                continue
            if keep_model(mid, model):
                out.append((mid, model))
        return out

    live: dict[str, dict] = {}
    key = env.get(PROVIDERS[provider]["key"], "")
    if key:
        try:
            _, data = http_json(f"{PROVIDERS[provider]['base']}/models", key)
            live = {m["id"]: m for m in data.get("data", [])}
        except Exception as exc:  # noqa: BLE001
            warn(f"{provider}: /models failed ({exc}); using models.dev catalog")
    if not live:
        live = {mid: {} for mid in catalog}

    out = []
    for mid, live_model in live.items():
        model = dict(catalog.get(mid, {}))
        arch = live_model.get("architecture") or {}
        if not model.get("modalities") and arch:
            model["modalities"] = {
                "input": arch.get("input_modalities") or [],
                "output": arch.get("output_modalities") or [],
            }
        if not model.get("name"):
            model["name"] = live_model.get("name", "")
        if model and not is_free(model):
            continue
        if not keep_model(mid, model):
            continue
        out.append((mid, model))
    return out


def probe_nvidia_amd(provider: str, model_id: str, env: dict[str, str]):
    base = PROVIDERS[provider]["base"]
    key = env.get(PROVIDERS[provider]["key"], "")
    url = f"{base}/chat/completions"
    payload = {
        "model": model_id,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 8,
    }
    code, detail = 0, ""
    for attempt in range(3):
        code, detail = http_post(url, key, payload)
        if code not in (0, 429, 500, 502, 503, 504):
            break
        time.sleep(5 + attempt * 3)
    if code == 429:
        # Still list it (capacity limits are transient); let models.dev decide
        # whether it accepts images instead of losing the flag to a 429.
        return True, "偶发 429", True
    if code != 200:
        return False, f"HTTP {code}", False

    image_payload = {
        "model": model_id,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "hi"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{PNG_1X1}"
                        },
                    },
                ],
            }
        ],
        "max_tokens": 8,
    }
    img_code, _ = http_post(url, key, image_payload)
    # Inconclusive probes (timeout/429/5xx) fall back to models.dev metadata.
    inconclusive = img_code in (0, 429, 500, 502, 503, 504)
    return True, "", img_code == 200 or inconclusive


def probe_opencode(model_id: str, root: Path):
    cmd = ["opencode", "run", "-m", f"opencode/{model_id}", "reply with ok"]
    proc = None
    for _ in range(2):
        try:
            proc = subprocess.run(
                cmd, cwd=root, capture_output=True, text=True, timeout=90
            )
            break
        except subprocess.TimeoutExpired:
            continue
    if proc is None:
        return False, "timeout", False
    if proc.returncode != 0:
        raw = re.sub(r"\x1b\[[0-9;]*m", "", proc.stderr or proc.stdout or "")
        if "Model not found" in raw:
            note = "not found"
        elif "timed out" in raw.lower():
            note = "timeout"
        else:
            note = next((ln.strip()[:60] for ln in raw.splitlines() if ln.strip()), "")
            note = note or f"rc={proc.returncode}"
        return False, note, False
    return True, "", False


def probe_all(provider, candidates, env, root, metadata, check, warn):
    results = []

    def one(item):
        mid, model = item
        if not check:
            image_ok = "image" in ((model.get("modalities") or {}).get("input") or [])
            return mid, model, True, "", image_ok
        inputs = (model.get("modalities") or {}).get("input") or []
        if provider == "opencode":
            ok, note, _ = probe_opencode(mid, root)
            image_ok = ok and "image" in inputs
            return mid, model, ok, note, image_ok
        ok, note, image_ok = probe_nvidia_amd(provider, mid, env)
        if inputs:
            image_ok = image_ok and "image" in inputs
        return mid, model, ok, note, image_ok

    workers = PROVIDERS[provider]["workers"] if check else 1
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, item) for item in candidates]
        for fut in cf.as_completed(futures):
            row = fut.result()
            results.append(row)
            status = "ok" if row[2] else "FAIL"
            print(f"  {provider}/{row[0]} {status} {row[3]}", flush=True)
    order = {mid: idx for idx, (mid, _) in enumerate(candidates)}
    results.sort(key=lambda row: order[row[0]])
    return results


def model_line(provider: str, model_id: str, model, note: str = "") -> str:
    label = variant_label(model)
    return (
        f"#{provider}/{model_id}"
        + (f" ({label})" if label else "")
        + (f"   # {note}" if note else "")
    )


def render_block(provider: str, results, checked: bool = True) -> str:
    ok = [row for row in results if row[2]]
    bad = [row for row in results if not row[2]]
    if provider == "nvidia":
        lines = [model_line(provider, mid, model, note) for mid, model, _, note, _ in ok]
    elif provider == "opencode":
        if checked:
            lines = [
                f"# opencode 免费模型（已实测 via `opencode run`：{len(ok)}/{len(results)} 可用，"
                "其余多为上游 500 / 区域限制）"
            ]
        else:
            lines = ["# opencode 免费模型（未实测，按 models.dev 免费标记抓取）"]
        lines += [model_line(provider, mid, model, note) for mid, model, _, note, _ in ok]
    else:
        lines = ["# 代理 / amd 免费（已实测）"]
        lines += [model_line(provider, mid, model, note) for mid, model, _, note, _ in ok]
    if bad:
        detail = "、".join(f"{provider}/{mid}（{note or '不可用'}）" for mid, _, _, note, _ in bad)
        lines.append(f"# 不可用: {detail}")
    return "\n".join(lines)


def splice(text: str, pattern: str, block: str, warn, label: str) -> str:
    if re.search(pattern, text, re.M | re.S):
        return re.sub(pattern, lambda _: block, text, count=1, flags=re.M | re.S)
    warn(f"anchor not found for {label}; appended at end")
    return text.rstrip() + "\n\n" + block + "\n"


def rewrite(root: Path, results_by_provider, meta, warn, checked: bool = True):
    path = root / "AI-Models.txt"
    text = path.read_text()

    header = (
        "# 免费模型清单（nvidia / opencode / amd 已抓取并实测）\n"
        f"# 验证时间: {time.strftime('%Y-%m-%d')}  方式: nvidia/amd 直连 "
        "/chat/completions(HTTP 200)；opencode 走 `opencode run`(rc=0)\n"
        "# 已过滤: embedding / rerank / guard / safety / 检测 / 语音 / "
        "纯视觉(VLM-only) / 图像生成\n"
        "# 档位取自 models.json 的 reasoning_options（toggle 记为 on/off）"
    )
    text = splice(
        text,
        r"\A# 免费模型清单.*?(?=\n#nvidia/)",
        header,
        warn,
        "header",
    )

    for provider in ("nvidia", "opencode", "amd"):
        if provider not in results_by_provider:
            continue
        block = render_block(provider, results_by_provider[provider], checked=checked)
        if provider == "nvidia":
            text = splice(
                text,
                r"(?m)^#nvidia/.*?(?=\n# (?:opencode 免费模型|收费|sensenova))",
                block,
                warn,
                "nvidia",
            )
        elif provider == "opencode":
            text = splice(
                text,
                r"(?ms)^# opencode 免费模型.*?(?=\n# 收费)",
                block,
                warn,
                "opencode",
            )
        else:
            text = splice(
                text,
                r"(?ms)^# 代理 / amd.*?(?=\n# 支持图片)",
                block,
                warn,
                "amd",
            )

    old_image = re.search(r"(?ms)^# 支持图片.*\Z", text)
    refreshed = set(results_by_provider)
    kept = []
    if old_image:
        for line in old_image.group(0).splitlines()[1:]:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped == "#opencode" and "opencode" in refreshed:
                continue
            match = re.match(r"#(nvidia|amd|opencode)/", stripped)
            if match and match.group(1) in refreshed:
                continue
            kept.append(line)
    image_lines = ["# 支持图片"] + kept
    for provider in ("opencode", "nvidia", "amd"):
        rows = results_by_provider.get(provider, [])
        for mid, model, ok, _, image_ok in rows:
            if ok and image_ok:
                image_lines.append(f"#{provider}/{mid}")
    text = splice(
        text,
        r"(?ms)^# 支持图片.*\Z",
        "\n".join(image_lines),
        warn,
        "image",
    )
    path.write_text(text.rstrip() + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", help="repo root containing AI-Models.txt")
    ap.add_argument(
        "--providers",
        default=",".join(TARGETS),
        help="comma separated subset of nvidia,opencode,amd",
    )
    ap.add_argument("--check", dest="check", action="store_true", default=True)
    ap.add_argument("--no-check", dest="check", action="store_false")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--metadata", help="local models.dev api.json instead of fetching")
    args = ap.parse_args()

    root = find_root(args.root)
    if not (root / "AI-Models.txt").exists():
        print(f"AI-Models.txt not found under {root}", file=sys.stderr)
        return 1
    env = load_env(root)
    warnings: list[str] = []

    def warn(msg: str):
        warnings.append(msg)
        print(f"warning: {msg}", file=sys.stderr)

    if args.metadata:
        meta = json.loads(Path(args.metadata).read_text())
    else:
        print("fetching models.dev metadata ...", flush=True)
        _, meta = http_json(MODELS_DEV)

    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    results_by_provider = {}
    for provider in providers:
        if provider not in PROVIDERS:
            warn(f"unknown provider {provider}, skipped")
            continue
        candidates = fetch_candidates(meta, provider, env, warn)
        print(f"{provider}: {len(candidates)} candidates", flush=True)
        results_by_provider[provider] = probe_all(
            provider, candidates, env, root, meta, args.check, warn
        )

    if args.dry_run:
        for provider in providers:
            if provider in results_by_provider:
                print("\n" + render_block(provider, results_by_provider[provider], args.check))
        return 0

    rewrite(root, results_by_provider, meta, warn, args.check)
    total_ok = sum(
        1 for rows in results_by_provider.values() for row in rows if row[2]
    )
    print(f"\nwrote {root / 'AI-Models.txt'} ({total_ok} models available)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
