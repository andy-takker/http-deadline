"""Figures drawn only from raw files of one run directory.

    uv run python -m tools.plot_results results/<run-id> [--out derived] [--compact]
        [--allow-invalid]

Runs whose manifest is not valid or whose validation failed are refused unless
--allow-invalid is given; such figures get an "INVALID RUN" title prefix.

F01 timeline_<scenario>.png  one representative operation per policy
F06 outcomes_<scenario>.png  useful / late / failed per policy
Representative operation: the measured operation whose duration is closest
to the median of its (scenario, policy) cell; its operation_id goes in the title.
"""

import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.artist import Artist
from matplotlib.patches import Patch

from http_deadline.domains.entities import PolicyId
from http_deadline.domains.metrics import nearest_rank
from tools.results_io import (
    num,
    publishable,
    read_csv,
    read_json,
    read_jsonl,
    scenario_dirs,
)

LABELS = {p.value: p.label for p in PolicyId}
PHASE_STYLE = {
    "semaphore wait": ("#bdbdbd", "//"),
    "pool wait": ("#9e9e9e", "\\\\"),
    "attempt": ("#4a78b5", ""),
    "backoff": ("#e0c068", ".."),
}
OUTCOME_RU = {
    "success": "успех",
    "deadline_exceeded": "бюджет истёк",
    "attempts_exhausted": "попытки исчерпаны",
    "externally_cancelled": "отменено снаружи",
    "upstream_error": "ошибка зависимости",
}
PHASE_NAMES = {
    "semaphore wait": "ожидание семафора",
    "pool wait": "ожидание соединения в пуле",
    "attempt": "HTTP-попытка",
    "backoff": "пауза между попытками",
}
OUTCOME_STYLE = {
    "success in budget": "#3b7a57",
    "success late": "#9fcf9a",
    "deadline_exceeded": "#c0504d",
    "attempts_exhausted": "#e08b5a",
    "upstream_error": "#7f7f7f",
    "externally_cancelled": "#8064a2",
    "other": "#000000",
}


