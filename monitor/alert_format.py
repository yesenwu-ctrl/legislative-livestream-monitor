"""即時通報卡片結構化摘錄（2026-12-15 定版格式）。

分小點；分主要/輔助，輔助註時間戳與接手原因。
產生方式：本機 Ollama 結構化 JSON；不可用時退回規則式 excerpt 並標記。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from.extract import excerpt

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3.5:9b-mlx")

PROMPT = """你是立法院質詢紀錄摘要員。以下是一位委員質詢與受質詢人回應的逐字稿（ASR 原文，可能有同音誤字）。
請輸出 JSON（不要其他文字），結構如下：
{{"points": ["質詢重點，每點一句，3-5點"],
"responders": [{{"role": "主要或輔助", "name": "姓名", "title": "職稱",
"note": "輔助者接手時間與原因，主要者留空",
"points": ["回應要點，每點一句"]}}]}}
規則：
- 數字、日期、人名照抄原文，不得改寫或補出原文沒有的事實。
- 質詢重點依序：事件事實、影響範圍、委員要求、委員追問；無明確要求不硬湊。
- 主要＝首先答詢者；輔助＝被點名接手者（如「請副署長說明」），note 寫時間戳與原話。
- 去掉贅詞（這個、就是、那我們），每點完整一句、無斷尾。
逐字稿：
{text}"""


def llm_structure(text: str, timeout: int = 180) -> dict | None:
payload = json.dumps({
"model": OLLAMA_MODEL,
"prompt": PROMPT.format(text=text[:8000]),
"stream": False, "think": False, "format": "json",
}).encode()
req = urllib.request.Request(
OLLAMA_URL, data=payload,
headers={"Content-Type": "application/json"})
try:
with urllib.request.urlopen(req, timeout=timeout) as resp:
data = json.loads(resp.read().decode("utf-8"))
out = json.loads(data.get("response") or "{}")
except Exception:
return None
if not isinstance(out.get("points"), list) or not out["points"]:
return None
out.setdefault("responders", [])
return out


def structure(text: str, keywords: list[str] | None = None) -> dict:
"""LLM 優先；失敗退回規則式並標 fallback=True。"""
out = llm_structure(text)
if out:
out["fallback"] = False
return out
return {"points": [excerpt(text, keywords)], "responders": [],
"fallback": True}


def render_text(s: dict) -> str:
"""Google Chat / 純文字版。"""
lines = [""]
lines += [f"- {p}" for p in s.get("points", [])]
if s.get("responders"):
lines.append("")
for r in s["responders"]:
head = f"- {r.get('role','主要')}：{r.get('name','')} {r.get('title','')}".rstrip()
if r.get("note"):
head += f"（{r['note']}）"
lines.append(head)
lines += [f" - {p}" for p in r.get("points", [])]
if s.get("fallback"):
lines.append("（規則式摘錄）")
return "\n".join(lines)


def render_flex_body(s: dict) -> list[dict]:
"""LINE Flex body contents（標題粗體藍字、小點條列、子點縮排）。"""
def title(t):
return {"type": "text", "text": t, "weight": "bold",
"color": "#1a73e8", "size": "md", "margin": "md"}
def bullet(t, indent=False, bold=False):
return {"type": "text", "text": ("　- " if indent else "- ") + t,
"size": "sm", "wrap": True,
"weight": "bold" if bold else "regular"}
contents = [title("")]
contents += [bullet(p) for p in s.get("points", [])]
if s.get("responders"):
contents.append(title(""))
for r in s["responders"]:
head = f"{r.get('role','主要')}：{r.get('name','')} {r.get('title','')}".rstrip()
if r.get("note"):
head += f"（{r['note']}）"
contents.append(bullet(head, bold=True))
contents += [bullet(p, indent=True) for p in r.get("points", [])]
if s.get("fallback"):
contents.append({"type": "text", "text": "（規則式摘錄）",
"size": "xs", "color": "#999999"})
return contents
