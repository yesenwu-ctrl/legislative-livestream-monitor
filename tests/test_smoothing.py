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

    def test_loop_fallback(self):
        with patch.object(smoothing,"smooth",return_value="999萬"):
            r=smoothing.verify_and_smooth("480萬消費者")
        self.assertTrue(r["fallback"])

if __name__=="__main__":
    unittest.main()