def representative(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    """Closest-to-median measured operation per policy."""
    by_policy: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if row["role"] == "measured":
            by_policy[row["policy_id"]].append(row)
    chosen = {}
    for policy, group in by_policy.items():
        median = nearest_rank([num(r["duration_ms"]) or 0 for r in group], 0.5) or 0
        chosen[policy] = min(
            group, key=lambda r: abs((num(r["duration_ms"]) or 0) - median)
        )
    return chosen


def phases(
    events: list[dict[str, Any]], t0: float, end: float
) -> list[tuple[str, float, float]]:
    """(phase, start_ms, end_ms) relative to t0; interrupted phases end at ``end``."""
    out = []
    starts: dict[tuple[str, Any], float] = {}
    pairs = {
        "semaphore_wait_started": (
            "semaphore wait",
            ("semaphore_acquired", "semaphore_wait_interrupted"),
        ),
        "pool_wait_started": ("pool wait", ("pool_wait_finished",)),
        "attempt_started": ("attempt", ("attempt_finished", "attempt_cancelled")),
        "backoff_started": ("backoff", ("backoff_finished", "backoff_interrupted")),
    }
    closers = {c: name for name, (_, cs) in pairs.items() for c in cs}
    for event in sorted(events, key=lambda e: e["seq"]):
        name, attempt = event["event"], event.get("attempt_no")
        offset = float(event["offset_ms"]) - t0
        if name in pairs:
            starts[(pairs[name][0], attempt)] = offset
        elif name in closers:
            phase = pairs[closers[name]][0]
            key = (phase, attempt)
            if key in starts:
                out.append((phase, starts.pop(key), offset))
    for (phase, _), start in starts.items():
        out.append((phase, start, end))
    return out


def plot_timeline(  # noqa: C901 - one figure, several optional decorations
    scenario_dir: Path,
    out_dir: Path,
    *,
    policies: list[str] | None = None,
    labels: dict[str, str] | None = None,
    title: str | None = None,
    xmax: float | None = None,
    filename: str | None = None,
    nested: bool = False,
    headers_mark: bool = False,
) -> None:
    """Default: every policy, lab labels. Compact figures pass a subset,
    plain-language labels, a shorter title and a fixed x-range."""
    rows = read_csv(scenario_dir / "operations.csv")
    manifest = read_json(scenario_dir / "manifest.json")
    events = read_jsonl(scenario_dir / "client-events.jsonl")
    by_op: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        if event.get("operation_id"):
            by_op[event["operation_id"]].append(event)
    chosen = representative(rows)
    budget = num(rows[0]["budget_ms"]) or 0
    order: list[str] = [p.value for p in PolicyId if p.value in chosen]
    if policies is not None:
        order = [p for p in policies if p in chosen]
    names = labels or LABELS
    used: set[str] = set()
    fig, ax = plt.subplots(figsize=(10, 0.9 * len(order) + 2.0))
    for index, policy in enumerate(order):
        row = chosen[policy]
        t0 = num(row["started_offset_ms"]) or 0
        duration = num(row["duration_ms"]) or 0
        y = len(order) - index - 1
        events = by_op[row["operation_id"]]
        for phase, start, end in phases(events, t0, duration):
            used.add(phase)
            color, hatch = PHASE_STYLE[phase]
            height = 0.55 if phase == "attempt" else 0.3
            if nested and phase == "attempt":
                # hollow outline: the adapter call, with queue/exchange inside
                ax.barh(
                    y,
                    end - start,
                    left=start,
                    height=height,
                    fill=False,
                    edgecolor="black",
                    linewidth=1.0,
                )
                continue
            ax.barh(
                y,
                end - start,
                left=start,
                height=height,
                color=color,
                hatch=hatch,
                edgecolor="black",
                linewidth=0.5,
            )
        if nested:
            for start, end in exchange_intervals(events, t0, duration):
                ax.barh(
                    y,
                    end - start,
                    left=start,
                    height=0.3,
                    color=PHASE_STYLE["attempt"][0],
                    edgecolor="black",
                    linewidth=0.5,
                )
        if headers_mark:
            for offset in marks(events, "headers_received", t0):
                ax.plot(
                    [offset, offset], [y - 0.35, y + 0.35], color="black", linewidth=1.5
                )
                ax.text(
                    offset + 8, y + 0.36, "заголовки получены", fontsize=7, va="bottom"
                )
                if duration - offset > 200:
                    ax.text(
                        (offset + duration) / 2,
                        y,
                        "чтение тела",
                        fontsize=8,
                        ha="center",
                        va="center",
                        color="white",
                    )
        enforced = num(row["enforced_deadline_offset_ms"])
        if enforced is not None:
            ax.plot(
                [enforced - t0] * 2,
                [y - 0.45, y + 0.45],
                color="#c0504d",
                linestyle=":",
                linewidth=1.5,
            )
        ax.text(
            duration + 8,
            y,
            f"{_outcome_text(row['outcome'], labels)} ({duration:.0f} мс)",
            va="center",
            fontsize=8,
        )
    ax.axvline(budget, color="#c0504d", linewidth=1.2)
    ax.set_yticks(range(len(order)))
    ax.set_yticklabels([names[p] for p in reversed(order)])
    ax.set_xlabel("мс от t0 (вход в операцию, до семафора); часы loop.time()")
    longest = max(num(chosen[p]["duration_ms"]) or 0 for p in order)
    enforced_max = max(
        (num(chosen[p]["enforced_deadline_offset_ms"]) or 0)
        - (num(chosen[p]["started_offset_ms"]) or 0)
        for p in order
    )
    ax.set_xlim(
        0, xmax if xmax is not None else max(longest, budget, enforced_max) * 1.25
    )
    n = sum(1 for r in rows if r["role"] == "measured" and r["policy_id"] == order[0])
    prefix = "INVALID RUN: " if publishable(scenario_dir) else ""
    ax.set_title(
        prefix
        + (
            title
            or f"{scenario_dir.name}: одна операция на политику, ближайшая к медиане "
            f"(N={n} на политику, warmup=healthy, run={manifest['run_id']})"
        ),
        fontsize=10 if title else 9,
    )
    handles: list[Artist] = [
        Patch(facecolor=c, hatch=h, edgecolor="black", label=PHASE_NAMES[name])
        for name, (c, h) in PHASE_STYLE.items()
        if name in used and not (nested and name == "attempt")
    ]
    if nested:
        handles.append(
            Patch(fill=False, edgecolor="black", label="вызов HTTP-адаптера")
        )
        handles.append(
            Patch(
                facecolor=PHASE_STYLE["attempt"][0],
                edgecolor="black",
                label="обмен с сервером",
            )
        )
    if any(num(chosen[p]["enforced_deadline_offset_ms"]) is not None for p in order):
        handles.append(
            plt.Line2D(
                [],
                [],
                color="#c0504d",
                linestyle=":",
                label="граница timeout_at политики",
            )
        )
    handles.append(
        plt.Line2D(
            [], [], color="#c0504d", label=f"бюджет операции: t0 + {budget:.0f} мс"
        )
    )
    ax.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.28),
        fontsize=8,
        ncol=3,
        frameon=False,
    )
    ids = ", ".join(f"{LABELS[p]}={chosen[p]['operation_id']}" for p in order)
    fig.text(
        0.01,
        0.01,
        f"N={n} на политику, операция ближайшая к медиане; {ids}; "
        f"run={manifest['run_id']}",
        fontsize=6,
        color="#555555",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out_dir / (filename or f"timeline_{scenario_dir.name}.png"), dpi=150)
    plt.close(fig)


