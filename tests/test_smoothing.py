import unittest
from unittest.mock import patch
from monitor import smoothing

class SmoothingTests(unittest.TestCase):
    def test_fact_diff(self):
        self.assertEqual(smoothing.fact_diff("480萬消費者","480萬消費者"),[])
        self.assertTrue(smoothing.fact_diff("480萬","999萬"))
    def test_check_words(self):
        out,fixes=smoothing.check_words("黃亞萍副署長",corrections={"黃亞萍":"黃雅萍"})
        self.assertIn("黃雅萍",out); self.assertEqual(len(fixes),1)
    def test_fact_diff_ignores_spacing_and_cn_numerals(self):
        # v11 fix: 空格、中文數字、百分之X 不得算差異
        self.assertEqual(smoothing.fact_diff("1億8千萬", "1 億8 千萬"), [])
        self.assertEqual(smoothing.fact_diff("6000萬", "6千萬"), [])
        self.assertEqual(smoothing.fact_diff("凍結六億多、佔百分之五的三千多萬",
                                             "凍結6億多、凍結5%、3000多萬"), [])

    def test_fact_diff_catches_deadline_and_new_number(self):
        self.assertTrue(smoothing.fact_diff("一個月內", "三個月內"))
        self.assertTrue(smoothing.fact_diff("凍結5%", "凍結10%"))
        self.assertEqual(smoothing.fact_diff("480萬消費者", "一千萬消費者") != [], True)

    def test_check_words_longest_first(self):
        out, fixes = smoothing.check_words(
            "書發部回應", corrections={"書發": "X", "書發部": "數位發展部"})
        self.assertEqual(out, "數位發展部回應")
        self.assertEqual(fixes, ["書發部→數位發展部"])

    def test_punctuate_accepts_same_chars(self):
        with patch.object(smoothing, "_ollama",
                          return_value="好，感謝趙偉。那本席這邊有60案。"):
            out = smoothing.punctuate("好感謝趙偉 那本席這邊有60案")
        self.assertEqual(out, "好，感謝趙偉。那本席這邊有60案。")

    def test_punctuate_rejects_changed_chars(self):
        with patch.object(smoothing, "_ollama",
                          return_value="好，感謝趙偉。那本席這邊有62案。"):
            out = smoothing.punctuate("好感謝趙偉那本席這邊有60案")
        self.assertIn("60案", out)
        self.assertNotIn("62案", out)
        self.assertTrue(out.endswith("。"))

    def test_punctuate_strips_cjk_spaces(self):
        with patch.object(smoothing, "_ollama",
                          return_value="有 60 案跟 62 案，凍結 5% 的部分。"):
            out = smoothing.punctuate("有60案跟62案凍結5%的部分")
        self.assertEqual(out, "有60案跟62案，凍結5%的部分。")

    def test_summarize_prefers_punctuated_sentence(self):
        from monitor.extract import summarize
        text = ("好，感謝召委，那本席這邊有60案跟62案。"
                "最重要是凍結5%的部分，請兩週內提出書面報告。")
        out = summarize(text, ["凍結"])
        self.assertIn("凍結5%", out)
        self.assertNotIn("；", out)
        self.assertTrue(out.endswith("。"))

    def test_punctuate_llm_down(self):
        with patch.object(smoothing, "_ollama", return_value=""):
            out = smoothing.punctuate("好感謝趙偉那本席這邊有60案")
        self.assertEqual(out, "好感謝趙偉那本席這邊有60案。")

    def test_loop_fallback(self):
        with patch.object(smoothing,"smooth",return_value="999萬"):
            r=smoothing.verify_and_smooth("480萬消費者")
        self.assertTrue(r["fallback"])

if __name__=="__main__":
    unittest.main()
