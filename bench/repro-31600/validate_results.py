#!/usr/bin/env python3
"""Validate a HiCache L2 benchmark result package before using its data."""

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

_REQUIRED_COUNTERS = (
    "sglang:hicache_backup_tokens_total",
    "sglang:evicted_tokens_total",
    "sglang:load_back_tokens_total",
)
_EXPECTED_SERVER_CONFIG = {
    "tp_size": 1,
    "dp_size": 1,
    "pp_size": 1,
    "attn_cp_size": 1,
    "speculative_algorithm": None,
    "enable_hierarchical_cache": True,
    "enable_metrics": True,
    "enable_cache_report": True,
}
_ALLOWED_HOST_MEMORY_MODES = ("cache", "buffer_only")
_FAILURE_CLASSES = {
    "config",
    "not_backed_up",
    "index_evicted",
    "storage_read_failed",
    "transfer_anomaly",
    "unknown",
}


class ValidationError(ValueError):
    """Raised when a result package is structurally or semantically invalid."""


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _number(value: object, label: str, *, positive: bool = False) -> float:
    _expect(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value),
        f"{label} 必须是有限数字",
    )
    if positive:
        _expect(value > 0, f"{label} 必须大于 0")
    return float(value)


def _cached_details(result: dict, label: str) -> dict[str, int]:
    details = result.get("cached_tokens_details")
    _expect(isinstance(details, dict), f"{label} 缺少 cached_tokens_details")
    normalized = {}
    for key in ("device", "host", "storage"):
        value = details.get(key)
        _number(value, f"{label}.cached_tokens_details.{key}")
        _expect(int(value) == value and value >= 0, f"{label}.{key} 必须是非负整数")
        normalized[key] = int(value)
    return normalized


def _validate_generation(
    result: dict, label: str, prompt_len: int, max_new_tokens: int
) -> dict[str, int]:
    _expect(isinstance(result, dict), f"{label} 必须是对象")
    for key, expected in (
        ("input_token_count", prompt_len),
        ("output_token_events", max_new_tokens),
        ("prompt_tokens", prompt_len),
        ("completion_tokens", max_new_tokens),
    ):
        if key == "prompt_tokens" and result.get(key) is None:
            continue
        if key == "completion_tokens" and key not in result:
            continue
        count = result.get(key)
        _expect(type(count) is int and count == expected, f"{label}.{key} 应为 {expected}")
    _number(result.get("ttft_s"), f"{label}.ttft_s", positive=True)
    total_s = _number(result.get("total_s"), f"{label}.total_s", positive=True)
    _expect(total_s >= result["ttft_s"], f"{label}.total_s 不能小于 ttft_s")
    details = _cached_details(result, label)
    cached = result.get("cached_tokens", 0)
    _expect(type(cached) is int and 0 <= cached <= prompt_len, f"{label}.cached_tokens 无效")
    # 历史 L3 服务可能报告 cached_tokens=0 但 storage>0。
    _expect(not cached or any(details.values()), f"{label} 报告缓存命中却无分层明细")
    _expect(
        sum(details.values()) <= prompt_len,
        f"{label} 缓存 token 数超过输入 token 数",
    )
    return details


def _validate_snapshot(snapshot: object, label: str) -> None:
    _expect(isinstance(snapshot, dict), f"{label} 必须是对象")
    for name, value in snapshot.items():
        if value is not None:  # 服务可能还未创建该计数序列。
            key = f"{label}.{name}"
            _expect(_number(value, key) >= 0, f"{key} 快照不能为负")


def _bin_bytes(entries: list) -> int:
    total = 0
    for entry in entries:
        _expect(isinstance(entry, dict), "存储快照条目必须是对象")
        name = entry.get("name")
        _expect(isinstance(name, str), "存储快照缺少文件名")
        if name.endswith(".bin"):
            size = entry.get("size")
            _expect(type(size) is int and size >= 0, "存储页 size 必须是非负整数")
            total += size
    return total


def _validate_summary(summary: dict, trials: list, key: str, phase: str) -> None:
    stats = summary.get(key)
    _expect(isinstance(stats, dict), f"summary.{key} 缺失")
    _expect(stats.get("n") == len(trials), f"{key} 摘要数量不一致")
    results = [trial["results"][phase] for trial in trials]
    ttfts = [result["ttft_s"] for result in results]
    for field, expected in (
        ("ttft_median_s", statistics.median(ttfts)),
        ("ttft_mean_s", statistics.fmean(ttfts)),
        ("total_median_s", statistics.median(result["total_s"] for result in results)),
    ):
        if field in stats:
            label = f"summary.{key}.{field}"
            value = _number(stats[field], label, positive=True)
            _expect(math.isclose(value, expected, rel_tol=1e-9), f"{label} 与原始测量不一致")


