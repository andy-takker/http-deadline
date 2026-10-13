"""Rebuild article figures from the unchanged published run.

From the repository root: .venv/bin/python docs/article/build_figures.py
Uses the lab's phase extraction and representative-operation selection.
"""

import hashlib
import json
import sys
import tarfile
from pathlib import Path

ARTICLE = Path(__file__).resolve().parent
LAB = ARTICLE.parents[1]
sys.path.insert(0, str(LAB))

import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from tools.plot_results import (
    COMPACT_FIGURES,
    OUTCOME_RU,
    exchange_intervals,
    marks,
    phases,
    representative,
)
from tools.results_io import publishable, read_csv

RUN = LAB / "results/published-2026-09-21"
COLORS = {
    "semaphore wait": "#BFC8CB",
    "pool wait": "#BFC8CB",
    "attempt": "#269D9C",
    "backoff": "#DDC99D",
}
INK = "#293337"
MUTED = "#677579"
DEADLINE = "#D4544D"

TITLES = {
    "semaphore_wait": "Очередь перед HTTP-запросом",
    "slow_headers": "Таймауты попыток складываются",
    "pool_wait": "Очередь внутри HTTP-вызова",
    "slow_body": "Заголовки ещё не весь ответ",
}


def main() -> None:
    provenance = {}
    with tarfile.open(RUN / "events.tar.gz") as archive:
        for spec in COMPACT_FIGURES:
            scenario = spec["scenario"]
            source = RUN / scenario
            assert not publishable(source), f"Invalid results: {scenario}"
            checksums = {
                name: digest
                for digest, name in (
                    line.split("  ", 1)
                    for line in (source / "checksums.sha256").read_text().splitlines()
                )
            }
            raw = archive.extractfile(
                f"{RUN.name}/{scenario}/client-events.jsonl"
            ).read()
            for name, content in (
                ("client-events.jsonl", raw),
                ("operations.csv", (source / "operations.csv").read_bytes()),
            ):
                assert hashlib.sha256(content).hexdigest() == checksums[name]
            events = [json.loads(line) for line in raw.splitlines() if line.strip()]
            rows = read_csv(source / "operations.csv")
            chosen = representative(rows)
            fig, ax = plt.subplots(figsize=(6, 4))
            fig.subplots_adjust(left=0.075, right=0.965, top=0.79, bottom=0.22)
            fig.text(
                0.075,
                0.94,
                TITLES[scenario],
                fontsize=13,
                fontweight="bold",
                color=INK,
            )
            fig.text(
                0.075,
                0.865,
                "Бюджет · 1000 мс",
                fontsize=10,
                color=DEADLINE,
            )
            ax.set(xlim=(0, spec["xmax"]), ylim=(0, 2), yticks=[])
            ax.set_xticks(
                [0, 500, 1000, 1500] if scenario == "slow_headers" else [0, 500, 1000]
            )
            ax.set_axisbelow(True)
            ax.grid(axis="x", color="#EDF0F0", linewidth=0.7)
            ax.tick_params(axis="x", labelsize=9, length=0, pad=7, colors=MUTED)
            for spine in ax.spines.values():
                spine.set_visible(False)
            selected = []
            for index, policy in enumerate(spec["policies"]):
                y = 1.28 - index * 0.91
                row = chosen[policy]
                duration = float(row["duration_ms"])
                t0 = float(row["started_offset_ms"])
                op = [e for e in events if e.get("operation_id") == row["operation_id"]]
                assert op and 0 < duration < spec["xmax"]
                assert (
                    sum(
                        r["role"] == "measured" and r["policy_id"] == policy
                        for r in rows
                    )
                    == 90
                )
                intervals = phases(op, t0, duration)
                if scenario == "pool_wait":
                    intervals = [p for p in intervals if p[0] == "pool wait"]
                    intervals += [
                        ("attempt", a, b)
                        for a, b in exchange_intervals(op, t0, duration)
                    ]
                for phase, start, end in intervals:
                    assert -1 <= start <= end <= duration + 1
                    if end - start < 0.1:
                        continue
                    ax.barh(
                        y,
                        end - start,
                        left=start,
                        height=0.22,
                        color=COLORS[phase],
                        edgecolor="white",
                        linewidth=0.5,
                        zorder=3,
                    )
                ax.vlines(
                    float(row["budget_ms"]),
                    y - 0.19,
                    y + 0.19,
                    color=DEADLINE,
                    linewidth=1.6,
                    linestyles=(0, (3, 2)),
                    zorder=5,
                )
                label = spec["labels"][policy].replace("\n", " ").capitalize()
                ax.text(0, y + 0.43, label, fontsize=10.5, color=MUTED)
                ax.text(
                    0,
                    y + 0.24,
                    f"{OUTCOME_RU[row['outcome']].capitalize()} · {duration:.0f} мс",
                    fontsize=11,
                    fontweight="bold",
                    color=INK,
                )
                if scenario == "slow_body":
                    headers = marks(op, "headers_received", t0)
                    assert len(headers) == 1
                    ax.plot(
                        headers[0],
                        y,
                        marker="o",
                        markersize=3.5,
                        color=INK,
                        zorder=6,
                        clip_on=False,
                    )
                    ax.text(
                        0,
                        y - 0.26,
                        f"Заголовки: {headers[0]:.0f} мс",
                        fontsize=9,
                        color=MUTED,
                    )
                selected.append(
                    {"operation_id": row["operation_id"], "duration_ms": duration}
                )
            legend = []
            if scenario in ("semaphore_wait", "pool_wait"):
                phase = (
                    "semaphore wait" if scenario == "semaphore_wait" else "pool wait"
                )
                legend.append(
                    Patch(
                        facecolor=COLORS[phase],
                        label="Ожидание слота"
                        if scenario == "semaphore_wait"
                        else "Ожидание соединения",
                    )
                )
            legend.append(
                Patch(
                    facecolor=COLORS["attempt"],
                    label="Чтение тела"
                    if scenario == "slow_body"
                    else "Обмен с сервером"
                    if scenario == "pool_wait"
                    else "HTTP-попытка",
                )
            )
            if scenario == "slow_headers":
                legend.append(
                    Patch(
                        facecolor=COLORS["backoff"],
                        label="Пауза между попытками",
                    )
                )
            fig.legend(
                handles=legend,
                loc="lower left",
                bbox_to_anchor=(0.06, 0.015),
                frameon=False,
                fontsize=9,
                labelcolor=INK,
                ncol=2,
                handlelength=1.1,
                handleheight=0.7,
                columnspacing=1.4,
            )
            fig.text(
                0.075, 0.105, "Время от входа в операцию, мс", fontsize=9, color=MUTED
            )
            name = f"article_{scenario}.png"
            fig.savefig(ARTICLE / "assets" / name, dpi=200, facecolor="white")
            plt.close(fig)
            provenance[name] = {
                "run": RUN.name,
                "n_per_policy": 90,
                "operations": selected,
            }
            print(name, selected)
    (ARTICLE / "assets/figure-sources.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
