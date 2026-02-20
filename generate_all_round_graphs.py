#!/usr/bin/env python3

from __future__ import annotations

from pathlib import Path
from typing import Iterable

import matplotlib.pyplot as plt
import pandas as pd


ROOT = Path("/Users/tp25573/Desktop/prosp-prep-3-analy")
LOGS_DIR = ROOT / "logs-generated"
PLOTS_DIR = ROOT / "plots" / "all_rounds"
MANIFEST_PATH = PLOTS_DIR / "plot_manifest.csv"

TEAM_LOG_PATTERNS = {
    "FrankfurtHedgehogs": "timo-round{round_num}.log",
    "AlphaAnimals": "cartert27-round{round_num}.log",
    "camel_case_jmerle": "jmerle-round{round_num}-submission.log",
}

ROUNDS = [1, 2, 3, 4, 5]
TEAM_ORDER = ["FrankfurtHedgehogs", "AlphaAnimals", "camel_case_jmerle"]


def parse_activities(log_path: Path) -> pd.DataFrame:
    in_activities = False
    saw_header = False
    rows: list[dict[str, object]] = []

    with log_path.open("r", encoding="utf-8") as file:
        for raw in file:
            line = raw.rstrip("\n")

            if not in_activities:
                if line == "Activities log:":
                    in_activities = True
                continue

            if not saw_header:
                if line.startswith("day;timestamp;product;"):
                    saw_header = True
                continue

            if line.startswith("Trade History:"):
                break

            if not line:
                continue

            parts = line.split(";")
            if len(parts) < 17:
                continue

            try:
                day = int(parts[0])
                timestamp = int(parts[1])
                product = parts[2]
                mid_price = float(parts[15])
                pnl = float(parts[16])
            except ValueError:
                continue

            rows.append(
                {
                    "day": day,
                    "timestamp": timestamp,
                    "product": product,
                    "mid_price": mid_price,
                    "pnl": pnl,
                }
            )

    return pd.DataFrame(rows)


def final_product_totals(df: pd.DataFrame) -> pd.DataFrame:
    # For each day+product, keep the final timestamp row. Then sum over days.
    finals = (
        df.sort_values(["day", "timestamp"])
        .groupby(["day", "product"], as_index=False)
        .tail(1)[["day", "product", "pnl"]]
    )
    totals = finals.groupby("product", as_index=False)["pnl"].sum()
    return totals.rename(columns={"pnl": "pnl_total"})


def build_continuous_product_pnl(df: pd.DataFrame, product: str) -> pd.DataFrame:
    product_df = df[df["product"] == product].sort_values(["day", "timestamp"]).copy()
    if product_df.empty:
        return product_df

    offset = 0.0
    out_frames = []

    for day in sorted(product_df["day"].unique()):
        day_df = product_df[product_df["day"] == day].copy()
        day_df["pnl_continuous"] = day_df["pnl"] + offset
        offset += float(day_df["pnl"].iloc[-1])
        out_frames.append(day_df)

    return pd.concat(out_frames, ignore_index=True)


def available_teams_for_round(round_num: int) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for team, pattern in TEAM_LOG_PATTERNS.items():
        log_path = LOGS_DIR / pattern.format(round_num=round_num)
        if log_path.exists():
            out[team] = log_path
    return out


def sorted_products(reference_df: pd.DataFrame) -> list[str]:
    # Keep a deterministic order by first appearance in time.
    product_first_ts = (
        reference_df.groupby("product", as_index=False)["timestamp"]
        .min()
        .sort_values(["timestamp", "product"])
    )
    return product_first_ts["product"].tolist()


