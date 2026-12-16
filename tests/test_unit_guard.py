"""數字＋量詞護欄測試（Breeze 實測單位誤聽／截斷）。"""
import unittest

from monitor.extract import flag_uncertain_units, mask_uncertain_units


class UnitGuardTest(unittest.TestCase):
    def test_breeze_truncated_unit_flagged(self):
        text = "你要 4,000 公現在要 2,350 公就以最近發生的"
        self.assertEqual(flag_uncertain_units(text),
                         ["4,000公", "2,350公"])

    def test_complete_units_not_flagged(self):
        for text in ("你要4,000間，現在才2,350間",
                     "你要 4,000 公斤現在才 2,350 公斤",
                     "有 800 多萬",
                     "預算凍結10%",
                     "5成的受影響個資",
                     "10幾家受影響",
                     "2026年12月16日",
                     "第11屆第4會期",
                     "10 秒鐘就破解",
                     "大約 3.5 倍"):
            self.assertEqual(flag_uncertain_units(text), [], text)

    def test_non_unit_word_after_number_ignored(self):
        # 數字後接的不是量詞字（如「3 讀」）不標
        self.assertEqual(flag_uncertain_units("總共 3 讀完"), [])

    def test_mask_uncertain_units_before_llm(self):
        self.assertEqual(
            mask_uncertain_units("你要 4,000 公現在要 2,350 公"),
            "你要 4,000〔單位待核對〕現在要 2,350〔單位待核對〕")
        self.assertEqual(mask_uncertain_units("4,000間、2,350間"),
                         "4,000間、2,350間")

    def test_empty(self):
        self.assertEqual(flag_uncertain_units(""), [])
        self.assertEqual(flag_uncertain_units(None), [])
        self.assertEqual(mask_uncertain_units(""), "")
        self.assertEqual(mask_uncertain_units(None), None)


if __name__ == "__main__":
    unittest.main()
