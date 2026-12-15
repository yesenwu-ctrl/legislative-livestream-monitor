import unittest
from unittest.mock import patch

from monitor import alert_format

SAMPLE = {
    "points": ["91APP 10/16 公告：1,329 個品牌、約 480 萬消費者受影響",
               "要求說明行政調查進度與懲處"],
    "responders": [
        {"role": "主要", "name": "林宜敬", "title": "部長", "note": "",
         "points": ["10/19 已邀資安院與外部專家進行行政調查"]},
        {"role": "輔助", "name": "黃雅萍", "title": "副署長",
         "note": "02:01:06 部長請副署長說明後接手",
         "points": ["91APP 已自行找第三方資安公司檢測"]},
    ],
    "fallback": False,
}


class AlertFormatTests(unittest.TestCase):
    def test_render_text(self):
        out = alert_format.render_text(SAMPLE)
        self.assertIn("主要：林宜敬 部長", out)
        self.assertIn("輔助：黃雅萍 副署長", out)
        self.assertNotIn("規則式", out)

    def test_render_flex(self):
        body = alert_format.render_flex_body(SAMPLE)
        texts = [c["text"] for c in body]
        self.assertTrue(any(t.startswith("　- ") for t in texts))

    def test_fallback_when_llm_down(self):
        with patch.object(alert_format, "llm_structure", return_value=None):
            out = alert_format.structure(
                "91APP在10月16號公告資料庫遭攻擊1329個品牌480萬消費者受影響",
                ["91APP"])
        self.assertTrue(out["fallback"])
        self.assertIn("480萬", out["points"][0])


if __name__ == "__main__":
    unittest.main()
