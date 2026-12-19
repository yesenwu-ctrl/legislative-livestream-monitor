import unittest

from monitor.residual_checks import (cross_card_annotations,
                                     detect_cross_card_contradictions,
                                     extract_direction_number_claims,
                                     extract_numeric_claims,
                                     find_chair_rollcall,
                                     format_attribution_basis,
                                     validate_attribution_basis)


class CrossCardContradictionTests(unittest.TestCase):
    def _cards(self):
        return [
            {"id": 6, "case": "headline", "member": "賴士葆",
             "keywords": ["數發部", "資通安全署", "91APP"],
             "points": ["委員要求說明民眾求償機制。"],
             "responders": [{"role": "輔助", "name": "蔡福隆",
                             "title": "資通安全署署長", "points": [
                                 "署長說明依個資法可提團體訴訟，每人最低500元、最高2億元。"]}]},
            {"id": 7, "case": "headline", "member": "黃健豪",
             "keywords": ["數發部", "91APP"],
             "points": ["委員指出91APP等外洩事件影響480萬人，若每人賠500元。"],
             "responders": [{"role": "主要", "name": "林宜敬",
                             "title": "數位發展部部長", "points": [
                                 "部長說明客戶求償每人最高500元，累計上限2億元，金額相當大。"]}]},
            {"id": 3, "case": "headline", "member": "林俊憲",
             "keywords": ["電子商務"],
             "points": ["委員質疑目標會員4,000家，目前僅2,350家。"],
             "responders": []},
        ]

    def test_opposite_direction_same_number_and_keyword_flagged(self):
        findings = detect_cross_card_contradictions(self._cards())
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f["number"], "500")
        self.assertEqual(f["status"], "跨卡矛盾待核對")
        self.assertEqual({f["card_a_id"], f["card_b_id"]}, {6, 7})
        self.assertEqual({f["card_a_direction"], f["card_b_direction"]},
                         {"最低", "最高"})
        self.assertIn("91app", f["shared_keywords"])
        ann = cross_card_annotations(findings)
        self.assertIn("跨卡矛盾待核對", ann[6][0])
        self.assertIn("#7", ann[6][0])
        self.assertIn("#6", ann[7][0])
        self.assertIn("每人最高500元", ann[6][0])
        self.assertIn("每人最低500元", ann[7][0])

    def test_same_direction_or_unrelated_keyword_not_flagged(self):
        cards = [
            {"id": 1, "case": "headline", "member": "甲",
             "keywords": ["數發部"], "points": ["每人最高500元。"],
             "responders": []},
            {"id": 2, "case": "headline", "member": "乙",
             "keywords": ["數發部"], "points": ["每人最高500元。"],
             "responders": []},
            {"id": 3, "case": "headline", "member": "丙",
             "keywords": ["電子商務"], "points": ["每人最低500元。"],
             "responders": []},
        ]
        self.assertEqual(detect_cross_card_contradictions(cards), [])

    def test_same_topic_different_numbers_790_vs_480_flagged(self):
        cards = [
            {"id": 7, "case": "headline", "member": "賴士葆",
             "keywords": ["數發部", "資通安全署", "91APP"],
             "summary": "委員聚焦 91APP 遭駭露790萬筆資料一事。",
             "points": ["委員追問掃描需時多久。"],
             "responders": []},
            {"id": 8, "case": "headline", "member": "黃健豪",
             "keywords": ["數發部", "91APP"],
             "summary": "委員質疑 91APP 外洩事件。",
             "points": ["以 91APP 為例，該平臺會員數達 480 萬人。"],
             "responders": []},
        ]
        findings = detect_cross_card_contradictions(cards)
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual(f["kind"], "different_number")
        self.assertEqual({f["card_a_id"], f["card_b_id"]}, {7, 8})
        self.assertEqual(f["status"], "跨卡矛盾待核對")
        self.assertIn("790萬", f["number_a"] if f["card_a_id"] == 7
                      else f["number_b"])
        self.assertIn("480萬", f["number_a"] if f["card_a_id"] == 8
                      else f["number_b"])
        ann = cross_card_annotations(findings)
        self.assertIn("跨卡矛盾待核對", ann[7][0])
        self.assertIn("790萬", ann[7][0])
        self.assertIn("480萬", ann[7][0])
        self.assertIn("#8", ann[7][0])

    def test_db_json_string_points_detected_and_other_case_number_not_flagged(self):
        import json
        cards = [
            {"id": 6, "case": "headline", "member": "賴士葆",
             "keywords": json.dumps(["數發部", "資通安全署", "91APP"],
                                    ensure_ascii=False),
             "summary": "署長說明關鍵基礎設施掃描。",
             "points": json.dumps(["委員指出91APP外洩總量達 790 萬筆。"],
                                  ensure_ascii=False),
             "responders": "[]"},
            {"id": 7, "case": "headline", "member": "黃健豪",
             "keywords": json.dumps(["數發部", "91APP"],
                                    ensure_ascii=False),
             "summary": "委員質疑罰則過低。",
             "points": json.dumps([
                 "委員指出91APP事件影響480萬會員，易遊網約70萬人受波及。"],
                 ensure_ascii=False),
             "responders": "[]"},
        ]
        findings = detect_cross_card_contradictions(cards)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["number_a"], "790萬筆")
        self.assertEqual(findings[0]["number_b"], "480萬會員")
        self.assertNotIn("70萬", findings[0]["number_b"])

    def test_different_numbers_unrelated_topic_or_agency_only_not_flagged(self):
        cards = [
            {"id": 1, "case": "headline", "member": "甲",
             "keywords": ["數發部"], "summary": "91APP 有790萬筆。",
             "points": [], "responders": []},
            {"id": 2, "case": "headline", "member": "乙",
             "keywords": ["數發部"], "summary": "另一案480萬人。",
             "points": [], "responders": []},
            {"id": 3, "case": "headline", "member": "丙",
             "keywords": ["91APP"], "summary": "91APP 有790萬筆。",
             "points": [], "responders": []},
            {"id": 4, "case": "headline", "member": "丁",
             "keywords": ["電子商務"], "summary": "91APP 有480萬人。",
             "points": [], "responders": []},
        ]
        self.assertEqual(detect_cross_card_contradictions(cards), [])

    def test_chinese_numeral_summary_and_conjunction_scoped_entities(self):
        # 014 回歸案例：790 只以中文數字出現在 #6 摘要，且 #7 同一句並列
        # 91APP 480 萬與易遊網 70 萬；只應配對 790 萬筆 vs 480 萬。
        cards = [
            {"id": 6, "case": "headline", "member": "賴士葆",
             "keywords": ["數發部", "資通安全署", "91APP"],
             "summary": "委員關注 91APP 遭中國 AI 工具攻擊導致"
                        "七百九十餘萬筆資料外洩事件。",
             "points": ["委員要求說明具體時程。"],
             "responders": []},
            {"id": 7, "case": "headline", "member": "黃健豪",
             "keywords": ["數發部", "91APP"],
             "summary": "委員關切罰則上限過低。",
             "points": ["委員指出近期發生 91APP 外洩事件影響約 480 萬會員"
                        "及易遊網 70 萬人，質疑罰則上限 1500 萬過低。"],
             "responders": []},
        ]
        findings = detect_cross_card_contradictions(cards)
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual({f["card_a_id"], f["card_b_id"]}, {6, 7})
        nums = {f["number_a"], f["number_b"]}
        self.assertEqual(nums, {"790萬筆", "480萬會員"})
        self.assertNotIn("70萬", nums)

    def test_unanchored_card_topic_fallback_but_no_spill_to_other_numbers(self):
        # #6 摘要改寫成「網路拍賣平臺」未寫 91APP；以該卡未被任何數字
        # 錨定的具體關鍵詞回退。同卡 #7 已有 91APP 錨定 480 萬，不可把
        # 91APP 外溢到 1500 萬或易遊網 70 萬。
        cards = [
            {"id": 6, "case": "headline", "member": "賴士葆",
             "keywords": ["數發部", "91APP"],
             "summary": "委員質詢網路拍賣平臺遭攻擊導致 790 萬筆資料外洩。",
             "points": ["委員要求說明時程。"], "responders": []},
            {"id": 7, "case": "headline", "member": "黃健豪",
             "keywords": ["數發部", "91APP"],
             "summary": "現行罰則上限 1500 萬，相較於 91APP 洩漏 480 萬會員。",
             "points": ["易遊網則影響約 70 萬人。"], "responders": []},
        ]
        findings = detect_cross_card_contradictions(cards)
        self.assertEqual(len(findings), 1)
        f = findings[0]
        self.assertEqual({f["number_a"], f["number_b"]}, {"790萬筆", "480萬會員"})
        self.assertNotIn("1500萬", {f["number_a"], f["number_b"]})
        self.assertNotIn("70萬", {f["number_a"], f["number_b"]})

    def test_chinese_numeric_claim_parsing_generic(self):
        card = {"id": 1, "keywords": ["91APP"], "summary": "", "points": [],
                "responders": []}
        by_text = {}
        for text in ("七百九十餘萬筆資料外洩",
                     "約一千五百萬金額",
                     "影響兩百八十餘萬會員",
                     "本案一案處理"):
            by_text[text] = extract_numeric_claims(card, text)
        d = {c["display"]: c for c in by_text["七百九十餘萬筆資料外洩"]}
        self.assertIn("790萬筆", d)
        self.assertEqual(d["790萬筆"]["number"], "790")
        self.assertEqual(d["790萬筆"]["scale"], "萬")
        self.assertIn("1500萬", {c["display"]
                              for c in by_text["約一千五百萬金額"]})
        self.assertIn("280萬會員", {c["display"]
                             for c in by_text["影響兩百八十餘萬會員"]})
        self.assertEqual(by_text["本案一案處理"], [])

    def test_extract_claims_pairs_direction_with_number(self):
        claims = extract_direction_number_claims("每人最低500元、最高2億元。")
        by_num = {c["number"]: c for c in claims}
        self.assertEqual(by_num["500"]["direction"], "最低")
        self.assertEqual(by_num["2"]["direction"], "最高")

    def test_tightened_rules_no_false_positive_broad_or_currency_mix(self):
        # 018 失分類型通則：泛議題詞（打詐）＋不同單位／幣別／無單位不得配對
        cards = [
            {"id": 1, "case": "headline", "member": "甲",
             "keywords": ["打詐", "數發部"],
             "points": ["5月詐騙金額達 87 億元。"], "responders": []},
            {"id": 2, "case": "headline", "member": "乙",
             "keywords": ["打詐", "數發部"],
             "points": ["AI 詐騙造成 8 億美元損失。"], "responders": []},
            {"id": 3, "case": "headline", "member": "丙",
             "keywords": ["打詐", "數發部"],
             "points": ["警政 App 下載超過 100 萬次。"], "responders": []},
            {"id": 4, "case": "headline", "member": "丁",
             "keywords": ["打詐", "數發部"],
             "points": ["某公司洗錢達 50 億卻僅裁罰 30 萬元。"], "responders": []},
            {"id": 5, "case": "headline", "member": "戊",
             "keywords": ["打詐", "數發部"],
             "points": ["開罰 100 萬元。"], "responders": []},
        ]
        self.assertEqual(detect_cross_card_contradictions(cards), [])

    def test_tightened_rules_max_two_groups_per_card(self):
        cards = [
            {"id": 1, "keywords": ["91APP"],
             "points": ["91APP 外洩 790 萬筆。", "91APP 會員 480 萬人。"],
             "responders": []},
            {"id": 2, "keywords": ["91APP"],
             "points": ["91APP 外洩 490 萬筆。", "91APP 會員 470 萬人。"],
             "responders": []},
            {"id": 3, "keywords": ["91APP"],
             "points": ["91APP 外洩 510 萬筆。", "91APP 會員 460 萬人。"],
             "responders": []},
        ]
        findings = detect_cross_card_contradictions(cards)
        per_card = {}
        for f in findings:
            per_card[f["card_a_id"]] = per_card.get(f["card_a_id"], 0) + 1
            per_card[f["card_b_id"]] = per_card.get(f["card_b_id"], 0) + 1
        self.assertTrue(all(v <= 2 for v in per_card.values()), per_card)
        ann = cross_card_annotations(findings)
        self.assertTrue(all(len(v) <= 2 for v in ann.values()))

    def test_attribution_evidence_formats_and_ban_template(self):
        roll = {"type": "chair_rollcall", "segment_id": 126,
                "quote": "有請書發部林荊進部長", "start_sec": 2161.056,
                "end_sec": 2164.48, "source_segment_id": 131,
                "source_sec": 2244.928}
        b1 = format_attribution_basis(roll)
        self.assertIn("主席唱名原句：seg126", b1)
        self.assertIn("有請書發部林荊進部長", b1)
        self.assertIn("seg131@2244.928s", b1)
        self.assertTrue(validate_attribution_basis(b1))
        b2 = format_attribution_basis({
            "type": "strip_hit", "member": "賴士葆",
            "start_sec": 6387.0, "end_sec": 6878.0, "confirmed_sec": 60})
        self.assertIn("姓名條命中：賴士葆 6387.000s–6878.000s", b2)
        self.assertTrue(validate_attribution_basis(b2))
        b3 = format_attribution_basis({
            "type": "ivod_list", "member": "林宜敬", "time_sec": 2244.928,
            "quote": "發言中"})
        self.assertIn("IVOD發言名單：林宜敬", b3)
        self.assertTrue(validate_attribution_basis(b3))
        self.assertFalse(validate_attribution_basis(
            "官員名冊職稱＋原文語意比對；非循環引句"))
        with self.assertRaises(ValueError):
            format_attribution_basis({"type": "chair_rollcall"})
        with self.assertRaises(ValueError):
            format_attribution_basis({"type": "unknown"})

    def test_find_chair_rollcall_prefers_actual_short_chair_cue(self):
        segs = [
            (1, 100.0, 125.0, "委員甲", "落落長前言請林部長回答很多問題"),
            (2, 130.0, 133.4, "主席", "好 我們有請數發部林部長"),
            (3, 135.0, 160.0, "委員甲", "質詢內容"),
        ]
        ev = find_chair_rollcall(segs, "林宜敬", "部長", target_sec=135.0,
                                 chair_name="主席")
        self.assertIsNotNone(ev)
        self.assertEqual(ev["segment_id"], 2)
        self.assertIn("林部長", ev["quote"])


if __name__ == "__main__":
    unittest.main()
