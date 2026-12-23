"""引用核验与推荐追问:回答生成后,用一次便宜的模型调用逐条检查"判断"和"所引原文"是否对得上。"""
from __future__ import annotations

import asyncio
import json
import re

from ..models import Citation
from .llm import complete_text

SYSTEM = """你是严格的科研引用核验员。给你一段回答和它引用的证据原文,请完成两件事,并且只输出 JSON,不要输出任何别的文字。

一、把回答拆成不超过 8 条关键的事实性判断(忽略客套话、标题和纯过渡句),对每条给出:
- claim: 这条判断的原话或紧凑转述(不超过 60 字)
- tags: 它在回答里标注的证据编号数组,如 ["E3"];没有标注就是 []
- basis: "literature"(依据文献证据)、"material"(依据用户材料,编号以 M 开头)、"speculation"(回答者自己的推断或常识,没有证据编号)
- verdict: 只对有编号的判断核对——"supported"(原文明确支持)、"partial"(原文只支持一部分,或回答说得比原文更满)、"unsupported"(原文不支持或对不上);没有编号的一律 "unchecked"
- reason: 一句话理由(不超过 40 字),指出原文里对应或缺失的内容
证据原文末尾标着"(后略)"表示这条原文没有给全:判断的依据有可能在没给出的部分时,verdict 写 "unchecked" 并在 reason 里说明"原文未给全",不要写 "unsupported"。
回答末尾标着"(回答较长,后面省略)"时,只核对给出的部分。

二、给出 3 个用户接下来最可能想问的追问(每个不超过 30 字,用中文,具体,不要泛泛而谈)。会话用了知识库时,给知识库有可能回答的;没用知识库时,不要给"知识库里有没有…"这类追问。

输出格式:{"claims":[{"claim":"","tags":[],"basis":"","verdict":"","reason":""}],"followups":["","",""]}"""

VERDICTS = {"supported", "partial", "unsupported", "unchecked"}
BASES = {"literature", "material", "speculation"}


def _parse(text: str) -> dict:
    """先按完整的 JSON 解析;不成(多半是输出被截断)就把已经写完整的判断一条条捞出来,能用多少用多少。"""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    claims = []
    for obj in re.findall(r'\{[^{}]*"claim"[^{}]*\}', text, re.S):
        try:
            claims.append(json.loads(obj))
        except ValueError:
            continue
    followups: list[str] = []
    fm = re.search(r'"followups"\s*:\s*\[(.*?)\]', text, re.S)
    if fm:
        followups = re.findall(r'"((?:[^"\\]|\\.)*)"', fm.group(1))
    return {"claims": claims, "followups": followups} if claims or followups else {}


QUOTE_MAX, ANSWER_MAX = 1500, 6000


def _clip(text: str, n: int, mark: str) -> str:
    return text if len(text) <= n else text[:n] + mark


def verify_answer(question: str, answer: str, cites: list[Citation], *, model: str, kb_mode: str = "hybrid",
                  upstream: dict | None = None) -> tuple[dict, dict[str, int]]:
    """返回 ({"claims": [...], "followups": [...]}, 用量)。出错时返回空结果,不影响回答本身。"""
    evidence = "\n\n".join(f"[{c.tag}]({c.location or c.kind})\n{_clip(c.quote or '', QUOTE_MAX, '…(后略)')}" for c in cites) or "(这段回答没有引用任何证据)"
    kb = "本次会话没有使用知识库。" if kb_mode == "none" else "本次会话使用了知识库。"
    user = (f"用户的问题:\n{question[:600]}\n\n回答:\n{_clip(answer, ANSWER_MAX, '…(回答较长,后面省略)')}\n\n"
            f"回答引用的证据原文:\n{evidence}\n\n{kb}只输出 JSON。")
    try:
        text, usage = asyncio.run(complete_text(SYSTEM, user, model=model, max_tokens=2600, upstream=upstream))
    except Exception:
        return {"claims": [], "followups": [], "failed": True}, {"input": 0, "output": 0, "cache_read": 0}
    data = _parse(text)
    valid = {c.tag for c in cites}
    claims = []
    for c in (data.get("claims") or [])[:8]:
        if not isinstance(c, dict) or not str(c.get("claim", "")).strip():
            continue
        tags = [t for t in (str(x).strip("[] ") for x in c.get("tags") or []) if t in valid]
        basis = c.get("basis") if c.get("basis") in BASES else ("literature" if tags else "speculation")
        verdict = c.get("verdict") if c.get("verdict") in VERDICTS else "unchecked"
        if not tags:
            verdict, basis = "unchecked", ("speculation" if basis != "material" else basis)
        claims.append({"claim": str(c["claim"])[:200], "tags": tags, "basis": basis, "verdict": verdict, "reason": str(c.get("reason", ""))[:120]})
    followups = [str(x).strip()[:60] for x in (data.get("followups") or []) if str(x).strip()][:3]
    return {"claims": claims, "followups": followups, "failed": not data}, usage


def summarize(claims: list[dict]) -> dict:
    s = {"total": len(claims), "supported": 0, "partial": 0, "unsupported": 0, "unchecked": 0}
    for c in claims:
        s[c["verdict"]] += 1
    return s