def _validate_commit(value: object) -> None:
    _expect(isinstance(value, str) and len(value) == 40, "sglang-commit 必须是 40 位 SHA")
    _expect(
        all(char in "0123456789abcdefABCDEF" for char in value),
        "sglang-commit 必须是十六进制 SHA",
    )


def _validate_complete(record: dict) -> dict:
    args = record.get("args")
    _expect(isinstance(args, dict), "complete 结果缺少 args")
    _validate_commit(args.get("sglang_commit"))

    num_trials = args.get("num_trials")
    _expect(type(num_trials) is int and num_trials > 0, "num_trials 无效")
    max_new_tokens = args.get("max_new_tokens")
    _expect(type(max_new_tokens) is int and max_new_tokens > 0, "max_new_tokens 无效")
    prefix_tokens = args.get("prefix_tokens")
    tail_tokens = args.get("tail_tokens")
    _expect(
        type(prefix_tokens) is int
        and type(tail_tokens) is int
        and prefix_tokens > 0
        and tail_tokens > 0,
        "prefix_tokens 或 tail_tokens 无效",
    )
    evict_request_tokens = args.get("evict_request_tokens")
    _expect(
        type(evict_request_tokens) is int and evict_request_tokens > 0,
        "evict_request_tokens 无效",
    )
    prompt_len = prefix_tokens + tail_tokens
    min_host_hit_ratio = _number(
        args.get("min_host_hit_ratio"), "min_host_hit_ratio"
    )
    _expect(0 < min_host_hit_ratio <= 1, "min_host_hit_ratio 必须位于 (0, 1]")
    # 旧包（6afee75f 时代）无该键；diagnostic = 实验 0 双臂的判定输入
    # 模式：R storage=0 是矩阵数据而非结构错误（设计文档 §4）。
    expect_mode = args.get("expect_mode", "strict")
    _expect(
        expect_mode in ("strict", "diagnostic"),
        f"expect_mode={expect_mode!r} 无效",
    )

    server = record.get("server")
    _expect(isinstance(server, dict), "complete 结果缺少 server")
    for key, expected in _EXPECTED_SERVER_CONFIG.items():
        _expect(server.get(key) == expected, f"server.{key} 不符合基准边界")
    _expect(
        server.get("hicache_host_memory_mode") in _ALLOWED_HOST_MEMORY_MODES,
        f"server.hicache_host_memory_mode="
        f"{server.get('hicache_host_memory_mode')!r} 不在允许的取值内",
    )
    expected_backend = args.get("expected_storage_backend")
    _expect(
        server.get("hicache_storage_backend") == expected_backend,
        f"server.hicache_storage_backend={server.get('hicache_storage_backend')!r} "
        f"与 args.expected_storage_backend={expected_backend!r} 不一致",
    )
    _expect(
        server.get("hicache_write_policy") == "write_through",
        "write policy 不符合基准边界",
    )
    memory_usage = server.get("memory_usage")
    _expect(isinstance(memory_usage, dict), "server 缺少 memory_usage")
    capacity = _number(memory_usage.get("token_capacity"), "device token_capacity", positive=True)

    eviction = record.get("eviction")
    _expect(isinstance(eviction, dict), "complete 结果缺少 eviction")
    evict_requests = eviction.get("num_requests")
    _expect(
        type(evict_requests) is int and evict_requests > 0,
        "eviction.num_requests 无效",
    )
    _expect(
        eviction.get("request_tokens") == evict_request_tokens,
        "eviction.request_tokens 与 args 不一致",
    )
    if "device_token_capacity" in eviction:
        _expect(eviction["device_token_capacity"] == capacity, "驱逐容量与服务端不一致")
    target = args.get("evict_total_tokens")
    if target is None and "evict_factor" in args:
        factor = _number(args["evict_factor"], "evict_factor")
        _expect(factor > 1, "未指定驱逐总量时 evict_factor 必须大于 1")
        target = math.ceil(capacity * factor)
    if target is None:
        target = eviction.get("target_total_tokens")
    if target is not None:
        _expect(type(target) is int and target > 0, "驱逐目标必须为正整数")
        _expect(eviction.get("target_total_tokens") == target, "驱逐目标与参数不一致")
        _expect(
            evict_requests == (target + evict_request_tokens - 1) // evict_request_tokens,
            "驱逐请求数与目标 token 数不一致",
        )

    phases = record.get("phases")
    _expect(isinstance(phases, dict), "complete 结果缺少 phases")
    writes = phases.get("W")
    evictions = phases.get("E")
    _expect(
        isinstance(writes, list) and len(writes) == num_trials,
        "W 阶段数量不一致",
    )
    _expect(
        isinstance(evictions, list) and len(evictions) == evict_requests,
        "E 阶段数量不一致",
    )
    for index, result in enumerate(writes):
        _validate_generation(result, f"W[{index}]", prompt_len, max_new_tokens)
    for index, result in enumerate(evictions):
        _validate_generation(result, f"E[{index}]", evict_request_tokens, max_new_tokens)

    plan = record.get("measurement_plan")
    trials = record.get("trials")
    _expect(
        isinstance(plan, list) and len(plan) == num_trials,
        "measurement_plan 数量不一致",
    )
    _expect(
        isinstance(trials, list) and len(trials) == num_trials,
        "trials 数量不一致",
    )
    if "seed" in args:
        _expect(type(args["seed"]) is int, "seed 必须是整数")
        expected = [["R", "P"] if i % 2 == 0 else ["P", "R"] for i in range(num_trials)]
        random.Random(args["seed"]).shuffle(expected)
        _expect(plan == expected, "measurement_plan 与随机种子不一致")
    ratios = []
    all_cold = True
    for index, (order, trial) in enumerate(zip(plan, trials)):
        _expect(order in (["R", "P"], ["P", "R"]), f"trial {index} 顺序无效")
        _expect(isinstance(trial, dict), f"trial {index} 必须是对象")
        _expect(trial.get("trial") == index, f"trial {index} 编号不一致")
        _expect(trial.get("order") == order, f"trial {index} 顺序记录不一致")
        results = trial.get("results")
        _expect(isinstance(results, dict), f"trial {index} 缺少 results")
        _expect(set(results) == {"R", "P"}, f"trial {index} 必须同时包含 R/P")
        r_details = _validate_generation(
            results["R"], f"trial {index}.R", prompt_len, max_new_tokens
        )
        p_details = _validate_generation(
            results["P"], f"trial {index}.P", prompt_len, max_new_tokens
        )
        all_cold = all_cold and not any(r_details.values())
        missed = (
            expected_backend is not None
            and expect_mode == "diagnostic"
            and r_details["storage"] == 0
        )
        _expect(
            results["R"].get("l3_diagnostic_miss", False) is missed,
            f"trial {index}.R 的 l3_diagnostic_miss 与模式或 storage 不一致",
        )
        if expected_backend is not None:
            if expect_mode == "strict":
                _expect(
                    r_details["storage"] > 0,
                    f"trial {index}.R 未形成 L3 命中",
                )
        else:
            _expect(
                (r_details["host"] + r_details["storage"]) / prompt_len >= min_host_hit_ratio,
                f"trial {index}.R 的分层命中率不足",
            )
        _expect(sum(p_details.values()) == 0, f"trial {index}.P 不是冷 prefill")
        ratio = results["R"]["ttft_s"] / results["P"]["ttft_s"]
        _number(trial.get("ttft_ratio_r_over_p"), f"trial {index}.ratio", positive=True)
        _expect(
            math.isclose(trial["ttft_ratio_r_over_p"], ratio, rel_tol=1e-9),
            f"trial {index}.ratio 与原始 TTFT 不一致",
        )
        ratios.append(ratio)

    metrics = record.get("metrics")
    _expect(isinstance(metrics, dict), "complete 结果缺少 metrics")
    deltas = metrics.get("counter_deltas")
    _expect(isinstance(deltas, dict), "complete 结果缺少 counter_deltas")
    before = metrics.get("counters_before", {})
    after = metrics.get("counters_after")
    _validate_snapshot(before, "counters_before")
    if "counters_after" in metrics:
        _validate_snapshot(after, "counters_after")
    stages = metrics.get("stage_counters", {})
    _expect(isinstance(stages, dict), "stage_counters 必须是对象")
    for stage, snapshot in stages.items():
        _validate_snapshot(snapshot, stage)
    if after is not None and "post_measure" in stages:
        _expect(stages["post_measure"] == after, "post_measure 与 counters_after 不一致")
    cold_diagnostic = expected_backend is not None and expect_mode == "diagnostic" and all_cold
    for name in _REQUIRED_COUNTERS:
        delta = _number(deltas.get(name), f"metrics.counter_deltas.{name}")
        allow_zero = cold_diagnostic and name == "sglang:load_back_tokens_total"
        _expect(
            delta > 0 or (allow_zero and delta == 0),
            f"指标 {name} 没有有效增量，无法证明目标缓存路径已执行",
        )
        if after is not None:
            _expect(name in before, f"counters_before 缺少 {name}")
            _expect(after.get(name) is not None, f"counters_after 缺少 {name}")
    # 新增指标不要求正增量。旧服务未导出时允许缺席或 None。
    for name, value in deltas.items():
        if value is not None and name not in _REQUIRED_COUNTERS:
            _number(value, f"metrics.counter_deltas.{name}")
        if after is None or name not in after:
            continue
        if after[name] is None:
            _expect(value is None, f"{name} 无结束快照却报告了增量")
        else:
            expected = after[name] - (before.get(name) or 0)
            _expect(
                value is not None and math.isclose(value, expected, rel_tol=1e-9),
                f"{name} 增量与快照不一致",
            )

    if expected_backend is not None:
        _expect(
            all(key in stages for key in ("post_write", "post_evict", "post_measure")),
            "L3 complete 包缺少分阶段 counter 快照（metrics.stage_counters）",
        )
        name = "sglang:backuped_tokens_total"
        backuped_delta = 0
        if name in before:
            backuped_delta = (stages["post_evict"].get(name) or 0) - (before[name] or 0)
        snapshots = record.get("storage_snapshots")
        bin_growth = None
        if isinstance(snapshots, dict):
            pre = snapshots.get("pre_write")
            post = snapshots.get("post_evict")
            if isinstance(pre, list) and isinstance(post, list):
                bin_growth = _bin_bytes(post) - _bin_bytes(pre)
        _expect(
            backuped_delta > 0 or (bin_growth is not None and bin_growth > 0),
            "L3 complete 包缺少 L3 落盘证据：backuped_tokens_total 无增量 "
            "且 .bin 无增长——不能仅凭 cached_tokens_details.storage 声称经过 L3",
        )

    summary = record.get("summary")
    _expect(isinstance(summary, dict), "complete 结果缺少 summary")
    _validate_summary(summary, trials, "reload", "R")
    _validate_summary(summary, trials, "cold_prefill", "P")
    median = _number(
        summary.get("paired_ttft_ratio_median"),
        "paired_ttft_ratio_median",
        positive=True,
    )
    expected_median = statistics.median(ratios)
    _expect(math.isclose(median, expected_median, rel_tol=1e-9), "summary ratio 不一致")
    if "l2_slower_than_cold_in_this_run" in summary:
        _expect(
            summary["l2_slower_than_cold_in_this_run"] is (expected_median > 1.0),
            "summary 中的快慢判断与配对 TTFT 不一致",
        )
    _expect(
        summary.get("scope")
        == "single-GPU HiCache L2 microbenchmark; not an issue #31600 reproduction",
        "summary.scope 不符合实验边界",
    )
    return {
        "status": "complete",
        "run_id": record["run_id"],
        "trials": num_trials,
        "paired_ttft_ratio_median": median,
    }


