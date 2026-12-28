"""用包内 V8 运行实际按钮回调，覆盖除权断层与不完整序列。"""

import unittest

from py_mini_racer import MiniRacer

from swing.store import ROOT


class CloseBrief(unittest.TestCase):
    def test_adjustment_switch_and_raw_fallback(self):
        code = (ROOT / "swing/desk.js").read_text(encoding="utf8")
        # 零宽图表模拟详情页暂时隐藏。小结仍须更新，且使用完整序列。
        harness = """
        const raw={dataset:{adjustment:'raw'}, classList:{toggle(){}}};
        const qfq={dataset:{adjustment:'qfq'}, classList:{toggle(){}}};
        const buttons=[raw,qfq];
        const nodes={adjustments:{querySelector:()=>qfq,querySelectorAll:()=>buttons},
            graph:{clientWidth:0,clientHeight:0},brief:{},briefTitle:{}};
        const document={getElementById:id=>nodes[id],
            querySelectorAll:q=>q==='[data-adjustment]'?buttons:[]};
        const series=prior=>Array.from({length:20},(_,i)=>
            [String(i),0,i===19?10.2:prior,0,0,100]);
        focus='sh600000';
        hist={uid:focus,rows:series(20),adjusted_rows:series(10),adjustment:{available:true}};
        period=5;
        """
        with MiniRacer() as js:
            js.eval(
                code[: code.index("async function api")]
                + harness
                + code[
                    code.index("function closeBrief(") : code.index(
                        "new ResizeObserver("
                    )
                ]
            )
            raw = js.eval("raw.onclick(); nodes.brief.textContent")
            self.assertIn("下跌 49.00%", raw)
            self.assertIn("低于近 20 日均价 19.51 元", raw)
            adjusted = js.eval("qfq.onclick(); nodes.brief.textContent")
            self.assertIn("上涨 2.00%", adjusted)
            self.assertIn("高于近 20 日均价 10.01 元", adjusted)
            self.assertIn("平均的 1.00 倍", adjusted)
            self.assertEqual(
                js.eval("paintAdjustment(); nodes.briefTitle.textContent"),
                "收盘小结 · 前复权",
            )
            self.assertEqual(js.eval("raw.onclick(); nodes.brief.textContent"), raw)
            js.eval("qfq.onclick(); hist.adjusted_rows.pop(); plot()")
            self.assertTrue(js.eval("qfq.disabled"))
            self.assertEqual(
                js.eval("nodes.briefTitle.textContent"), "收盘小结 · 不复权"
            )
            self.assertEqual(js.eval("nodes.brief.textContent"), raw)
            js.eval(
                "focus=hist.uid='of006479'; nodes.brief.textContent='基金说明'; plot()"
            )
            self.assertEqual(js.eval("nodes.briefTitle.textContent"), "净值说明")
            self.assertEqual(js.eval("nodes.brief.textContent"), "基金说明")
