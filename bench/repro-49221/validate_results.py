#!/usr/bin/env python3
"""离线校验 #49221 结果，输出单次实验的相位统计和证据限制。"""

import argparse
import json
import math
import re
import statistics
import sys
from pathlib import Path


_PHASES = {
    "judgment": (("seed", 1), ("serial", 1), ("burst16-a", 16), ("burst16-b", 16),
                 ("burst32", 32), ("repeat32-a", 32), ("repeat32-b", 32)),
    "gradient": (("seed", 1), ("serial", 1), ("burst4", 4), ("burst8", 8),
                 ("burst16", 16), ("burst32", 32)),
}
_METRIC = "sglang:storage_prefetch_unfulfilled_tokens_total"
# 新标签仍须逐项核对。报告中只允许出现已知名称，避免回显输入中的任意字符串。
_REASONS = {
    "storage_transfer", "deadline", "already_cached", "dropped", "anchor_lost",
    "device_covered", "below_threshold", "host_capacity", "unservable_prefix",
    "cache_admission_shortfall", "device_capacity",
}


class ValidationError(ValueError):
    pass


def _expect(condition, path, reason):
    if not condition:
        raise ValidationError(f"{path} {reason}")


def _object(value, path):
    _expect(isinstance(value, dict), path, "缺少对象或格式错误")
    return value


def _text(value, path):
    _expect(isinstance(value, str) and value.strip(), path, "应为非空字符串")
    return value


def _count(value, path, *, minimum=0):
    _expect(type(value) is int and value >= minimum, path, f"应为不小于 {minimum} 的整数")
    return value


def _number(value, path, *, positive=False):
    _expect(type(value) in (int, float) and math.isfinite(value), path, "应为有限数值")
    _expect(value > 0 if positive else value >= 0, path, "数值超出允许范围")
    return value


def _check_server(server, backend):
    _object(server, "server")
    for key in ("tp_size", "dp_size", "pp_size", "attn_cp_size"):
        _expect(_count(server.get(key), f"server.{key}") == 1, f"server.{key}", "应为 1")
    for key in ("enable_hierarchical_cache", "enable_metrics", "enable_cache_report"):
        _expect(server.get(key) is True, f"server.{key}", "应开启")
    _expect(server.get("speculative_algorithm") is None, "server.speculative_algorithm", "应关闭")
    _expect(server.get("hicache_host_memory_mode") in ("cache", "buffer_only"),
            "server.hicache_host_memory_mode", "未知模式")
    _expect(server.get("hicache_write_policy") == "write_through",
            "server.hicache_write_policy", "要求 write_through")
    _expect(server.get("hicache_storage_backend") == backend,
            "server.hicache_storage_backend", "与预期不符")
    usage = _object(server.get("memory_usage"), "server.memory_usage")
    _count(usage.get("token_capacity"), "server.memory_usage.token_capacity", minimum=1)


def _request(row, path, args, seen, *, cold=False):
    _object(row, path)
    rid = _text(row.get("rid"), path + ".rid")
    _expect(rid not in seen, path + ".rid", "重复请求")
    seen.add(rid)
    salt = _text(row.get("cache_salt"), path + ".cache_salt")
    prefix = args["prefix_tokens"]
    for field, length in (("input_token_count", prefix), ("prompt_tokens", prefix),
                          ("completion_tokens", args["max_new_tokens"]),
                          ("output_token_events", args["max_new_tokens"])):
        if field == "prompt_tokens" and row.get(field) is None:
            continue
        key = f"{path}.{field}"
        _expect(_count(row.get(field), key) == length, key, "与负载长度不符")
    ttft = _number(row.get("ttft_s"), path + ".ttft_s", positive=True)
    total = _number(row.get("total_s"), path + ".total_s", positive=True)
    _expect(ttft <= total, path + ".ttft_s", "超过请求总耗时")
    cached = _count(row.get("cached_tokens"), path + ".cached_tokens")
    key = path + ".cached_tokens_details"
    details = _object(row.get("cached_tokens_details"), key)
    hits = sum(_count(details.get(tier), f"{key}.{tier}") for tier in ("device", "host", "storage"))
    _expect(cached <= prefix and hits <= prefix, key, "命中数超过输入长度")
    # 旧版 L3 允许 cached_tokens 为零且 storage 为正。
    _expect(not cached or hits, key, "缓存命中缺少分层明细")
    if cold:
        _expect(not cached and not hits, path, "冷探针存在命中")
    return salt