def exchange_intervals(
    events: list[dict[str, Any]], t0: float, end: float
) -> list[tuple[float, float]]:
    """From request headers sent to the end of the attempt: bytes on the wire."""
    out = []
    ends: dict[Any, float] = {}
    for event in events:
        if event["event"] in ("attempt_finished", "attempt_cancelled"):
            ends[event.get("attempt_no")] = float(event["offset_ms"]) - t0
    for event in events:
        if event["event"] == "request_headers_sent" and event.get("attempt_no"):
            start = float(event["offset_ms"]) - t0
            out.append((start, ends.get(event.get("attempt_no"), end)))
    return out


def _outcome_text(outcome: str, labels: dict[str, str] | None) -> str:
    return OUTCOME_RU.get(outcome, outcome) if labels else outcome


def marks(events: list[dict[str, Any]], name: str, t0: float) -> list[float]:
    return [float(e["offset_ms"]) - t0 for e in events if e["event"] == name]


COMPACT_FIGURES: list[dict[str, Any]] = [
    {
        "scenario": "semaphore_wait",
        "policies": ["retry_cycle_deadline", "operation_deadline"],
        "labels": {
            "retry_cycle_deadline": "бюджет\nпосле семафора",
            "operation_deadline": "бюджет\nдо семафора",
        },
        "title": (
            "Семафор занят 1100 мс: бюджет после семафора ждёт, "
            "бюджет до семафора останавливается"
        ),
        "xmax": 1300,
        "filename": "compact_semaphore_wait.png",
    },
    {
        "scenario": "slow_headers",
        "policies": ["retries_per_attempt", "operation_deadline"],
        "labels": {
            "retries_per_attempt": "таймаут\nна попытку",
            "operation_deadline": "бюджет\nна операцию",
        },
        "title": "Три попытки с таймаутом 400 мс заняли полторы секунды",
        "xmax": 1700,
        "filename": "compact_slow_headers.png",
    },
    {
        "scenario": "pool_wait",
        "policies": ["retries_per_attempt", "operation_deadline"],
        "labels": {
            "retries_per_attempt": "таймаут\nна попытку",
            "operation_deadline": "бюджет\nна операцию",
        },
        "title": "Пул занят 1100 мс: очередь за соединением уже внутри HTTP-вызова",
        "xmax": 1300,
        "filename": "compact_pool_wait.png",
        "nested": True,
    },
    {
        "scenario": "slow_body",
        "policies": ["retries_per_attempt", "operation_deadline"],
        "labels": {
            "retries_per_attempt": "таймаут\nна попытку",
            "operation_deadline": "бюджет\nна операцию",
        },
        "title": "Заголовки через 2 мс, полное тело через 1146 мс",
        "xmax": 1300,
        "filename": "compact_slow_body.png",
        "headers_mark": True,
    },
]


