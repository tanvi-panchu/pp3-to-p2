from __future__ import annotations

import json
import math
from typing import Dict, List, Tuple

from datamodel import Order, OrderDepth, TradingState


class Trader:
    AMETHYSTS = "AMETHYSTS"
    STARFRUIT = "STARFRUIT"

    POSITION_LIMITS = {
        AMETHYSTS: 20,
        STARFRUIT: 20,
    }

    def run(self, state: TradingState) -> Tuple[Dict[str, List[Order]], int, str]:
        data = self._load_trader_data(state.traderData)
        result: Dict[str, List[Order]] = {}

        if self.AMETHYSTS in state.order_depths:
            result[self.AMETHYSTS] = self._trade_amethysts(
                symbol=self.AMETHYSTS,
                depth=state.order_depths[self.AMETHYSTS],
                position=state.position.get(self.AMETHYSTS, 0),
            )

        if self.STARFRUIT in state.order_depths:
            orders, data = self._trade_starfruit(
                depth=state.order_depths[self.STARFRUIT],
                position=state.position.get(self.STARFRUIT, 0),
                data=data,
            )
            result[self.STARFRUIT] = orders

        conversions = 0
        trader_data = json.dumps(data, separators=(",", ":"))
        return result, conversions, trader_data

    def _trade_amethysts(self, symbol: str, depth: OrderDepth, position: int) -> List[Order]:
        if not depth.buy_orders or not depth.sell_orders:
            return []

        orders: List[Order] = []
        limit = self.POSITION_LIMITS[symbol]
        max_buy = max(0, limit - position)
        max_sell = max(0, limit + position)

        # Match Timo's StaticTrader structure:
        # 1) take favorable levels around wall-mid
        # 2) make by overbidding/underbidding around wall-mid
        mkt_buy_orders = sorted(
            ((price, abs(volume)) for price, volume in depth.buy_orders.items()),
            key=lambda x: x[0],
            reverse=True,
        )
        mkt_sell_orders = sorted(
            ((price, abs(volume)) for price, volume in depth.sell_orders.items()),
            key=lambda x: x[0],
        )

        bid_wall = min(p for p, _ in mkt_buy_orders)
        ask_wall = max(p for p, _ in mkt_sell_orders)
        wall_mid = 0.5 * (bid_wall + ask_wall)

        # 1) TAKING
        for sp, sv in mkt_sell_orders:
            if max_buy <= 0:
                break
            qty = 0
            if sp <= wall_mid - 1:
                qty = min(max_buy, sv)
            elif sp <= wall_mid and position < 0:
                qty = min(max_buy, sv, abs(position))
            else:
                if sp > wall_mid:
                    break
            if qty > 0:
                orders.append(Order(symbol, int(sp), int(qty)))
                max_buy -= qty

        for bp, bv in mkt_buy_orders:
            if max_sell <= 0:
                break
            qty = 0
            if bp >= wall_mid + 1:
                qty = min(max_sell, bv)
            elif bp >= wall_mid and position > 0:
                qty = min(max_sell, bv, position)
            else:
                if bp < wall_mid:
                    break
            if qty > 0:
                orders.append(Order(symbol, int(bp), -int(qty)))
                max_sell -= qty

        # 2) MAKING
        bid_price = int(bid_wall + 1)
        ask_price = int(ask_wall - 1)

        # Overbid best bid that is still under the mid wall
        for bp, bv in mkt_buy_orders:
            overbidding_price = bp + 1
            if bv > 1 and overbidding_price < wall_mid:
                bid_price = max(bid_price, overbidding_price)
                break
            if bp < wall_mid:
                bid_price = max(bid_price, bp)
                break

        # Underbid best ask that is still over the mid wall
        for sp, sv in mkt_sell_orders:
            underbidding_price = sp - 1
            if sv > 1 and underbidding_price > wall_mid:
                ask_price = min(ask_price, underbidding_price)
                break
            if sp > wall_mid:
                ask_price = min(ask_price, sp)
                break

        if bid_price >= ask_price:
            bid_price = int(math.floor(wall_mid - 1))
            ask_price = int(math.ceil(wall_mid + 1))

        if max_buy > 0:
            orders.append(Order(symbol, int(bid_price), int(max_buy)))
        if max_sell > 0:
            orders.append(Order(symbol, int(ask_price), -int(max_sell)))

        return orders

    def _trade_starfruit(
        self, depth: OrderDepth, position: int, data: Dict[str, object]
    ) -> Tuple[List[Order], Dict[str, object]]:
        mids = data.get("sf_mid", [])
        if not isinstance(mids, list):
            mids = []
        mids = [float(x) for x in mids if isinstance(x, (int, float))]

        best_bid, best_ask = self._best_bid_ask(depth)
        if best_bid is None or best_ask is None:
            data["sf_mid"] = mids[-8:]
            return [], data

        mid = 0.5 * (best_bid + best_ask)
        mids.append(mid)
        mids = mids[-8:]

        prev_fast = data.get("sf_fast")
        prev_slow = data.get("sf_slow")
        fast = float(prev_fast) if isinstance(prev_fast, (int, float)) else mid
        slow = float(prev_slow) if isinstance(prev_slow, (int, float)) else mid
        fast = 0.35 * mid + 0.65 * fast
        slow = 0.08 * mid + 0.92 * slow

        last_return = mids[-1] - mids[-2] if len(mids) >= 2 else 0.0
        trend = fast - slow
        imbalance = self._l1_imbalance(depth)

        # Fitted from the provided day:
        # next_return ~= -0.456 * current_return + 1.173 * L1_imbalance
        forecast_return = (-0.46 * last_return) + (1.17 * imbalance) + (0.15 * trend)
        forecast_return = max(-2.5, min(2.5, forecast_return))
        fair = mid + forecast_return

        orders = self._quote_around_fair(
            symbol=self.STARFRUIT,
            depth=depth,
            fair=fair,
            position=position,
            limit=self.POSITION_LIMITS[self.STARFRUIT],
            take_edge=0.6,
            passive_edge=1.0,
            base_size=8,
        )

        data["sf_mid"] = mids
        data["sf_fast"] = fast
        data["sf_slow"] = slow
        return orders, data

    def _quote_around_fair(
        self,
        symbol: str,
        depth: OrderDepth,
        fair: float,
        position: int,
        limit: int,
        take_edge: float,
        passive_edge: float,
        base_size: int,
    ) -> List[Order]:
        orders: List[Order] = []
        buy_capacity = max(0, limit - position)
        sell_capacity = max(0, limit + position)
        expected_pos = position

        asks = sorted(depth.sell_orders.items())
        bids = sorted(depth.buy_orders.items(), reverse=True)

        for ask_price, ask_volume in asks:
            if buy_capacity <= 0:
                break
            avail = -ask_volume if ask_volume < 0 else ask_volume
            if ask_price <= fair - take_edge:
                qty = min(buy_capacity, avail)
                if qty > 0:
                    orders.append(Order(symbol, int(ask_price), int(qty)))
                    buy_capacity -= qty
                    expected_pos += qty
            else:
                break

        for bid_price, bid_volume in bids:
            if sell_capacity <= 0:
                break
            avail = bid_volume if bid_volume > 0 else -bid_volume
            if bid_price >= fair + take_edge:
                qty = min(sell_capacity, avail)
                if qty > 0:
                    orders.append(Order(symbol, int(bid_price), -int(qty)))
                    sell_capacity -= qty
                    expected_pos -= qty
            else:
                break

        best_bid, best_ask = self._best_bid_ask(depth)
        inventory_ratio = (expected_pos / float(limit)) if limit > 0 else 0.0
        skew_ticks = int(round(2.0 * inventory_ratio))

        bid_quote = int(math.floor(fair - passive_edge)) - skew_ticks
        ask_quote = int(math.ceil(fair + passive_edge)) - skew_ticks

        if best_ask is not None:
            bid_quote = min(bid_quote, int(best_ask) - 1)
        if best_bid is not None:
            ask_quote = max(ask_quote, int(best_bid) + 1)

        if bid_quote >= ask_quote:
            bid_quote = int(math.floor(fair)) - 1
            ask_quote = int(math.ceil(fair)) + 1

        quote_scale = max(0.25, 1.0 - abs(expected_pos) / float(max(1, limit)))
        passive_size = max(1, int(round(base_size * quote_scale)))

        if buy_capacity > 0:
            qty = min(buy_capacity, passive_size)
            if qty > 0:
                orders.append(Order(symbol, bid_quote, int(qty)))
                buy_capacity -= qty
                expected_pos += qty

        if sell_capacity > 0:
            qty = min(sell_capacity, passive_size)
            if qty > 0:
                orders.append(Order(symbol, ask_quote, -int(qty)))
                sell_capacity -= qty
                expected_pos -= qty

        # Extra flattening when inventory is near limits.
        if best_bid is not None and expected_pos > 0.75 * limit and sell_capacity > 0:
            qty = min(sell_capacity, max(1, int(abs(expected_pos) - 0.5 * limit)))
            orders.append(Order(symbol, int(best_bid), -int(qty)))
        if best_ask is not None and expected_pos < -0.75 * limit and buy_capacity > 0:
            qty = min(buy_capacity, max(1, int(abs(expected_pos) - 0.5 * limit)))
            orders.append(Order(symbol, int(best_ask), int(qty)))

        return orders

    @staticmethod
    def _best_bid_ask(depth: OrderDepth) -> Tuple[int | None, int | None]:
        best_bid = max(depth.buy_orders.keys()) if depth.buy_orders else None
        best_ask = min(depth.sell_orders.keys()) if depth.sell_orders else None
        return best_bid, best_ask

    @staticmethod
    def _l1_imbalance(depth: OrderDepth) -> float:
        if not depth.buy_orders or not depth.sell_orders:
            return 0.0
        best_bid = max(depth.buy_orders.keys())
        best_ask = min(depth.sell_orders.keys())
        bid_vol = abs(depth.buy_orders.get(best_bid, 0))
        ask_vol = abs(depth.sell_orders.get(best_ask, 0))
        total = bid_vol + ask_vol
        if total <= 0:
            return 0.0
        return (bid_vol - ask_vol) / float(total)

    @staticmethod
    def _load_trader_data(raw: str) -> Dict[str, object]:
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
