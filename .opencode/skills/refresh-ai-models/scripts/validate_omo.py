#!/usr/bin/env python3
"""Validate omo.jsonc against omo.md.

Checks coverage, duplicate models, variant support (where AI-Models.txt knows the
variant list), provider diversity for primary models, and the speed ordering:
agnes > sensenova > discovery > opencode > amd > nvidia.

Exit code 1 on errors, 0 with warnings otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

AGENTS = [
    "sisyphus",
    "metis",
    "prometheus",
    "atlas",
    "hephaestus",
    "oracle",
    "momus",
    "explore",
    "librarian",
    "multimodal-looker",
    "sisyphus-junior",
]
CATEGORIES = [
    "visual-engineering",
    "artistry",
    "ultrabrain",
    "deep",
    "deep-high",
    "deep-low",
    "quick",
    "unspecified-high",
    "unspecified-low",
    "writing",
    "git",
    "general",
]
SPEED = {
    "agnes": 0,
    "sensenova": 1,
    "discovery": 2,
    "opencode": 3,
    "opencode-go": 3,
    "amd": 4,
    "nvidia": 5,
}


def load_jsonc(path: Path):
    lines = []
    for line in path.read_text().splitlines():
        if line.lstrip().startswith("//"):
            continue
        lines.append(line)
    return json.loads("\n".join(lines))


def load_model_variants(path: Path) -> dict[str, list[str]]:
    models: dict[str, list[str]] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line.startswith("#"):
            continue
        body = line[1:].strip()
        body = body.split("#", 1)[0].strip()
        match = re.match(r"^([^\s(]+)\s*(?:\(([^)]*)\))?", body)
        if not match:
            continue
        name = match.group(1)
        if "/" not in name:
            continue
        variants = [v.strip() for v in (match.group(2) or "").split("/") if v.strip()]
        models[name] = variants
    return models


def entry_model(entry) -> tuple[str, str | None]:
    if isinstance(entry, str):
        return entry, None
    return entry.get("model", ""), entry.get("reasoning")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    args = ap.parse_args()
    root = Path(args.root).resolve()
    config = load_jsonc(root / "omo.jsonc")
    known = load_model_variants(root / "AI-Models.txt")

    block = config.get("[opencode]") or {}
    agents = block.get("agents") or {}
    categories = block.get("categories") or {}

    errors: list[str] = []
    warnings: list[str] = []

    for name in AGENTS:
        if name not in agents:
            errors.append(f"missing agent: {name}")
    for name in CATEGORIES:
        if name not in categories:
            errors.append(f"missing category: {name}")

    primary_providers: dict[str, list[str]] = {}
    for group_name, group in (("agent", agents), ("category", categories)):
        for name, spec in group.items():
            if not isinstance(spec, dict):
                errors.append(f"{group_name}/{name}: not an object")
                continue
            if not isinstance(spec.get("model"), str):
                errors.append(
                    f"{group_name}/{name}: model must be a string "
                    "(put reasoning next to it, not inside model)"
                )
            entries = [spec.get("model")] + list(spec.get("fallback_models") or [])
            seen: set[str] = set()
            ranks: list[tuple[int, str]] = []
            for entry in entries:
                if entry is None:
                    continue
                model, reasoning = entry_model(entry)
                if not model:
                    errors.append(f"{group_name}/{name}: entry without model")
                    continue
                if model in seen:
                    errors.append(f"{group_name}/{name}: duplicate model {model}")
                seen.add(model)
                provider = model.split("/", 1)[0]
                if provider in SPEED:
                    ranks.append((SPEED[provider], model))
                if reasoning:
                    variants = known.get(model)
                    if variants is None:
                        warnings.append(
                            f"{group_name}/{name}: {model} not in AI-Models.txt "
                            f"(cannot verify reasoning={reasoning})"
                        )
                    elif variants == ["on", "off"]:
                        errors.append(
                            f"{group_name}/{name}: {model} only supports on/off, "
                            f"got reasoning={reasoning}"
                        )
                    elif variants and reasoning not in variants:
                        errors.append(
                            f"{group_name}/{name}: {model} variants {variants}, "
                            f"got reasoning={reasoning}"
                        )
            if ranks:
                rank_values = [rank for rank, _ in ranks]
                if any(b < a for a, b in zip(rank_values, rank_values[1:])):
                    ordered = [model for _, model in ranks]
                    warnings.append(
                        f"{group_name}/{name}: speed order not monotonic: "
                        + " -> ".join(ordered)
                    )
            primary, _ = entry_model(spec.get("model"))
            primary_providers.setdefault(primary.split("/", 1)[0], []).append(
                f"{group_name}/{name}"
            )

    repeated = {p: places for p, places in primary_providers.items() if len(places) > 1}
    for provider, places in repeated.items():
        warnings.append(
            f"provider {provider} is primary for {len(places)} roles: "
            + ", ".join(places)
        )

    for msg in errors:
        print(f"ERROR {msg}")
    for msg in warnings:
        print(f"WARN  {msg}")
    if errors:
        print(f"\n{len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"\nok, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