def plot_compact(run_dir: Path, out_dir: Path) -> None:
    for figure in COMPACT_FIGURES:
        spec = dict(figure)
        scenario_dir = run_dir / str(spec.pop("scenario"))
        plot_timeline(scenario_dir, out_dir, **spec)
        print(f"{scenario_dir.name}: {figure['filename']} -> {out_dir}")


def plot_outcomes(scenario_dir: Path, out_dir: Path) -> None:
    rows = [
        r for r in read_csv(scenario_dir / "operations.csv") if r["role"] == "measured"
    ]
    manifest = read_json(scenario_dir / "manifest.json")
    order = [p.value for p in PolicyId if any(r["policy_id"] == p.value for r in rows)]
    counts: dict[str, dict[str, int]] = {p: defaultdict(int) for p in order}
    for row in rows:
        key = row["outcome"]
        if key == "success":
            key = (
                "success in budget"
                if row["success_within_budget"] == "true"
                else "success late"
            )
        elif key not in OUTCOME_STYLE:
            key = "other"
        counts[row["policy_id"]][key] += 1
    fig, ax = plt.subplots(figsize=(8, 3.2))
    bottoms = [0.0] * len(order)
    for outcome, color in OUTCOME_STYLE.items():
        values = [counts[p][outcome] for p in order]
        if not any(values):
            continue
        ax.bar(
            [LABELS[p] for p in order],
            values,
            bottom=bottoms,
            color=color,
            label=outcome,
            edgecolor="black",
            linewidth=0.4,
        )
        for i, v in enumerate(values):
            if v:
                ax.text(
                    i,
                    bottoms[i] + v / 2,
                    str(v),
                    ha="center",
                    va="center",
                    fontsize=8,
                    color="white",
                )
        bottoms = [b + v for b, v in zip(bottoms, values, strict=True)]
    n = {p: sum(counts[p].values()) for p in order}
    ax.set_ylabel("операций")
    per_policy = ", ".join(str(n[p]) for p in order)
    prefix = "INVALID RUN: " if publishable(scenario_dir) else ""
    ax.set_title(
        f"{prefix}{scenario_dir.name}: исходы по политикам "
        f"(N на политику: {per_policy}; run={manifest['run_id']})",
        fontsize=9,
    )
    ax.legend(fontsize=7, loc="upper right")
    fig.tight_layout()
    fig.savefig(out_dir / f"outcomes_{scenario_dir.name}.png", dpi=150)
    plt.close(fig)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write(__doc__ or "")
        return 2
    run_dir = Path(argv[1])
    allow_invalid = "--allow-invalid" in argv
    args = [a for a in argv if a not in ("--compact", "--allow-invalid")]
    out_dir = (
        Path(args[3]) if len(args) > 3 and args[2] == "--out" else run_dir / "derived"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    refused = [p for d in scenario_dirs(run_dir) for p in publishable(d)]
    if refused and not allow_invalid:
        for problem in refused:
            print(f"refusing to plot: {problem}")
        return 3
    if "--compact" in argv:
        plot_compact(run_dir, out_dir)
        return 0
    for scenario_dir in scenario_dirs(run_dir):
        plot_timeline(scenario_dir, out_dir)
        plot_outcomes(scenario_dir, out_dir)
        print(f"{scenario_dir.name}: timeline + outcomes -> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
