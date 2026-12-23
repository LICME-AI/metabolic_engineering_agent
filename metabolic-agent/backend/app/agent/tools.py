"""智能体能用的后端工具(通过 MCP 暴露给 dsh)。
凡是返回证据的工具都会登记证据编号;回答里只有登记过的编号才会变成可点击的引用。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select

from ..db import SessionLocal, now
from ..files_util import abs_path, extract_text, is_image
from ..models import Citation, FileObj, Memory
from .hub import RunContext, hub
from .library_evidence import read_evidence as kb_read_evidence

CAVEAT = "信息不完整,尚未独立科学验收;空字段是\"未提取\",不是 0 也不是没做"


# ---------- 证据编号 ----------

def cite(ctx: RunContext, kind: str, ref_id: str, *, title: str = "", quote: str = "", location: str = "", paper_id: str = "",
         record_id: str = "", extra: dict | None = None, frozen_snapshot: dict | None = None) -> str:
    """登记一条证据并返回编号。同一会话里同一条证据始终是同一个编号。"""
    extra = dict(extra or {})
    if frozen_snapshot is not None:
        from ..knowledge.contracts import sha256
        extra.update(knowledge_snapshot=frozen_snapshot,knowledge_snapshot_sha256=sha256(frozen_snapshot),
                     knowledge_release_id=frozen_snapshot.get('release_id'))
        ref_id='saved:'+sha256(frozen_snapshot)
    else:
        if kind in {"stats", "chunk", "source", "field", "record", "entity"}:
            from ..kb.dataset import current_schema
            extra["kb_schema"] = extra.get("kb_schema") or current_schema()
            if extra["kb_schema"] != "public":
                ref_id = extra["kb_schema"] + "|" + ref_id
        from ..knowledge.releases.selection import citation_identity
        ref_id, extra = citation_identity(kind, ref_id, extra)
        from ..knowledge.client import remote_enabled
        if remote_enabled() and kind in {"stats", "chunk", "source", "field", "record", "entity"}:
            from ..knowledge.snapshots import freeze_citation
            extra = freeze_citation(kind, quote, title, paper_id, record_id, extra)
        else:
            extra.pop('_knowledge_record', None)
            extra.pop('_knowledge_source', None)
    prefix = "M" if kind == "material" else "E"
    with hub.conv_lock(ctx.conversation_id), SessionLocal() as db:
        row = db.scalar(select(Citation).where(Citation.conversation_id == ctx.conversation_id, Citation.kind == kind, Citation.ref_id == ref_id))
        if row is None:
            n = db.scalar(select(func.count()).select_from(Citation).where(Citation.conversation_id == ctx.conversation_id,
                                                                            Citation.tag.like(prefix + "%"))) or 0
            row = Citation(run_id=ctx.run_id, conversation_id=ctx.conversation_id, user_id=ctx.user_id, tag=f"{prefix}{n + 1}", kind=kind,
                           ref_id=ref_id, paper_id=paper_id, record_id=record_id, title=title, quote=quote[:6000], location=location, extra=extra or {})
            db.add(row)
            db.commit()
        tag = row.tag
    with ctx.lock:
        if tag not in ctx.citations_new:
            ctx.citations_new.append(tag)
    return tag


def _loc(hit: dict) -> str:
    ls, le = hit.get("line_start"), hit.get("line_end")
    kind = {"frozen_main_markdown": "正文", "supporting_markdown": "补充材料", "original_pdf_text": "PDF 页面文字"}.get(hit.get("source_kind") or "", "")
    page = f" · PDF 第 {hit['pdf_page']} 页" if hit.get("pdf_page") else ""
    lines = f"第 {ls}–{le} 行" if ls and le and le != ls else (f"第 {ls} 行" if ls else "")
    return " · ".join(x for x in (kind, lines) if x) + page


def _card_line(card: dict) -> str:
    mods = "; ".join(" ".join(x for x in (m.get("gene"), m.get("operation")) if x) for m in card.get("modifications") or [] if m.get("gene") or m.get("operation"))
    meas = "; ".join(" ".join(str(x) for x in (m.get("parameter"), m.get("value"), m.get("unit")) if x is not None) for m in card.get("matched_measurements") or card.get("measurements") or []
                     if any(m.get(k) is not None for k in ("parameter", "value", "unit")))
    parts = [f"宿主={card.get('host') or '未提取'}", f"菌株={card.get('strain') or '未提取'}", f"产物={card.get('product') or '未提取'}",
             f"改造={mods or '未提取'}", f"测量={meas or '未提取'}"]
    context = card.get("host_context") or {}
    if context:
        parts[0] = f"记录对象={card.get('host') or '未记录'}（{context.get('axis')}）"
        parts[1] = f"菌株或材料={card.get('strain') or '未提取'}"
        parts.append(f"角色线索={context.get('role_hint')}")
        if context.get("cell_origin"):
            parts.append(f"细胞来源物种编号={context['cell_origin']}")
    return "，".join(parts)


def _cite_card(ctx: RunContext, card: dict) -> str:
    reference=(("detail:" if "fields" in card else "summary:")+card["record_id"]) if getattr(ctx,"library_full",False) else card["record_id"]
    return cite(ctx, "record", reference, title=card.get("paper_title") or "", quote=_card_line(card),
                location=f"实验记录 · {card.get('case_id')}", paper_id=card.get("paper_id") or "", record_id=card["record_id"],
                extra={"_knowledge_record": card, "kb_schema": card.get("_kb_schema"), "case_id": card.get("case_id"), "completeness": card.get("completeness"), "review_status": card.get("review_status"),
                       "known_count": card.get("known_count"), "missing_critical": card.get("missing_critical")})


# ---------- 知识库 ----------

def kb_overview(ctx: RunContext) -> str:
    """整库的统计数字:一次调用回答"覆盖了哪些宿主/产物/论文、各有多少条记录"这类问题。"""
    from ..kb import service

    with SessionLocal() as db:
        ov = service.overview(db)
    c = ov.get("counts") or {}

    def ranked(rows: list[dict], cap: int = 40) -> str:
        shown = "、".join(f"{r.get('label') or r.get('name')}({r.get('records')})" for r in rows[:cap])
        return shown + (f" 等共 {len(rows)} 类" if len(rows) > cap else "") if rows else "(没有)"

    cov = "、".join(f"{x['label']} {round(100 * x['known'] / x['total']) if x.get('total') else 0}%" for x in ov.get("field_coverage") or [])
    papers = "\n".join(f"- {p['case_id']}《{(p.get('title') or '')[:90]}》(实验记录 {p.get('records')} 条)" for p in ov.get("papers") or [])
    incomplete=(ov.get("dataset") or {}).get("full_library",False)
    release = ov.get("scope_counts") or {}
    body = "\n".join([
        *([f"V7.8 共 {release['measurements']} 条测量，{release['mentions']} 次提及。下列宿主和产物为部分入口，记录数按对象统计，角色单独判读。"] if release else []),
        f"论文 {c.get('papers', 0)} 篇,抽取记录 {c.get('records', 0)} 条。原文覆盖 {c.get('source_papers', '未单列')} 篇。未单列的统计不应视为零，记录数不是归一化成功数。",
        *([f"保留原文引句 {c['reported_evidence']} 条，覆盖 {c.get('records_with_reported_evidence')} 条记录；按非空引句条目计数，保留重复提取，不代表逐字段独立核验。"] if c.get('reported_evidence') is not None else []),
        "按宿主分(括号里是实验记录数):" + ranked(ov.get("hosts") or []),
        "按目标产物分(括号里是实验记录数):" + ("未汇总，不能解释为零" if incomplete and not ov.get("products") else ranked(ov.get("products") or [])),
        "按改造操作分(括号里是涉及的实验记录数):" + ("未汇总，不能解释为零" if incomplete and not ov.get("operations") else ranked(ov.get("operations") or [])),
        "各类信息的提取覆盖率(有多少比例的记录提取到了这类信息):" + (cov or ("未汇总，不能解释为零" if incomplete else "(没有)")),
        ("论文清单（当前仅返回前一页，不能当成完整清单）:\n" if ov.get("papers_truncated") else "论文清单:\n") + (papers or "(没有)"),
    ])
    tag = cite(ctx, "stats", "overview", title="知识库概况", quote=body, location="知识库统计")
    return (f"[{tag}] 知识库概况(统计数字直接来自知识库的结构化数据;{CAVEAT})。引用这些数字时在句末写 [{tag}]。\n" + body
            + "\n需要某个宿主或产物下的具体记录,再用 kb_find_records 按条件筛选;不要为了数数量逐个筛选。")


def _search_notes(result):
    info=result.get('search_info') or {}
    lines=[]
    roles={'product':'产物','substrate':'底物','modification':'改造','strain':'菌株','host':'宿主'}
    if info.get('terms'):
        lines.append('检索概念  '+' · '.join(info['terms']))
    for item in info.get('entities',[]):
        role=roles.get(item.get('role'),'关联实体')
        lines.append(f"{role}  {item['input']} → {item['name']}（{item['id']}）")
    if info.get('context'):
        lines.append('仅作排序  '+' · '.join(info['context']))
    lines.extend(info.get('notes') or [])
    return lines


def _no_matches(result):
    info=result.get('search_info') or {}
    if info.get('invalid'):
        return '请先调整检索条件。'
    if info.get('partial'):
        return '本次检索不完整，不能断言没有匹配项。请缩小范围或重试。'
    if info.get('channels',{}).get('source')=='identifier':
        return '请指定检索词或使用论文编号读取原文。'
    if result.get('offset') and result.get('total'):
        return '超出当前结果页范围，请减小 offset。'
    return '当前条件下未检索到结果。可尝试原文写法或单独检索一个概念。'


def kb_search(ctx: RunContext, query: str, top_k: int = 5, paper: str | None = None, type: str | None = None) -> str:
    from ..kb import service

    top_k = max(1, min(int(top_k or 5), 8))
    with SessionLocal() as db:
        res = service.search_chunks(db, query, top_k=top_k, paper=paper or None, chunk_type=type or None)
    hits = res.get("hits") or []
    if not hits:
        return "\n".join(_search_notes(res)+[_no_matches(res)])
    used = res.get("used") or {}
    how = "文本检索" + (" + 向量检索" if used.get("vector") else "") + (" + 重排" if used.get("rerank") else "")
    out = _search_notes(res) + [f"检索到 {len(hits)} 条({how})。引用时在句末写对应的编号。"]
    for h in hits:
        if h.get('_library_card') is not None:
            card=h['_library_card'];quote=_card_line(card)
            if h.get('search_match'):out.append(h['search_match'])
            tag=cite(ctx,'record','summary:'+card['record_id'],title=card.get('paper_title') or '',quote=quote,
                location='全量抽取记录摘要',paper_id=card['paper_id'],record_id=card['record_id'],
                extra={'_knowledge_record':card,'summary_only':True,'original_sha256':card.get('original_sha256')})
            out.append(f"[{tag}] 记录 {card['record_id']} · {card['case_id']}《{card['paper_title']}》\n"+quote+'\n这是提取摘要，核对事实时继续读取完整记录和原文。')
            continue
        is_rec = h.get("chunk_type") == "experiment_summary"
        text = (h.get("text") or "")[:900]
        if h["chunk_id"] in ctx.seen_refs:       # 本次运行里已经给过全文的片段,只提示编号,省上下文
            text = "(这条在前面的检索里已经返回过,内容同前)" + text[:100] + "…"
        ctx.seen_refs.add(h["chunk_id"])
        tag = cite(ctx, "chunk", h["chunk_id"], title=h.get("paper_title") or "", quote=h.get("text") or "", location="实验记录摘要" if is_rec else _loc(h),
                   paper_id=h.get("paper_id") or "", record_id=h.get("record_id") or "",
                   extra={k: h.get(k) for k in ("case_id", "chunk_type", "start", "end", "line_start", "line_end", "source_kind", "pdf_page", "generated_hint", "score")})
        head = f"[{tag}] {h.get('case_id')}《{h.get('paper_title')}》 · " + (f"实验记录摘要 {h.get('record_id')}({CAVEAT})" if is_rec else f"原文片段 · {_loc(h)}")
        if h.get("search_match"):
            head += ' · '+h['search_match']
        if h.get('matched_literals'):
            head += ' · 片段原词 '+ ' / '.join(h['matched_literals'])
        if h.get("local_definitions"):
            head += ' · 本篇缩写候选 '+ ' / '.join(h['local_definitions'])
        if h.get("evidence_role")=="reference_section":
            head += " · 参考文献段落，仅供寻找原论文，不是被引实验正文证据"
        if h.get("generated_hint"):
            head += " · 注意:这是生成的图像解释,只能当线索,不能作为原始证据"
        out.append(head + "\n" + text)
    return "\n---\n".join(out)


def kb_read_source(ctx: RunContext, paper: str, line_from: int | None = None, line_to: int | None = None,
                   start: int | None = None, end: int | None = None) -> str:
    from ..kb import service

    with SessionLocal() as db:
        res = service.read_source(db, paper, start=start, end=end, line_from=line_from, line_to=line_to, pad=0 if line_from else 300)
    if not res:
        return f"没有找到论文 {paper}。论文编号是 P 加数字,以 kb_overview 的论文清单为准;不确定时先用 kb_search 或 kb_overview 确认。"
    tag = cite(ctx, "source", f"{res['case_id']}:{res['start']}-{res['end']}", title=res.get("title") or "", quote=res["text"],
               location=f"原文 · 第 {res['line_start']}–{res['line_end']} 行", paper_id=res.get("paper_id") or "",
               extra={"_knowledge_source": res, "kb_schema": res.get("_kb_schema"), "case_id": res["case_id"], "start": res["start"], "end": res["end"], "line_start": res["line_start"], "line_end": res["line_end"]})
    note = ""
    if res.get("generated_ranges"):
        note = "\n注意:这段里含有生成的图像解释(不是论文原文),只能当线索。"
    return (f"[{tag}] {res['case_id']}《{res.get('title')}》原文 第 {res['line_start']}–{res['line_end']} 行(全文共 {res.get('total_lines')} 行){note}\n"
            + res["text"][:6000])


def kb_get_record(ctx: RunContext, record_id: str, evidence_offset: int = 0, evidence_limit: int = 5) -> str:
    from ..kb import service

    with SessionLocal() as db:
        rec = service.get_record(db, record_id)
    if not rec:
        return f"没有找到实验记录 {record_id}。"
    tag = _cite_card(ctx, rec)
    reported=rec.get("source_kind")=="frozen_extraction_record"
    label="原始报告字段（尚未逐字段核验原文，不是已支持的科学结论）:" if reported else "已提取的字段(每项后面是原文依据):"
    out = [f"[{tag}] 实验记录 {rec['record_id']} · 论文 {rec.get('case_id')}《{rec.get('paper_title')}》({CAVEAT})", label]
    if rec.get("host_context"):
        out.append(_card_line(rec)[:500])
        out.append("身份关系中 direct 表示直接身份。类别、来源、候选或并列编号仅用于对应范围的检索。")
        for item in (rec.get("normalization") or [])[:14]:
            refs = "、".join(f"{x['id']} ({x['relation']})" for x in item.get("links") or [])
            out.append(f"{item.get('raw_name')} · {refs or item.get('local_id','原名')}")
        for pos in (rec.get('measurement_annotations') or []):
            if pos.get('review_no'):
                out.append(f"表格核对 · 第 {pos['pos']+1} 项测量 · {pos.get('answer')}" +
                           ("，保留正文分歧" if pos.get('conflict_preserved') else ""))
    known = [r for r in rec.get("rows") or [] if r.get("status") == ("reported" if reported else "supported")
             and not (reported and (r.get('path')=='evidence_spans' or r.get('path', '').startswith(('evidence_spans[','evidence_spans.'))))]
    for r in known:
        ev_txt = ""
        for ev in (r.get("evidence") or [])[:2]:
            etag = cite(ctx, "field", ev["evidence_id"], title=rec.get("paper_title") or "", quote=ev.get("quote") or "",
                        location=f"{r.get('label') or r['path']} · " + _loc(ev), paper_id=rec.get("paper_id") or "", record_id=rec["record_id"],
                        extra={"kb_schema": rec.get("_kb_schema"), "case_id": rec.get("case_id"), "field_path": r["path"], "value": r.get("value"), "start": ev.get("start"), "end": ev.get("end"),
                               "line_start": ev.get("line_start"), "line_end": ev.get("line_end"), "verified": ev.get("verified"), "source_kind": ev.get("source_kind")})
            ev_txt += f" [{etag}] 原文:\"{(ev.get('quote') or '')[:260]}\""
        out.append(f"- {r.get('label') or r['path']} = {r.get('value')}{ev_txt}")
    if not known:
        out.append("- (没有已提取的字段)")
    missing = rec.get("missing_critical") or []
    if missing:
        out.append("未提取的关键字段:" + "、".join(missing[:12]))
    if reported:
        from .library_evidence import record_quotes
        out.append(record_quotes(rec, evidence_offset, evidence_limit))
    return "\n".join(out)


def kb_find_records(ctx: RunContext, q: str | None = None, host: str | None = None, product: str | None = None, gene: str | None = None,
                    paper: str | None = None, operation: str | None = None, limit: int = 10, offset: int = 0) -> str:
    from ..kb import service

    limit = max(1, min(int(limit or 8), 12))
    offset=int(offset)
    if not 0<=offset<=1000000:raise ValueError("分页位置超出范围。")
    with SessionLocal() as db:
        res = service.list_records(db, q=q or None, host=host or None, product=product or None, gene=gene or None, paper=paper or None,
                                   operation=operation or None, limit=limit, offset=offset)
    items = res.get("items") or []
    if not items:
        return "\n".join(_search_notes(res)+[_no_matches(res)])
    qualifier='已核对至少' if res.get('limited') else '共'
    out = _search_notes(res)+[f"{qualifier} {res.get('total')} 条记录符合，本页第 {offset+1}–{offset+len(items)} 条({CAVEAT})。用 kb_get_record 核对完整记录。"]
    if res.get("has_more"):
        out.append(f"下一页保持相同条件并设置 offset={offset+len(items)}。")
    for c in items:
        if c.get('search_match'):out.append(c['search_match'])
        out.append(f"[{_cite_card(ctx, c)}] {c['record_id']} · {c.get('case_id')}《{(c.get('paper_title') or '')[:70]}》\n  {_card_line(c)}")
    return "\n".join(out)


def kb_entity(ctx: RunContext, name: str) -> str:
    from ..kb import service

    with SessionLocal() as db:
        found = service.find_entities(db, name, limit=5)
    if not found:
        # 公共图谱只是有限邻域,查不到很常见。直接退回原文检索,比回一句"没找到"有用
        return (f"图谱里没有「{name}」这个实体(本知识库的公共图谱只收录了有限的邻域,查不到不代表文献没提到)。"
                f"下面是原文里与它相关的片段:\n\n") + kb_search(ctx, name, top_k=4)
    with SessionLocal() as db:
        ent = service.get_entity(db, found[0]["entity_id"])
    if not ent:
        return "在本次固定版本中没有找到该编号。"
    e = ent["entity"]
    e["id"] = e["entity_id"]
    lines = []
    for a in (ent.get("assertions") or [])[:24]:
        other = a.get("other") or {}
        arrow = "→" if a.get("direction") == "out" else "←"
        lines.append(f"{arrow} {a.get('predicate')} {other.get('name') or other.get('id')}({other.get('type')},{a.get('source_db')},{a.get('validation_status') or '未验证'})")
    links = [f"{v['src']} {v['rel']} {v['dst']}" for v in ent.get('cross_references') or []]
    if ent.get('by_relation'):
        links.append("按关系统计关联记录 " + "、".join(f"{k} {n}" for k,n in sorted(ent['by_relation'].items())))
    if e.get("identity_level")=="occurrence":
        links.append("独立提及 · "+str(e.get("field_path") or e.get("source") or "原名"))
    tag = cite(ctx, "entity", e["id"], title=e.get("name") or e["id"], quote="\n".join(links+lines) or "(没有关联断言)", location=f"图谱实体 · {e.get('type')}",
               extra={"type": e.get("type"), "aliases": e.get("aliases"), "source": e.get("source")})
    out = [f"[{tag}] 实体 {e.get('name') or e['id']}({e.get('type')},编号 {e['id']})", "别名:" + "、".join((e.get("aliases") or [])[:8]) if e.get("aliases") else "别名:无"]
    if links:
        out.extend(links)
        out.append("仅 direct 可作直接身份。来源、类别与并列路径分开解释。")
    if len(found)>1:
        out.append("检索到多个对象。以下记录属于当前所列编号，需结合原名和物种判别。")
    if lines:
        out.append("图谱关系(来自公共数据库,未升级为已验证;没有某条边不代表生物学上不存在):")
        out += ["  " + x for x in lines]
    recs = ent.get("records") or []
    if recs:
        out.append(f"提到它的实验记录({len(recs)} 条,{CAVEAT}):")
        for c in recs[:10]:
            out.append(f"  [{_cite_card(ctx, c)}] {c['record_id']} · {c.get('case_id')} · {_card_line(c)}")
    if len(found) > 1:
        out.append("其他名字相近的实体:" + "、".join(f"{x.get('name') or x['entity_id']}({x.get('type')})" for x in found[1:]))
    return "\n".join(out)


# ---------- 证据夹 ----------

def evidence_list(ctx: RunContext) -> str:
    """用户收藏的证据。会话在项目里时只看这个项目的,否则看全部。"""
    from ..kb import service
    from ..models import EvidenceItem

    with SessionLocal() as db:
        stmt = select(EvidenceItem).where(EvidenceItem.user_id == ctx.user_id)
        if ctx.project_id:
            stmt = stmt.where(EvidenceItem.project_id == ctx.project_id)
        items = list(db.scalars(stmt.order_by(EvidenceItem.created_at.desc()).limit(30)))
        if not items:
            return "证据夹里" + ("(当前项目)" if ctx.project_id else "") + "还没有收藏任何条目。可以提醒用户在知识库或回答的引用处点\"加入证据夹\"。"
        out = [f"证据夹里有 {len(items)} 条({CAVEAT})。引用时写每条前面的编号。"]
        for it in items:
            note = f"\n  用户备注:{it.note[:300]}" if it.note else ""
            snap = it.snapshot or {}
            if it.kind == "record":
                card = snap or service.get_record(db, it.ref_id)
                if card:
                    if snap:
                        frozen={'pins':snap.get('_knowledge_pins') or {'demo_schema':snap.get('_kb_schema')},'kind':'record',
                            'quote':_card_line(card),'title':card.get('paper_title') or it.title,'paper_id':card.get('paper_id') or '',
                            'record_id':card.get('record_id') or it.ref_id,'record':dict(card)}
                        if snap.get('_knowledge_release_id'):frozen['release_id']=snap['_knowledge_release_id']
                        tag=cite(ctx,'record',it.ref_id,title=frozen['title'],quote=frozen['quote'],record_id=frozen['record_id'],
                            paper_id=frozen['paper_id'],location='已收藏的历史快照',frozen_snapshot=frozen)
                    else:tag=_cite_card(ctx,card)
                    out.append(f"[{tag}] 实验记录 {card['record_id']} · {card.get('case_id')}《{(card.get('paper_title') or '')[:70]}》\n  {_card_line(card)}{note}")
                    continue
                out.append(f"- 实验记录 {it.ref_id}(知识库里已经找不到这条记录){note}")
            elif it.kind == "paper":
                out.append(f"- 论文 {snap.get('case_id') or it.ref_id}《{(snap.get('title') or it.title)[:90]}》,实验记录 {snap.get('records', '?')} 条。"
                           f"要引用其中的内容,用 kb_search 加 paper 参数在这篇里检索。{note}")
            elif it.kind == "entity":
                out.append(f"- 图谱实体 {snap.get('name') or it.title}({snap.get('type') or ''},编号 {it.ref_id})。要看它的关系用 kb_entity。{note}")
            else:
                out.append(f"- 原文片段《{it.title[:90]}》(片段编号 {it.ref_id})。要引用它,用 kb_search 按标题或关键词把这段检索出来。{note}")
    return "\n".join(out)


# ---------- 用户材料 ----------

def _materials(db, ctx: RunContext) -> list[FileObj]:
    q = select(FileObj).where(FileObj.user_id == ctx.user_id, FileObj.kind == "material", FileObj.deleted.is_(False))
    conds = [FileObj.conversation_id == ctx.conversation_id]
    if ctx.project_id:
        conds.append(FileObj.project_id == ctx.project_id)
    from sqlalchemy import or_

    return list(db.scalars(q.where(or_(*conds)).order_by(FileObj.created_at)))


def material_list(ctx: RunContext) -> str:
    with SessionLocal() as db:
        files = _materials(db, ctx)
    if not files:
        return "当前项目和会话里没有上传的材料。"
    return "可用的材料:\n" + "\n".join(f"- {f.name}(编号 {f.id[:8]},{f.size / 1024:.0f} KB)" for f in files)


def material_read(ctx: RunContext, file: str, offset: int = 0) -> str:
    offset = max(0, int(offset or 0))
    with SessionLocal() as db:
        files = _materials(db, ctx)
    key = (file or "").strip().lower()
    f = next((x for x in files if x.id.startswith(key) or x.name.lower() == key), None) or next((x for x in files if key and key in x.name.lower()), None)
    if f is None:
        return f"没有找到材料「{file}」。先用 material_list 看有哪些材料。"
    if is_image(f.name):
        return _read_image(ctx, f)
    text = extract_text(abs_path(f), f.name)
    if not text:
        return f"材料 {f.name} 不是可读文本的格式(例如压缩包)。任务模式下它在工作目录的 inputs/ 里,可以用命令处理。"
    window = text[offset:offset + 6000]
    tag = cite(ctx, "material", f"{f.id}:{offset}", title=f.name, quote=window, location=f"用户材料 · 第 {offset}–{offset + len(window)} 字",
               extra={"file_id": f.id, "offset": offset, "length": len(window)})
    more = f"\n(后面还有 {len(text) - offset - len(window)} 字,继续读请传 offset={offset + len(window)})" if offset + len(window) < len(text) else ""
    return f"[{tag}] 用户材料 {f.name}(第 {offset}–{offset + len(window)} 字,共 {len(text)} 字)\n{window}{more}"


VISION_ASK = ("请把这张图里的内容完整、客观地转述成文字,供另一位没看到图的同事使用:"
              "1) 图里所有看得清的文字、数字、单位、图例、坐标轴标签,照原样抄写;"
              "2) 如果是表格,按行列转成文本表格;"
              "3) 如果是曲线图、柱状图、电泳图、通路图等,说明图的类型、每个系列或条带分别是什么、能读出的数值和大致趋势;"
              "4) 看不清或被遮挡的地方直接写\"看不清\",不要猜,不要补充图里没有的结论。")
IMAGE_MAX = 6 * 1024 * 1024


def _read_image(ctx: RunContext, f: FileObj) -> str:
    """图片材料:让支持看图的模型把图转述成文字,再交给智能体。转述结果按文件缓存,同一张图只花一次钱。
    单独发一次请求而不是把图直接塞进对话:这样模型不支持看图时只是这一步失败,不会把整个会话卡死。"""
    import asyncio
    import base64

    from ..runtime import get_cfg
    from .gateway import _record
    from .llm import UpstreamError, complete_text

    path = abs_path(f)
    vision = (get_cfg()["model"].get("vision") or "").strip()
    model, upstream = (vision, None) if vision else (ctx.model, ctx.upstream)
    cache = path.with_suffix(path.suffix + ".vision.txt")
    if cache.exists() and cache.stat().st_mtime >= path.stat().st_mtime:
        desc = cache.read_text(encoding="utf-8")
    else:
        if not path.exists():
            return f"材料 {f.name} 的文件内容已经丢失。"
        if path.stat().st_size > IMAGE_MAX:
            return f"图片 {f.name} 太大({path.stat().st_size / 1024 / 1024:.1f} MB),超过 6 MB 的图没法送去识别。请用户压缩或裁剪后再上传。"
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}[path.suffix.lower()]
        blocks = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(path.read_bytes()).decode()}},
                  {"type": "text", "text": VISION_ASK}]
        try:
            desc, usage = asyncio.run(complete_text("你是严谨的科研助理,负责把图片内容如实转述成文字。", blocks, model=model, max_tokens=4000, upstream=upstream))
        except UpstreamError as e:
            return (f"没能读出图片 {f.name}:模型服务返回 {e.status}。多半是当前用的模型({model})不支持看图。"
                    "如实告诉用户:可以请管理员在\"管理后台 → 模型与提示词\"里填一个支持图片的\"看图模型\",或者把图里的内容用文字发过来。")
        except Exception as e:  # noqa: BLE001
            return f"没能读出图片 {f.name}:{type(e).__name__}。如实告诉用户这张图没读成,不要猜图里的内容。"
        _record(ctx, usage, kind="vision")
        desc = desc.strip()
        if not desc or "[Unsupported Image]" in desc or len(desc) < 8:
            return (f"没能读出图片 {f.name}:当前用的模型({model})看不了图。"
                    "如实告诉用户:可以请管理员在\"管理后台 → 模型与提示词\"里填一个支持图片的\"看图模型\",或者把图里的内容用文字发过来。")
        try:
            cache.write_text(desc, encoding="utf-8")
        except OSError:
            pass
    tag = cite(ctx, "material", f"{f.id}:image", title=f.name, quote=desc[:6000], location="用户材料 · 图片(模型转述的内容)",
               extra={"file_id": f.id, "image": True})
    return (f"[{tag}] 用户材料 {f.name}(图片)。下面是模型对这张图的文字转述,不是原图本身:转述可能有错,"
            f"关键数值建议提醒用户对照原图。引用时写 [{tag}]。\n{desc[:6000]}")


def memory_save(ctx: RunContext, content: str, scope: str = "project") -> str:
    content = (content or "").strip()
    if not content:
        return "内容为空,没有保存。"
    if scope == "project" and not ctx.project_id:
        scope = "user"
    scope_id = {"user": "", "project": ctx.project_id or "", "conversation": ctx.conversation_id}.get(scope)
    if scope_id is None:
        return "scope 只能是 user、project 或 conversation。"
    with SessionLocal() as db:
        db.add(Memory(user_id=ctx.user_id, scope=scope, scope_id=scope_id, content=content[:1000], created_at=now(), updated_at=now()))
        db.commit()
    hub.emit(ctx.run_id, "memory", {"scope": scope, "content": content[:1000]})
    return "已记住。" + {"user": "(对你的所有会话生效)", "project": "(对这个项目里的会话生效)", "conversation": "(只在这个会话里生效)"}[scope]


# ---------- 工具清单 ----------

def _schema(props: dict[str, Any], required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S, I = {"type": "string"}, {"type": "integer"}

TOOLS: dict[str, dict[str, Any]] = {
    "kb_overview": {
        "fn": kb_overview, "group": "text",
        "description": "知识库的整体统计:论文清单、实验记录总数、按宿主/目标产物/改造操作的记录数、各类信息的提取覆盖率。问\"知识库里有哪些/有多少\"这类概况问题时先用它,一次调用就够,不要逐个筛选去数。",
        "schema": _schema({}, []),
    },
    "kb_search": {
        "fn": kb_search, "group": "text",
        "description": "检索当前版本的论文原文和抽取记录。保持科学记号、数值单位及标识符完整。区分精确条件、相关候选和未完成的检索。根据原文核对方向、否定、比较对象和证据角色，不能从片段共现推断因果。",
        "schema": _schema({"query": {**S, "description": "保留原始写法，包括大小写、连字符和位置。双引号限定完整短语。全量库可用产物、底物等角色前缀加冒号。"},
                           "top_k": {**I, "description": "返回条数,默认 5,最多 8。结果不相关时换检索词,而不是加大这个数"},
                           "paper": {**S, "description": "只在某篇论文里查时填论文编号(P 加数字,编号以 kb_overview 的论文清单或检索结果里出现的为准);不填就是全库"},
                           "type": {**S, "enum": ["source_passage", "experiment_summary"],
                                    "description": "source_passage 只要论文原文片段;experiment_summary 只要结构化实验记录的摘要;不填两种都要"}}, ["query"]),
    },
    "kb_read_source": {
        "fn": kb_read_source, "group": "text",
        "description": "按行号或字符区间读取某篇论文的原文,用来核对上下文或把检索到的片段读完整。一次最多约 6000 字(大约 60 行),只读需要的那一段。",
        "schema": _schema({"paper": {**S, "description": "论文编号(P 加数字),以检索结果或 kb_overview 里出现的为准"},
                           "line_from": {**I, "description": "从第几行读起(行号从 1 开始)。检索结果里写着\"第 a–b 行\",想看上下文就从 a 往前二三十行开始"},
                           "line_to": {**I, "description": "读到第几行(含)。和 line_from 配对使用,一次不要超过约 60 行"},
                           "start": {**I, "description": "按字符位置读时的起点。只有手里是字符区间(而不是行号)时才用,和 line_from 二选一"},
                           "end": {**I, "description": "按字符位置读时的终点,和 start 配对使用"}}, ["paper"]),
    },
    "kb_find_records": {
        "fn": kb_find_records, "group": "graph",
        "description": "按宿主、产物、基因、论文、干预方式等条件筛选结构化的实验记录。条件用英文原名,例如 host=\"Saccharomyces cerevisiae\"。",
        "schema": _schema({"q": {**S, "description": "可选。全量库支持完整术语、引号短语、文献编号和实体 ID。按单个底物检索可用 底物:名称"},
                           "host": {**S, "description": "宿主的英文名或其中一部分,不区分大小写;可用的取值见 kb_overview 的\"按宿主分\"(可选)"},
                           "product": {**S, "description": "限定产物角色。全量库优先按已发布的唯一实体 ID 或名称筛选，有歧义时保留原词。"},
                           "gene": {**S, "description": "被改造的基因名,按原文写法(可选)"},
                           "paper": {**S, "description": "只看某篇论文的记录时填论文编号(可选)"},
                           "operation": {**S, "description": "干预方式的原始取值(可选),可用的取值见 kb_overview 的\"按改造操作分\""},
                           "offset": {**I, "description": "跳过的记录数，默认0。继续查看下一页时保持原筛选条件，使用上一页给出的offset。"},
                           "limit": {**I, "description": "最多列几条,默认 10,最多 12。条件之间是\"并且\"的关系,一条都筛不到时先去掉一两个条件"}}, []),
    },
    "evidence_list": {
        "fn": evidence_list, "group": "text",
        "description": "读取用户证据夹里收藏的条目(实验记录、原文片段、论文、实体)和用户写的备注。用户说\"我收藏的\"\"证据夹里的\"\"这组对比\"时用它。",
        "schema": _schema({}, []),
    },
    "kb_get_record": {
        "fn": kb_get_record, "group": "graph",
        "description": "查看实验记录的全部提取字段及原文引句、章节/表图位置和异常状态。全量引句是记录/主张级证据，不代表逐字段核验；用kb_read_evidence继续核对引句原文。",
        "schema": _schema({"record_id": {**S, "description": "原样照抄kb_find_records、kb_search或evidence_list返回的记录编号"},
            "evidence_offset": {**I, "description": "原文引句分页起点，默认0；继续查看时保留record_id"},
            "evidence_limit": {**I, "description": "每页引句数，默认5，最多10"}}, ["record_id"]),
    },
    "kb_read_evidence": {
        "fn": kb_read_evidence, "group": "graph",
        "description": "读取记录中一条完整提取引句、主张、章节和表图位置，并在当前固定版本原文中定位。返回明确的匹配/候选/未定位状态；不能把候选或提取值当作已核实科学结论。",
        "schema": _schema({"evidence_id": {**S, "description": "原样使用kb_get_record返回的引句ID，不自行拼接"},
            "offset": {**I, "description": "长引句的字符起点，默认0；返回继续位置时使用该值"}}, ["evidence_id"]),
    },
    "kb_entity": {
        "fn": kb_entity, "group": "graph",
        "description": "在知识图谱里查一个实体(化合物、基因、酶、通路、菌种):别名、与其他实体的关系、提到它的实验记录。",
        "schema": _schema({"name": {**S, "description": "实体的英文名、别名或数据库编号(化合物名、基因名、酶名、通路名都可以);查不到时会自动改为在原文里检索这个词"}}, ["name"]),
    },
    "material_list": {
        "fn": material_list, "group": "base",
        "description": "列出用户在当前项目和会话里上传的材料文件。",
        "schema": _schema({}, []),
    },
    "material_read": {
        "fn": material_read, "group": "base",
        "description": "读取用户上传的一份材料:PDF、Word、PPT、Excel、CSV、文本直接读出文字;图片(png、jpg 等)会先由模型转述成文字再返回。返回内容前有材料编号,如 [M1],引用材料时用它。一次最多约 6000 字,长材料分几次读。",
        "schema": _schema({"file": {**S, "description": "文件名(可以只写一部分)或 material_list 给出的编号"},
                           "offset": {**I, "description": "从第几个字开始读,默认 0。上一次返回的末尾会告诉你接着读该传多少;图片不用传"}}, ["file"]),
    },
    "memory_save": {
        "fn": memory_save, "group": "base",
        "description": "用户明确要求\"记住\"某个偏好或背景时,把它保存下来,之后的对话会自动带上。不要擅自保存。",
        "schema": _schema({"content": {**S, "description": "要记住的内容,写成一句完整、脱离上下文也看得懂的话(例如\"回答里的产量一律换算成 g/L\"),不超过 1000 字"},
                           "scope": {**S, "enum": ["user", "project", "conversation"],
                                     "description": "生效范围:user 对这个用户的所有会话生效;project 只对当前项目(会话不在项目里时自动改成 user);conversation 只对当前会话。默认 project"}}, ["content"]),
    },
}

from .neo4j_tools import tool_specs as _neo4j_tool_specs

TOOLS.update(_neo4j_tool_specs(cite))
from .corpus_tools import tool_specs as _corpus_tool_specs
TOOLS.update(_corpus_tool_specs(cite))

GROUPS = {"none": {"base"}, "text": {"base", "text"}, "hybrid": {"base", "text", "graph"}}


def tools_for(ctx: RunContext) -> list[str]:
    from ..config import get_settings

    allowed = GROUPS.get(ctx.kb_mode, GROUPS["hybrid"])
    return [name for name, t in TOOLS.items() if t["group"] in allowed
            and (not t.get("requires_neo4j") or get_settings().neo4j_enabled)
            and (not t.get("requires_semantic") or get_settings().neo4j_semantic_enabled)
            and (not t.get("requires_corpus") or get_settings().corpus_enabled)]


def call_tool(ctx: RunContext, name: str, args: dict[str, Any]) -> tuple[str, bool]:
    """返回 (文本结果, 是否出错)。"""
    if name not in tools_for(ctx):
        return f"这次运行里不能使用工具 {name}。", True
    with ctx.lock:          # 额度只有一个口径(见 RunContext.budget_used),这里和网关、提示词说的是同一个数
        over = ctx.budget_used() >= ctx.max_tool_calls
        if not over:
            ctx.mcp_calls += 1
    if over:       # 一口气并行发出很多调用时,超出的部分不执行,让模型用已经拿到的结果作答
        return "本次运行的工具调用次数已经用完,这次调用没有执行。不要再调用任何工具,直接根据已经拿到的信息给出最终回答,并说明哪些内容没来得及查证。", True
    fn: Callable[..., str] = TOOLS[name]["fn"]
    props = TOOLS[name]["schema"]["properties"]
    clean = {k: v for k, v in (args or {}).items() if k in props and v is not None and v != ""}
    try:
        return fn(ctx, **clean), False
    except TypeError as e:
        return f"参数不对:{e}", True
    except Exception as e:  # 工具内部出错不应让整轮对话崩掉,把原因告诉模型
        return f"工具执行出错:{type(e).__name__}: {e}"[:500], True