def _summary(rows, saved, path):
    _object(saved, path)
    ttfts = [row["ttft_s"] for row in rows]
    cached = [row["cached_tokens"] for row in rows]
    storage = [row["cached_tokens_details"]["storage"] for row in rows]
    counts = {
        "n": len(rows), "cached_tokens_sum": sum(cached),
        "storage_hit_requests": sum(n > 0 for n in storage), "storage_tokens_sum": sum(storage),
    }
    for key, expected in counts.items():
        field = f"{path}.{key}"
        _expect(_count(saved.get(key), field) == expected, field, "与请求统计不符")
    stats = {
        "ttft_median_s": statistics.median(ttfts), "ttft_mean_s": statistics.fmean(ttfts),
        "cached_tokens_median": statistics.median(cached),
    }
    for key, expected in stats.items():
        field = f"{path}.{key}"
        value = _number(saved.get(key), field)
        correct = (value == expected if key == "cached_tokens_median"
                   else math.isclose(value, expected, rel_tol=1e-9, abs_tol=1e-12))
        _expect(correct, field, "与请求统计不符")
    return {**counts, **stats, "storage_hit_rate": counts["storage_hit_requests"] / len(rows)}


def _snapshot(snapshot, previous, path):
    _object(snapshot, path)
    reasons = {}
    for name, value in snapshot.items():
        if name.startswith(_METRIC):
            match = re.fullmatch(_METRIC + r'\{reason="([^"]+)"\}', name)
            _expect(match, path, "reason 标签格式错误")
            reasons[match[1]] = _number(value, path)
        elif value is not None:
            _number(value, path)
    for name, value in previous.items():
        if value is not None:
            _expect(snapshot.get(name) is not None, path, "累计计数器消失")
            _expect(snapshot[name] >= value, path, "累计计数器回退")
    return reasons


def _counters(phase, path, previous, limitations):
    before = _snapshot(phase.get("counters_before"), previous, path + ".counters_before")
    after = _snapshot(phase.get("counters_after"), phase["counters_before"], path + ".counters_after")
    field = path + ".unfulfilled_deltas"
    saved = _object(phase.get("unfulfilled_deltas"), field)
    _expect(saved.keys() == after.keys(), field, "reason 集合与快照不符")
    deltas = {}
    for reason, value in after.items():
        delta = value - before.get(reason, 0)
        _expect(_number(saved[reason], field) == delta, field, "与计数器差值不符")
        deltas[reason] = delta
    if not after:
        limitations.append(f"{path} 未采集 reason 计数器")
    unknown = deltas.keys() - _REASONS
    if unknown:
        limitations.append(f"{path} 含未识别的 reason，报告仅列额外总数")
    return {
        "unfulfilled_deltas": {k: v for k, v in deltas.items() if k in _REASONS},
        "other_unfulfilled_tokens": _number(sum(deltas[k] for k in deltas if k in unknown), field),
    }


def _drain(phase, path, limitations):
    value = _object(phase.get("drain"), path)
    converged = value.get("converged")
    _expect(type(converged) is bool, path + ".converged", "应为布尔值")
    for key, metric in (("acked", "sglang:backuped_tokens_total"),
                        ("enqueued", "sglang:hicache_backup_tokens_total")):
        if value.get(key) is None:
            continue
        field = f"{path}.{key}"
        sample = _number(value[key], field)
        before = phase["counters_before"].get(metric)
        after = phase["counters_after"].get(metric)
        _expect((before is None or before <= sample) and (after is None or sample <= after),
                field, "排空采样超出前后快照范围")
    acked, enqueued = value.get("acked"), value.get("enqueued")
    caught_up = acked >= enqueued if acked is not None and enqueued is not None else None
    if not converged:
        limitations.append(f"{path} 未收敛")
    elif not caught_up:
        limitations.append(f"{path} 未确认 acked 追平 enqueued")
    return {"drain_converged": converged, "backup_caught_up": caught_up}


def _profile(args, events, phases):
    start, end = args.get("profile_start_phase"), args.get("profile_end_phase")
    if start is None and end is None:
        _expect(events == [], "profile_events", "未启用剖析却记录了事件")
        return
    names = [name for name, _ in phases]
    _expect(start in names and end in names and names.index(start) <= names.index(end),
            "args.profile_start_phase", "剖析起止相位不合法")
    _expect(isinstance(events, list) and len(events) == 2, "profile_events", "要求一对起止事件")
    previous = 0
    for index, (event, phase) in enumerate((("start", start), ("stop", end))):
        path = f"profile_events[{index}]"
        entry = _object(events[index], path)
        _expect(entry.get("event") == event and entry.get("phase") == phase, path, "事件或相位不符")
        t = _number(entry.get("t"), path + ".t")
        _expect(t >= previous, path + ".t", "时间顺序错误")
        previous = t


