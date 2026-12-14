"""Verify the timing/cost evidence through the real local read-only MCP tool."""
import json
import os
from pathlib import Path
import sys
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def bars(last_close):
    def bar(day, opening, closing):
        return {"date": f"2026-01-0{day}", "open": opening, "close": closing,
                "high": max(opening, closing), "low": min(opening, closing)}

    return {"TEST": [bar(5, 10, 10), bar(6, 10, 12), bar(7, 20, last_close)]}


class BacktestExecutionTraceTest(unittest.IsolatedAsyncioTestCase):
    async def test_next_open_costs_and_future_bar_cutoff(self):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, FINANCIAL_SERVICE_NETWORK="0", PYTHONPATH=str(root / "src"))
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "arthera_finance.server"], env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                async def run(last_close, **overrides):
                    request = {"data": bars(last_close), "strategy": "sma_cross",
                               "fast": 1, "slow": 2, "starting_cash": 1000,
                               "commission": 0.01, "slippage": 0.02, **overrides}
                    result = await session.call_tool("financial_backtest", request)
                    self.assertFalse(result.isError)
                    return result.structuredContent or json.loads(result.content[0].text)

                base = await run(20)
                changed = await run(80)
                trade, = base["result"]["trades"]
                self.assertEqual(trade, changed["result"]["trades"][0])
                self.assertTrue(base["simulation"])
                self.assertEqual(trade["signal_date"], "2026-01-06")
                self.assertEqual(trade["date"], "2026-01-07")
                self.assertAlmostEqual(trade["price"], 20.40)
                self.assertAlmostEqual(trade["fee"], 1000 / 101, places=5)
                self.assertEqual(base["execution_model"]["commission_rate"], 0.01)
                self.assertEqual(base["execution_model"]["slippage_rate"], 0.02)
                self.assertNotEqual(base["result"]["metrics"], changed["result"]["metrics"])
                before_open = await run(80, as_of="2026-01-06")
                self.assertEqual(before_open["result"]["trades"], [])
                self.assertEqual(before_open["result"]["metrics"]["total_return"], 0)