def plot_mid_price(
    product: str,
    reference_team: str,
    reference_df: pd.DataFrame,
    out_path: Path,
) -> None:
    data = reference_df[reference_df["product"] == product].sort_values("timestamp")
    if data.empty:
        return

    fig, ax = plt.subplots(figsize=(14, 5))
    ax.plot(data["timestamp"], data["mid_price"], linewidth=1.2)
    ax.set_title(f"{product} Mid Price ({reference_team} log, market data)")
    ax.set_xlabel("Timestamp")
    ax.set_ylabel("Mid Price")
    ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_product_pnl_by_team(
    product: str,
    round_num: int,
    team_data: dict[str, pd.DataFrame],
    out_path: Path,
) -> None:
    fig, ax = plt.subplots(figsize=(14, 5))

    drawn = 0
    for team in TEAM_ORDER:
        if team not in team_data:
            continue

        continuous = build_continuous_product_pnl(team_data[team], product)
        if continuous.empty:
            continue

        ax.plot(continuous["timestamp"], continuous["pnl_continuous"], label=team, linewidth=1.7)
        drawn += 1

    if drawn == 0:
        plt.close(fig)
        return

    ax.set_title(f"{product} Cumulative PnL by Team (Round {round_num})")
    ax.set_xlabel("Timestamp")
    ax.set_ylabel("PnL")
    ax.legend()
    ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_round_product_comparison(
    round_num: int,
    products: Iterable[str],
    team_data: dict[str, pd.DataFrame],
    out_path: Path,
) -> None:
    products = list(products)
    team_totals = {team: final_product_totals(df) for team, df in team_data.items()}

    width = 0.24
    offsets = {
        "FrankfurtHedgehogs": -width,
        "AlphaAnimals": 0.0,
        "camel_case_jmerle": width,
    }

    fig_width = max(14, len(products) * 1.1)
    fig, ax = plt.subplots(figsize=(fig_width, 5))

    for i, product in enumerate(products):
        for team in TEAM_ORDER:
            if team not in team_totals:
                continue
            match = team_totals[team][team_totals[team]["product"] == product]
            value = float(match["pnl_total"].iloc[0]) if not match.empty else 0.0
            ax.bar(i + offsets[team], value, width=width, label=team if i == 0 else None)

    ax.set_xticks(range(len(products)))
    ax.set_xticklabels(products, rotation=25, ha="right")
    ax.set_title(f"Round {round_num} Final PnL by Product and Team")
    ax.set_ylabel("PnL")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)
    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def plot_round_total_comparison(
    round_num: int,
    team_data: dict[str, pd.DataFrame],
    out_path: Path,
) -> None:
    rows = []
    for team, df in team_data.items():
        total = float(final_product_totals(df)["pnl_total"].sum())
        rows.append({"team": team, "round_total": total})

    totals_df = pd.DataFrame(rows).sort_values("round_total", ascending=False)

    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.bar(totals_df["team"], totals_df["round_total"])
    ax.set_title(f"Round {round_num} Total PnL by Team")
    ax.set_ylabel("PnL")
    ax.grid(axis="y", alpha=0.2)
    ax.tick_params(axis="x", rotation=10)

    for bar, value in zip(bars, totals_df["round_total"]):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{value:,.0f}",
            ha="center",
            va="bottom",
            fontsize=9,
        )

    fig.tight_layout()
    fig.savefig(out_path, dpi=160)
    plt.close(fig)


def main() -> None:
    PLOTS_DIR.mkdir(parents=True, exist_ok=True)

    manifest_rows: list[dict[str, str]] = []

    for round_num in ROUNDS:
        round_team_logs = available_teams_for_round(round_num)
        if not round_team_logs:
            print(f"Skipping round {round_num}: no logs found")
            continue

        team_data: dict[str, pd.DataFrame] = {}
        for team, log_path in round_team_logs.items():
            team_data[team] = parse_activities(log_path)

        reference_team = "camel_case_jmerle" if "camel_case_jmerle" in team_data else next(iter(team_data))
        reference_df = team_data[reference_team]
        products = sorted_products(reference_df)

        round_dir = PLOTS_DIR / f"round{round_num}"
        product_price_dir = round_dir / "mid_price"
        product_pnl_dir = round_dir / "pnl_by_team"
        product_price_dir.mkdir(parents=True, exist_ok=True)
        product_pnl_dir.mkdir(parents=True, exist_ok=True)

        for product in products:
            safe_product = product.lower()
            mid_path = product_price_dir / f"{safe_product}.png"
            pnl_path = product_pnl_dir / f"{safe_product}.png"

            plot_mid_price(product, reference_team, reference_df, mid_path)
            plot_product_pnl_by_team(product, round_num, team_data, pnl_path)

            manifest_rows.append(
                {
                    "round": str(round_num),
                    "product": product,
                    "plot_type": "mid_price",
                    "path": str(mid_path),
                }
            )
            manifest_rows.append(
                {
                    "round": str(round_num),
                    "product": product,
                    "plot_type": "pnl_by_team",
                    "path": str(pnl_path),
                }
            )

        round_product_path = round_dir / "round_product_pnl_comparison.png"
        round_total_path = round_dir / "round_total_pnl_by_team.png"

        plot_round_product_comparison(round_num, products, team_data, round_product_path)
        plot_round_total_comparison(round_num, team_data, round_total_path)

        manifest_rows.append(
            {
                "round": str(round_num),
                "product": "ALL",
                "plot_type": "round_product_pnl_comparison",
                "path": str(round_product_path),
            }
        )
        manifest_rows.append(
            {
                "round": str(round_num),
                "product": "ALL",
                "plot_type": "round_total_pnl_by_team",
                "path": str(round_total_path),
            }
        )

        print(f"Round {round_num}: generated plots for {len(products)} products")

    manifest_df = pd.DataFrame(manifest_rows)
    manifest_df.to_csv(MANIFEST_PATH, index=False)
    print(f"Wrote manifest: {MANIFEST_PATH}")


if __name__ == "__main__":
    main()

