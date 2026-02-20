#!/usr/bin/env python3
"""
Zero-dependency visualizer for IMC Prosperity-style data.

Generates:
1) Per-product SVG overview charts
2) A combined mid-price SVG chart
3) summary_stats.csv
4) index.html dashboard

Supports:
- Prices CSV (required)
- Trades CSV (optional, but recommended)
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Visualize Prosperity prices/trades CSV files without external dependencies.")
    parser.add_argument("--input", dest="prices", help="Path to prices_*.csv (backward-compatible alias)")
    parser.add_argument("--prices", dest="prices_alt", help="Path to prices_*.csv")
    parser.add_argument("--trades", default=None, help="Path to trades_*.csv")
    parser.add_argument("--outdir", default="plots-p2", help="Directory for generated files")
    args = parser.parse_args()

    prices = args.prices_alt or args.prices
    if not prices:
        parser.error("Provide a prices file via --input or --prices.")
    args.prices = prices
    return args


def to_float(value: str | None) -> Optional[float]:
    if value is None:
        return None
    value = value.strip()
    if value == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def to_int(value: str | None) -> Optional[int]:
    parsed = to_float(value)
    if parsed is None:
        return None
    return int(parsed)


def quantile(values: List[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def load_prices(path: Path) -> Dict[str, List[Dict[str, float]]]:
    by_product: Dict[str, List[Dict[str, float]]] = {}
    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter=";")
        for row in reader:
            product = (row.get("product") or row.get("symbol") or "").strip()
            if not product:
                continue

            timestamp = to_int(row.get("timestamp"))
            bid_price_1 = to_float(row.get("bid_price_1"))
            ask_price_1 = to_float(row.get("ask_price_1"))
            bid_volume_1 = to_float(row.get("bid_volume_1")) or 0.0
            ask_volume_1 = to_float(row.get("ask_volume_1")) or 0.0
            mid_price = to_float(row.get("mid_price"))
            if mid_price is None and bid_price_1 is not None and ask_price_1 is not None:
                mid_price = 0.5 * (bid_price_1 + ask_price_1)

            if timestamp is None:
                continue

            spread = None
            if bid_price_1 is not None and ask_price_1 is not None:
                spread = ask_price_1 - bid_price_1

            total = abs(bid_volume_1) + abs(ask_volume_1)
            imbalance = (abs(bid_volume_1) - abs(ask_volume_1)) / total if total > 0 else 0.0

            record = {
                "timestamp": float(timestamp),
                "best_bid": bid_price_1,
                "best_ask": ask_price_1,
                "mid_price": mid_price,
                "spread": spread,
                "bid_vol_1": abs(bid_volume_1),
                "ask_vol_1": abs(ask_volume_1),
                "imbalance_l1": imbalance,
            }
            by_product.setdefault(product, []).append(record)

    for product in by_product:
        by_product[product].sort(key=lambda r: r["timestamp"])
    return by_product


def load_trades(path: Path) -> Tuple[Dict[str, List[Dict[str, float]]], List[str]]:
    warnings: List[str] = []
    by_product: Dict[str, List[Dict[str, float]]] = {}
    n_rows = 0
    n_named_rows = 0

    with path.open("r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter=";")
        cols = set(reader.fieldnames or [])
        if "timestamp" not in cols or "price" not in cols or "quantity" not in cols:
            raise ValueError("Trades CSV is missing required columns: timestamp, price, quantity.")

        for row in reader:
            n_rows += 1
            product = (row.get("symbol") or row.get("product") or "").strip()
            if not product:
                continue

            timestamp = to_int(row.get("timestamp"))
            price = to_float(row.get("price"))
            quantity = to_float(row.get("quantity"))
            if timestamp is None or price is None or quantity is None:
                continue

            buyer = (row.get("buyer") or "").strip()
            seller = (row.get("seller") or "").strip()
            if buyer or seller:
                n_named_rows += 1

            by_product.setdefault(product, []).append(
                {
                    "timestamp": float(timestamp),
                    "price": float(price),
                    "quantity": abs(float(quantity)),
                }
            )

    for product in by_product:
        by_product[product].sort(key=lambda r: r["timestamp"])

    if n_rows > 0 and n_named_rows == 0:
        warnings.append("All trade rows are anonymous (empty buyer/seller), so true aggressor side cannot be inferred directly.")
    return by_product, warnings


def non_null(series: List[Optional[float]]) -> List[float]:
    return [v for v in series if v is not None and math.isfinite(v)]


def scale(value: float, src_min: float, src_max: float, dst_min: float, dst_max: float) -> float:
    if src_max <= src_min:
        return 0.5 * (dst_min + dst_max)
    ratio = (value - src_min) / (src_max - src_min)
    return dst_min + ratio * (dst_max - dst_min)


def draw_line_segments(
    x_values: List[float],
    y_values: List[Optional[float]],
    x_min: float,
    x_max: float,
    y_min: float,
    y_max: float,
    x_left: float,
    x_right: float,
    y_top: float,
    y_bottom: float,
    color: str,
    width: float = 1.5,
) -> List[str]:
    paths: List[str] = []
    points: List[Tuple[float, float]] = []

    def flush_segment() -> None:
        nonlocal points
        if not points:
            return
        if len(points) == 1:
            x, y = points[0]
            paths.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{max(1.7, width + 0.2):.2f}" fill="{color}" />')
        else:
            point_str = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
            paths.append(f'<polyline points="{point_str}" fill="none" stroke="{color}" stroke-width="{width}" />')
        points = []

    for x_raw, y_raw in zip(x_values, y_values):
        if y_raw is None or not math.isfinite(y_raw):
            flush_segment()
            continue
        px = scale(x_raw, x_min, x_max, x_left, x_right)
        py = scale(y_raw, y_min, y_max, y_bottom, y_top)
        points.append((px, py))

    flush_segment()
    return paths


def render_panel(
    svg: List[str],
    title: str,
    x_values: List[float],
    series: List[tuple[str, str, List[Optional[float]]]],
    left: int,
    top: int,
    width: int,
    height: int,
) -> None:
    plot_left = left + 65
    plot_right = left + width - 16
    plot_top = top + 26
    plot_bottom = top + height - 28

    all_values: List[float] = []
    for _, _, vals in series:
        all_values.extend(non_null(vals))

    if not all_values or len(x_values) < 2:
        svg.append(f'<text x="{left + 8}" y="{top + 18}" font-size="13" fill="#333">{title} (insufficient data)</text>')
        return

    y_min = min(all_values)
    y_max = max(all_values)
    if math.isclose(y_min, y_max):
        y_min -= 1.0
        y_max += 1.0

    x_min = min(x_values)
    x_max = max(x_values)
    if math.isclose(x_min, x_max):
        x_min -= 1.0
        x_max += 1.0

    svg.append(f'<rect x="{left}" y="{top}" width="{width}" height="{height}" fill="#ffffff" stroke="#d5d9df" />')
    svg.append(f'<text x="{left + 8}" y="{top + 18}" font-size="13" fill="#222">{title}</text>')

    grid_steps = 4
    for i in range(grid_steps + 1):
        gy = scale(i, 0, grid_steps, plot_bottom, plot_top)
        y_value = scale(i, 0, grid_steps, y_min, y_max)
        svg.append(f'<line x1="{plot_left}" y1="{gy:.2f}" x2="{plot_right}" y2="{gy:.2f}" stroke="#eef1f4" stroke-width="1" />')
        svg.append(f'<text x="{left + 6}" y="{gy + 4:.2f}" font-size="10" fill="#6b7280">{y_value:.2f}</text>')

    x_grid_steps = 5
    for i in range(x_grid_steps + 1):
        gx = scale(i, 0, x_grid_steps, plot_left, plot_right)
        x_value = scale(i, 0, x_grid_steps, x_min, x_max)
        svg.append(f'<line x1="{gx:.2f}" y1="{plot_top}" x2="{gx:.2f}" y2="{plot_bottom}" stroke="#f3f5f8" stroke-width="1" />')
        svg.append(f'<text x="{gx - 10:.2f}" y="{plot_bottom + 16}" font-size="10" fill="#6b7280">{int(round(x_value))}</text>')

    legend_x = plot_left
    legend_y = top + 14
    for name, color, values in series:
        svg.append(f'<rect x="{legend_x}" y="{legend_y - 8}" width="8" height="8" fill="{color}" />')
        svg.append(f'<text x="{legend_x + 12}" y="{legend_y}" font-size="11" fill="#374151">{name}</text>')
        legend_x += max(92, 7 * len(name))
        paths = draw_line_segments(
            x_values=x_values,
            y_values=values,
            x_min=x_min,
            x_max=x_max,
            y_min=y_min,
            y_max=y_max,
            x_left=plot_left,
            x_right=plot_right,
            y_top=plot_top,
            y_bottom=plot_bottom,
            color=color,
        )
        svg.extend(paths)


def write_svg(
    output: Path,
    title: str,
    timestamps: List[float],
    panels: List[tuple[str, List[tuple[str, str, List[Optional[float]]]]]],
) -> None:
    width = 1400
    panel_height = 220
    gap = 20
    top_margin = 50
    height = top_margin + len(panels) * (panel_height + gap) + 20

    svg: List[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect x="0" y="0" width="100%" height="100%" fill="#f8fafc" />',
        f'<text x="20" y="30" font-size="20" fill="#111827">{title}</text>',
    ]

    for idx, (panel_title, panel_series) in enumerate(panels):
        panel_top = top_margin + idx * (panel_height + gap)
        render_panel(
            svg=svg,
            title=panel_title,
            x_values=timestamps,
            series=panel_series,
            left=20,
            top=panel_top,
            width=width - 40,
            height=panel_height,
        )

    svg.append("</svg>")
    output.write_text("\n".join(svg), encoding="utf-8")


def aggregate_trades(
    records: List[Dict[str, float]],
    trades: List[Dict[str, float]],
) -> Tuple[List[Optional[float]], List[float], List[float], int]:
    timestamps = [r["timestamp"] for r in records]
    ts_set = set(timestamps)

    buckets: Dict[float, List[Dict[str, float]]] = {}
    unmatched = 0
    for t in trades:
        ts = t["timestamp"]
        if ts not in ts_set:
            unmatched += 1
            continue
        buckets.setdefault(ts, []).append(t)

    vwap: List[Optional[float]] = []
    count: List[float] = []
    volume: List[float] = []
    for ts in timestamps:
        rows = buckets.get(ts, [])
        if not rows:
            vwap.append(None)
            count.append(0.0)
            volume.append(0.0)
            continue
        vol = sum(abs(r["quantity"]) for r in rows)
        pxv = sum(r["price"] * abs(r["quantity"]) for r in rows)
        vwap.append(pxv / vol if vol > 0 else None)
        count.append(float(len(rows)))
        volume.append(float(vol))
    return vwap, count, volume, unmatched


def product_panels(
    records: List[Dict[str, float]],
    trades: List[Dict[str, float]],
) -> tuple[List[float], List[tuple[str, List[tuple[str, str, List[Optional[float]]]]]], int]:
    ts = [r["timestamp"] for r in records]
    bid = [r["best_bid"] for r in records]
    ask = [r["best_ask"] for r in records]
    mid = [r["mid_price"] for r in records]
    spread = [r["spread"] for r in records]
    bid_vol = [r["bid_vol_1"] for r in records]
    ask_vol = [r["ask_vol_1"] for r in records]
    imbalance = [r["imbalance_l1"] for r in records]

    unmatched = 0
    if trades:
        trade_vwap, trade_count, trade_volume, unmatched = aggregate_trades(records, trades)
        panels = [
            (
                "Top-of-Book Prices and Trade VWAP",
                [
                    ("best_bid", "#2563eb", bid),
                    ("best_ask", "#dc2626", ask),
                    ("mid_price", "#111827", mid),
                    ("trade_vwap", "#f59e0b", trade_vwap),
                ],
            ),
            ("Spread", [("spread", "#f97316", spread)]),
            ("Top-of-Book Volumes", [("bid_vol_1", "#16a34a", bid_vol), ("ask_vol_1", "#9333ea", ask_vol)]),
            ("L1 Imbalance", [("imbalance_l1", "#0891b2", imbalance)]),
            ("Trades by Timestamp", [("trade_count", "#0f766e", trade_count), ("trade_volume", "#7c3aed", trade_volume)]),
        ]
    else:
        panels = [
            ("Top-of-Book Prices", [("best_bid", "#2563eb", bid), ("best_ask", "#dc2626", ask), ("mid_price", "#111827", mid)]),
            ("Spread", [("spread", "#f97316", spread)]),
            ("Top-of-Book Volumes", [("bid_vol_1", "#16a34a", bid_vol), ("ask_vol_1", "#9333ea", ask_vol)]),
            ("L1 Imbalance", [("imbalance_l1", "#0891b2", imbalance)]),
        ]

    return ts, panels, unmatched


def combined_mid_chart(by_product: Dict[str, List[Dict[str, float]]]) -> tuple[List[float], List[tuple[str, List[tuple[str, str, List[Optional[float]]]]]]]:
    products = sorted(by_product)
    timestamp_set = set()
    for product in products:
        for r in by_product[product]:
            timestamp_set.add(r["timestamp"])
    timestamps = sorted(timestamp_set)

    color_cycle = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#9333ea", "#0ea5e9", "#e11d48", "#374151"]
    series = []
    for idx, product in enumerate(products):
        by_ts = {r["timestamp"]: r["mid_price"] for r in by_product[product]}
        mids = [by_ts.get(ts) for ts in timestamps]
        series.append((product, color_cycle[idx % len(color_cycle)], mids))
    return timestamps, [("Mid Price by Product", series)]


def build_summary(
    by_product_prices: Dict[str, List[Dict[str, float]]],
    by_product_trades: Dict[str, List[Dict[str, float]]],
    out_csv: Path,
) -> List[Dict[str, float | str]]:
    rows: List[Dict[str, float | str]] = []
    all_products = sorted(set(by_product_prices.keys()) | set(by_product_trades.keys()))

    for product in all_products:
        records = by_product_prices.get(product, [])
        trades = by_product_trades.get(product, [])

        mids = non_null([r["mid_price"] for r in records])
        spreads = non_null([r["spread"] for r in records])
        imbalances = non_null([r["imbalance_l1"] for r in records])

        mid_returns: List[float] = []
        for i in range(1, len(mids)):
            mid_returns.append(mids[i] - mids[i - 1])

        trade_qty_total = sum(abs(t["quantity"]) for t in trades)
        avg_trade_size = trade_qty_total / len(trades) if trades else 0.0

        trade_mid_gap = []
        if records and trades:
            by_ts_mid = {r["timestamp"]: r["mid_price"] for r in records if r["mid_price"] is not None}
            for t in trades:
                mid = by_ts_mid.get(t["timestamp"])
                if mid is not None:
                    trade_mid_gap.append(abs(t["price"] - mid))

        row = {
            "product": product,
            "price_rows": len(records),
            "trade_rows": len(trades),
            "mid_mean": statistics.fmean(mids) if mids else float("nan"),
            "mid_std": statistics.pstdev(mids) if len(mids) > 1 else 0.0,
            "spread_mean": statistics.fmean(spreads) if spreads else float("nan"),
            "spread_median": statistics.median(spreads) if spreads else float("nan"),
            "spread_p90": quantile(spreads, 0.9) if spreads else float("nan"),
            "mean_abs_mid_return": statistics.fmean([abs(v) for v in mid_returns]) if mid_returns else 0.0,
            "imbalance_std": statistics.pstdev(imbalances) if len(imbalances) > 1 else 0.0,
            "trade_qty_total": float(trade_qty_total),
            "avg_trade_size": float(avg_trade_size),
            "mean_abs_trade_mid_gap": statistics.fmean(trade_mid_gap) if trade_mid_gap else float("nan"),
        }
        rows.append(row)

    fieldnames = [
        "product",
        "price_rows",
        "trade_rows",
        "mid_mean",
        "mid_std",
        "spread_mean",
        "spread_median",
        "spread_p90",
        "mean_abs_mid_return",
        "imbalance_std",
        "trade_qty_total",
        "avg_trade_size",
        "mean_abs_trade_mid_gap",
    ]
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return rows


def write_index_html(
    outdir: Path,
    product_files: Dict[str, str],
    combined_file: str,
    summary_rows: List[Dict[str, float | str]],
    warnings: List[str],
) -> None:
    table_rows = []
    for row in summary_rows:
        table_rows.append(
            "<tr>"
            + f"<td>{row['product']}</td>"
            + f"<td>{row['price_rows']}</td>"
            + f"<td>{row['trade_rows']}</td>"
            + f"<td>{float(row['mid_mean']):.4f}</td>"
            + f"<td>{float(row['mid_std']):.4f}</td>"
            + f"<td>{float(row['spread_mean']):.4f}</td>"
            + f"<td>{float(row['spread_median']):.4f}</td>"
            + f"<td>{float(row['spread_p90']):.4f}</td>"
            + f"<td>{float(row['mean_abs_mid_return']):.4f}</td>"
            + f"<td>{float(row['imbalance_std']):.4f}</td>"
            + f"<td>{float(row['trade_qty_total']):.2f}</td>"
            + f"<td>{float(row['avg_trade_size']):.2f}</td>"
            + f"<td>{float(row['mean_abs_trade_mid_gap']):.4f}</td>"
            + "</tr>"
        )

    warning_html = ""
    if warnings:
        warning_items = "".join(f"<li>{w}</li>" for w in warnings)
        warning_html = f"""
        <section class="warn">
          <strong>Data Warnings</strong>
          <ul>{warning_items}</ul>
        </section>
        """

    cards = []
    for product, filename in product_files.items():
        cards.append(
            f"""
            <section class="card">
              <h2>{product}</h2>
              <img src="{filename}" alt="{product} overview" />
            </section>
            """
        )

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Prosperity Data Visualizer</title>
  <style>
    body {{
      margin: 0;
      background: #f1f5f9;
      color: #0f172a;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    main {{
      max-width: 1500px;
      margin: 0 auto;
      padding: 20px;
    }}
    h1 {{
      margin: 0 0 8px 0;
    }}
    .sub {{
      margin: 0 0 20px 0;
      color: #334155;
    }}
    .warn {{
      background: #fff7ed;
      border: 1px solid #fdba74;
      color: #7c2d12;
      border-radius: 10px;
      padding: 12px;
      margin: 12px 0;
    }}
    .warn ul {{
      margin: 8px 0 0 18px;
      padding: 0;
    }}
    .card {{
      background: #fff;
      border: 1px solid #dbe3ec;
      border-radius: 10px;
      padding: 12px;
      margin: 12px 0;
      box-shadow: 0 1px 2px rgba(15, 23, 42, 0.05);
    }}
    .card h2 {{
      margin: 0 0 10px 0;
      font-size: 18px;
    }}
    .card img {{
      width: 100%;
      border-radius: 8px;
      border: 1px solid #e2e8f0;
      background: #fff;
    }}
    table {{
      border-collapse: collapse;
      width: 100%;
      margin-top: 10px;
      background: #fff;
    }}
    th, td {{
      border: 1px solid #e2e8f0;
      padding: 8px 10px;
      font-size: 13px;
      text-align: right;
    }}
    th:first-child, td:first-child {{
      text-align: left;
    }}
    th {{
      background: #e2e8f0;
      position: sticky;
      top: 0;
    }}
  </style>
</head>
<body>
  <main>
    <h1>Prosperity 2 Data Visualizer</h1>
    <p class="sub">Charts combine order-book snapshots with trade prints when available.</p>
    {warning_html}

    <section class="card">
      <h2>All Products Mid Price</h2>
      <img src="{combined_file}" alt="all products mid chart" />
    </section>

    {"".join(cards)}

    <section class="card">
      <h2>Summary Stats</h2>
      <table>
        <thead>
          <tr>
            <th>product</th>
            <th>price_rows</th>
            <th>trade_rows</th>
            <th>mid_mean</th>
            <th>mid_std</th>
            <th>spread_mean</th>
            <th>spread_median</th>
            <th>spread_p90</th>
            <th>mean_abs_mid_return</th>
            <th>imbalance_std</th>
            <th>trade_qty_total</th>
            <th>avg_trade_size</th>
            <th>mean_abs_trade_mid_gap</th>
          </tr>
        </thead>
        <tbody>
          {"".join(table_rows)}
        </tbody>
      </table>
    </section>
  </main>
</body>
</html>
"""
    (outdir / "index.html").write_text(html, encoding="utf-8")


