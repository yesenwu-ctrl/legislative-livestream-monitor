import unittest
from pathlib import Path
from monitor.extract import excerpt
from monitor.keywords import load_keywords, match_text
KW=load_keywords(Path(__file__).parent.parent/"keywords.yaml")
class CardRegression(unittest.TestCase):
    def test_no_truncation_residue(self):
        t="報告事項2、處理115年度中央政府總預算關於國家運輸安全調查委員會預算凍結案；即7案：1-7、國家運輸安全調查委員會含簡送1、新增決議1、第2目運輸事故調查預算凍結100萬元案、新增決議2"
        out=excerpt(t,["預算凍結"])
        self.assertFalse(out.endswith("新。"),out)
    def test_procedural_other_agency_not_alert(self):
        m=match_text("報告事項2、處理115年度中央政府總預算關於國家運輸安全調查委員會預算凍結案",KW)
        self.assertFalse(m.is_alert,m.level)
if __name__=="__main__":
    unittest.main()