def validate_record(record: object) -> dict:
    _expect(isinstance(record, dict), "结果包根对象必须是 JSON object")
    _expect(record.get("schema_version") == 1, "schema_version 必须为 1")
    _expect(record.get("benchmark") == "sglang-hicache-l2-single-gpu", "benchmark 名称不匹配")
    _expect(isinstance(record.get("run_id"), str) and record["run_id"], "run_id 缺失")
    status = record.get("status")
    _expect(status in ("complete", "failed"), "status 必须是 complete 或 failed")
    if status == "failed":
        _expect(
            isinstance(record.get("error"), str) and record["error"],
            "failed 结果缺少 error",
        )
        classification = record.get("failure_classification")
        if classification is not None:
            _expect(
                isinstance(classification, str) and classification in _FAILURE_CLASSES,
                f"failure_classification={classification!r} 不在已知枚举",
            )
        return {
            "status": "failed",
            "run_id": record["run_id"],
            "error": record["error"],
            "failure_classification": classification,
        }
    return _validate_complete(record)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="workload.py 生成的 JSON 结果包")
    args = parser.parse_args(argv)
    try:
        record = json.loads(args.result.read_text(encoding="utf-8"))
        result = validate_record(record)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        print(f"结果包校验失败：{exc}", file=sys.stderr)
        return 2
    if result["status"] == "failed":
        print(f"结果包结构有效，但基准状态为 failed：{result['error']}", file=sys.stderr)
        return 1
    print(
        f"结果包校验通过：{result['run_id']}；trials={result['trials']}；"
        f"paired_ttft_ratio_median={result['paired_ttft_ratio_median']:.6f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