def validate_record(record: object) -> dict:
    _object(record, "record")
    _expect(_count(record.get("schema_version"), "schema_version") == 1, "schema_version", "版本不符")
    _expect(record.get("benchmark") == "sglang-hicache-admission-shortfall", "benchmark", "名称不符")
    _text(record.get("run_id"), "run_id")
    args = _object(record.get("args"), "args")
    _expect("profile_admin_key" not in args, "args.profile_admin_key", "结果包不得包含认证参数")
    if record.get("status") == "failed":
        _text(record.get("error"), "error")
        return {"status": "failed"}
    _expect(record.get("status") == "complete", "status", "需要已结束的结果包")
    commit = _text(args.get("sglang_commit"), "args.sglang_commit")
    _expect(re.fullmatch("[0-9a-fA-F]{40}", commit), "args.sglang_commit", "需要完整的提交号")
    for key in ("requests", "prefix_tokens", "max_new_tokens"):
        _count(args.get(key), f"args.{key}", minimum=1)
    backend = _text(args.get("expected_storage_backend"), "args.expected_storage_backend")
    _check_server(record.get("server"), backend)
    plan = _text(args.get("phase_set"), "args.phase_set")
    _expect(plan in _PHASES, "args.phase_set", "未知相位集合")
    phases = record.get("phases")
    _expect(isinstance(phases, list) and len(phases) == len(_PHASES[plan]), "phases", "相位数不符")
    reports, limitations = [], []
    seen = set()
    previous = {}
    for i, (name, concurrency) in enumerate(_PHASES[plan]):
        path = f"phases[{i}]"
        phase = _object(phases[i], path)
        _expect(phase.get("phase") == name, path + ".phase", "相位顺序不符")
        field = path + ".concurrency"
        _expect(_count(phase.get("concurrency"), field) == concurrency, field, "并发度不符")
        _number(phase.get("wall_s"), path + ".wall_s", positive=True)
        rows = phase.get("requests")
        _expect(isinstance(rows, list) and len(rows) == args["requests"], path + ".requests", "样本数不符")
        salts = [_request(row, f"{path}.requests[{j}]", args, seen) for j, row in enumerate(rows)]
        if i == 0:
            _expect(len(set(salts)) == len(salts), path + ".requests", "cache_salt 重复")
            seed_salts = salts
        else:
            _expect(salts == seed_salts, path + ".requests", "cache_salt 与 seed 顺序不符")
        stats = _summary(rows, phase.get("summary"), path + ".summary")
        if name == "serial" and not stats["storage_hit_requests"]:
            limitations.append("serial 无 storage 命中")
        counters = _counters(phase, path, previous, limitations)
        previous = phase["counters_after"]
        drain = _drain(phase, path + ".drain", limitations)
        reports.append({"phase": name, **stats, **counters, **drain})
    _profile(args, record.get("profile_events", []), _PHASES[plan])
    cold = _request(record.get("cold_probe"), "cold_probe", args, seen, cold=True)
    _expect(cold not in seed_salts, "cold_probe.cache_salt", "冷探针复用了负载的 salt")
    return {"status": "complete", "scope": "单次相位统计，不能单独判定复现或归因",
            "limitations": limitations, "phases": reports}


def _unique_keys(pairs):
    obj = dict(pairs)
    _expect(len(obj) == len(pairs), "JSON", "包含重复字段")
    return obj


def _finite_float(text):
    value = float(text)
    _expect(math.isfinite(value), "JSON", "包含非有限数值")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="本地 #49221 JSON 结果包")
    args = parser.parse_args(argv)
    try:
        record = json.loads(args.result.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys,
                            parse_float=_finite_float, parse_constant=_finite_float)
        report = validate_record(record)
        output = json.dumps(report, ensure_ascii=False, allow_nan=False)
    except ValidationError as exc:
        print(f"结果包校验失败，{exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, OverflowError, RecursionError):
        print("无法读取有效的 JSON 结果包或数值越界", file=sys.stderr)
        return 2
    if report["status"] == "failed":
        print("结果包状态为 failed，实验未完成", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
