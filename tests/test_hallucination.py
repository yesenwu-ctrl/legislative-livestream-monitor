import unittest
from monitor.hallucination import is_hallucination, clean
class HalluTests(unittest.TestCase):
    def test_blacklist(self):
        self.assertTrue(is_hallucination("請不吝點讚訂閱開啟小鈴鐺"))
    def test_repeat(self):
        self.assertTrue(is_hallucination("謝謝委員。謝謝委員。謝謝委員。謝謝委員。"))
    def test_normal(self):
        self.assertFalse(is_hallucination("91APP資料庫遭攻擊，480萬消費者受影響，請副署長說明。"))
        self.assertNotEqual(clean("數產署預算凍結"),"")
if __name__=="__main__":
    unittest.main()
