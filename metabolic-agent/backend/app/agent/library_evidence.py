"""Agent access to reported quotes and their real, version-pinned source windows."""


def record_quotes(record, offset=0, limit=5):
    offset, limit = int(offset), int(limit)
    if not 0 <= offset <= 100000 or not 1 <= limit <= 10:
        raise ValueError('原文引句分页参数超出范围。')
    entries = record.get('reported_evidence') or []
    messages = (record.get('evidence_status') or {}).get('messages') or []
    out = ['记录中的原文引句（主张级证据，不等于每个字段已独立核验）：']
    out.extend('数据状态：' + message for message in messages)
    for entry in entries[offset:offset + limit]:
        quote = entry['quote']
        out.append(f"- 引句 {entry['evidence_id']} · {entry.get('location_label') or '未提取位置'}\n"
            f"  原始主张：{entry.get('claim') or '未提取'}\n  引句：{quote[:1200]}"
            + (f'\n  这里只展示前1200字，全文{len(quote)}字。' if len(quote) > 1200 else '')
            + '\n  使用 kb_read_evidence 按此引句ID读取完整引句并核对原文。')
    if offset + limit < len(entries):
        out.append(f'共有{len(entries)}条引句；下一页保持record_id，设置evidence_offset={offset + limit}。')
    elif not entries:
        out.append('当前记录没有可展示的非空原文引句，不能据此推断论文没有相关证据。')
    return '\n'.join(out)


def read_evidence(ctx, evidence_id, offset=0):
    from ..db import SessionLocal
    from ..kb import service
    from .tools import cite
    offset = int(offset)
    if not 0 <= offset <= 100000:
        raise ValueError('引句起点超出范围。')
    with SessionLocal() as db:
        result = service.get_evidence(db, evidence_id)
    if result is None:
        return '没有找到这条原文引句，请原样使用kb_get_record返回的引句ID。'
    evidence, record, source = result['evidence'], result['record'], result.get('source')
    if source is not None and (not isinstance(source.get('text'), str) or not source['text'].strip()):
        source = None
        evidence = dict(evidence, location_status='legacy_source_window_unavailable')
    quote = evidence.get('quote') or ''
    extra = {'case_id': record.get('case_id'), '_knowledge_evidence': evidence,
        '_knowledge_record': dict(record, reported_evidence=[evidence], evidence_status=result.get('evidence_status')),
        'verified': evidence.get('verified', False), 'source_kind': evidence.get('source_kind'),
        **{key: evidence.get(key) for key in ['start', 'end', 'line_start', 'line_end']}}
    if source is not None:
        extra['_knowledge_source'] = source
    tag = cite(ctx, 'field' if source is not None and evidence.get('verified') else 'record', evidence_id,
        title=record.get('paper_title') or '', quote=quote,
        location=evidence.get('location_label') or '未提取位置', paper_id=record['paper_id'],
        record_id=record['record_id'], extra=extra)
    out = [f"[{tag}] {record.get('case_id')} 原文引句 {evidence_id}",
        '原始主张：' + str(evidence.get('claim') or '未提取'),
        '提取位置：' + str(evidence.get('location_label') or '未提取位置'),
        f"定位状态：{evidence.get('location_status') or '未定位'}；原文引句匹配不等于科学结论或逐字段验收。",
        f'提取引句（第{offset + 1}–{min(offset + 6000, len(quote))}字，共{len(quote)}字）：\n' + quote[offset:offset + 6000]]
    if offset + 6000 < len(quote):
        out.append(f'继续同一evidence_id，设置offset={offset + 6000}。')
    if source:
        out.append(f"来源文件已核验，第{source['line_start']}–{source['line_end']}行：\n" + source['text'])
        if not evidence.get('verified'):
            out.append('这是按提取位置找到的原文候选，尚未匹配该引句，不得把候选当作已核实支持。')
    else:
        out.append('当前未取得可读原文窗口，保留提取引句和位置，不声称原文已核验。')
    return '\n'.join(out)
