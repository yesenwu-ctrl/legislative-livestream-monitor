import unittest

from monitor.alert_format import (dedupe_semantic_points, fragment_reasons,
                                  normalize_zh_numerals,
                                  short_fallback_reason)
from monitor.notify import format_keywords, format_timestamp


class Task005GuardTests(unittest.TestCase):
    def test_004_raw_fragments_blocked(self):
        fragments = {
            "個資外露的問題那包括說這個駭客入侵甚至有講到說有8800筆的個資有可能1次外露這媒體上的1個報導那我想請教一下最近1個公部。": "無標點長串",
            "大部分的人都很聰明都不會被騙但是我只要100個騙到1個我就賺到了是。": "口語碎句",
            "9月App的事情你看喔。": "口語碎句",
            "據各自法的規定可以團體訴訟每1個人500塊然後最高是2億元。": "口語碎句",
            "好那易遊網比如易遊網有70萬人等等的。": "口語碎句",
            "那今年5月的追加預算我也要求。": "語意未完（動詞收尾）",
            "我們經過瞭解以後因為這個資安水在10月19號邀請了資安院外部治安法律專家等等去進行行政調查那現在調查的結果我們這樣的影響性有沒有再繼續擴大目前就我們瞭解應該這個。": "無標點長串",
        }
        for text, expected in fragments.items():
            with self.subTest(text=text[:16]):
                self.assertIn(expected, fragment_reasons(text, ""))

    def test_semantic_dedupe_keeps_one_per_topic(self):
        pts = [
            "部長說明若發現駭客入侵及個資洩露，須在72小時內通知主管機關並通報所有受影響客戶。",
            "部長強調企業必須在72小時內掃描堵住漏洞，中長期則要求執行個資最小化原則以減少外洩風險。",
            "部長強調企業需於警訊發布後72小時內通報主管機關並通知客戶，同時補足漏洞並最小化資料收集。",
        ]
        kept, dropped = dedupe_semantic_points(pts)
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(dropped), 2)

    def test_numerals_arabic_and_counters(self):
        got = normalize_zh_numerals("今年十月，約有五六家業者，分三層級，一個週內完成，一次會議，百分之百查核")
        for want in ("10月", "5至6家", "約", "3層級", "100%查核"):
            self.assertIn(want, got)
        self.assertIn("一個", got)
        self.assertIn("一次", got)

    def test_timestamp_and_keywords_human_readable(self):
        self.assertEqual(format_timestamp(36 * 60 + 8), "00:36:08")
        self.assertEqual(format_timestamp(3 * 3600 + 4 * 60 + 5), "03:04:05")
        self.assertEqual(format_keywords(["數發部", "電子商務"]), "數發部、電子商務")
        self.assertNotIn("[", format_keywords(["數發部"]))

    def test_short_fallback_reason(self):
        reason = "Gemini：HTTP 429 RESOURCE_EXHAUSTED monthly spending cap"
        self.assertEqual(short_fallback_reason(reason), "Gemini 429→Ollama")


if __name__ == "__main__":
    unittest.main()