def main() -> None:
    args = parse_args()
    prices_path = Path(args.prices).expanduser().resolve()
    trades_path = Path(args.trades).expanduser().resolve() if args.trades else None
    outdir = Path(args.outdir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)

    warnings: List[str] = []

    by_product_prices = load_prices(prices_path)
    if not by_product_prices:
        raise ValueError("No valid product rows found in prices CSV.")

    by_product_trades: Dict[str, List[Dict[str, float]]] = {}
    if trades_path is not None:
        by_product_trades, trade_warnings = load_trades(trades_path)
        warnings.extend(trade_warnings)
    else:
        warnings.append("No trades file provided. Trade overlays and trade activity panels are disabled.")

    product_files: Dict[str, str] = {}
    for product in sorted(by_product_prices):
        records = by_product_prices[product]
        trades = by_product_trades.get(product, [])
        timestamps, panels, unmatched = product_panels(records, trades)
        if unmatched > 0:
            warnings.append(f"{product}: {unmatched} trade rows had timestamps not present in prices and were skipped in overlays.")
        output_file = f"{product.lower()}_overview.svg"
        write_svg(
            output=outdir / output_file,
            title=f"{product} Overview",
            timestamps=timestamps,
            panels=panels,
        )
        product_files[product] = output_file

    combined_timestamps, combined_panels = combined_mid_chart(by_product_prices)
    combined_file = "all_products_mid_price.svg"
    write_svg(
        output=outdir / combined_file,
        title="All Products Mid Price",
        timestamps=combined_timestamps,
        panels=combined_panels,
    )

    summary_rows = build_summary(by_product_prices, by_product_trades, outdir / "summary_stats.csv")
    write_index_html(outdir, product_files, combined_file, summary_rows, warnings)

    print(f"Generated visualizer outputs in: {outdir}")
    print(f"- Dashboard: {outdir / 'index.html'}")
    for product, filename in product_files.items():
        print(f"- {product}: {outdir / filename}")
    print(f"- Combined: {outdir / combined_file}")
    print(f"- Summary: {outdir / 'summary_stats.csv'}")
    if warnings:
        print("- Warnings:")
        for w in warnings:
            print(f"  * {w}")


if __name__ == "__main__":
    main()
