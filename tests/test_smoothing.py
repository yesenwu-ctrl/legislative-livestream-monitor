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
    def test_loop_fallback(self):
        with patch.object(smoothing,"smooth",return_value="999萬"):
            r=smoothing.verify_and_smooth("480萬消費者")
        self.assertTrue(r["fallback"])

if __name__=="__main__":
    unittest.main()
