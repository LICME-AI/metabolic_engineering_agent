"""Opt-in real Kimi/Harness/MCP acceptance; consumes the configured subscription quota."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import time
import traceback

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    lane = parser.add_mutually_exclusive_group()
    lane.add_argument('--expect-semantic', action='store_true')
    lane.add_argument('--expect-nonvector', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    values = dotenv_values(ROOT / 'configs/server.env')
    account = json.loads((Path(values['DATA_DIR']) / 'server/admin-credentials.json').read_text())
    with httpx.Client(base_url=values['PUBLIC_BASE_URL'], timeout=30, trust_env=False) as client:
        def get(path):
            response = client.get(path)
            response.raise_for_status()
            return response.json()
        def post(path, body):
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()
        require(not get('/api/health')['mock'], 'The running service still uses simulated responses')
        post('/api/auth/login', account)
        config = get('/api/admin/config')
        require(config['provider']['key_set'], 'No effective provider key')
        require(config['provider']['api_format'] == 'anthropic', 'Native protocol was not selected')
        require(config['provider']['base_url'] == 'https://api.kimi.com/coding/v1', 'Wrong subscription endpoint')
        require(not any(config['prices'].values()), 'Subscription is incorrectly priced as per-token RMB')
        models = get('/api/models')
        chosen = next(m for m in models['site'] if m['model'] == 'kimi-for-coding' and m['enabled'])
        title = '[语义检索验收] 酿酒酵母与对香豆酸' if args.expect_semantic else '[Kimi 验收] 酿酒酵母与对香豆酸'
        if args.expect_nonvector:
            title = '[非向量取证验收] 酿酒酵母与对香豆酸'
            require(not get('/api/neo4j/semantic/status')['enabled'], 'Vector tools remain enabled')
            require(not config['env']['retrieval']['vector_enabled'], 'A vector lane remains enabled')
        corpus_status = get('/api/corpus/status') if args.expect_nonvector else None
        if args.expect_nonvector:
            require(corpus_status['verified'], 'Published source tools have not been configured')
        semantic_status = get('/api/neo4j/semantic/status') if args.expect_semantic else None
        if args.expect_semantic:
            require(semantic_status['enabled'], 'Semantic integration was not enabled')
        conv = post('/api/conversations', {'title': title,
                    'mode': 'qa', 'kb_mode': 'hybrid', 'model_id': chosen['id']})
        prompt = '我想用酿酒酵母生产对香豆酸。帮我查查别人已经做到什么水平了，主要用了哪些改造策略，我可以从什么基础菌株和路线开始？'
        sent = post('/api/conversations/' + conv['id'] + '/messages', {'content': prompt})
        run_id = sent['run_id']
        (args.output / 'live-run.json').write_text(json.dumps({'run_id': run_id, 'conversation_id': conv['id']}, indent=2))
        print('Started one real Kimi agent acceptance run: ' + run_id, flush=True)
        started, last_note = time.monotonic(), 0
        while time.monotonic() - started < 340:
            trace = get('/api/runs/' + run_id + '/trace')
            run = trace['run']
            steps = [event['data'].get('tool') for event in trace['events']
                     if event['type'] == 'step' and event['data'].get('tool')]
            elapsed = int(time.monotonic() - started)
            if elapsed - last_note >= 20:
                print(json.dumps({'seconds': elapsed, 'status': run['status'], 'tools': steps}), flush=True)
                last_note = elapsed
            if run['status'] not in {'queued', 'running', 'waiting_user'}:
                break
            time.sleep(2)
        else:
            post('/api/runs/' + run_id + '/stop', {})
            raise TimeoutError('Stopped real acceptance at the configured client deadline')
        detail = get('/api/conversations/' + conv['id'])
        answer = [m for m in detail['messages'] if m['role'] == 'assistant'][-1]
        text = answer['content']
        (args.output / 'answer.md').write_text(text)
        (args.output / 'trace.json').write_text(json.dumps(trace, ensure_ascii=False, indent=2))
        require(run['status'] == 'completed', 'Real run failed: ' + str(run.get('error')))
        require(text.strip() and '模拟模型' not in text, 'Answer is empty or still simulated')
        require(steps, 'The agent did not invoke knowledge tools')
        if args.expect_semantic:
            require('neo4j_semantic_search' in steps, 'The agent did not actually use the new vector tool')
        if args.expect_nonvector:
            require(not {'neo4j_semantic_search', 'neo4j_read_passage'}.intersection(steps), 'A disabled vector tool was used')
            require('corpus_read_source' in steps, 'The agent did not read published raw text')
            require({'neo4j_search', 'corpus_find_papers'}.intersection(steps), 'The agent did not discover evidence')
        require(re.search(r'\[E\d+\]', text), 'No evidence references in synthesized answer')
        citations = answer.get('citations') or []
        require(citations, 'No citations were persisted')
        semantic_citations = 0
        published_citations = 0
        for citation in citations:
            detail = get('/api/conversations/' + conv['id'] + '/citations/' + citation['tag'])
            neo = detail.get('neo4j') or {}
            if neo.get('evidence_type') == 'semantic_source_passage':
                if semantic_status is None:
                    semantic_status = get('/api/neo4j/semantic/status')
                frozen = neo['snapshot']
                digest = hashlib.sha256(json.dumps(frozen, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()
                require(digest == neo['snapshot_sha256'], 'Semantic citation snapshot hash differs')
                require(detail['source']['text'] == frozen['passage']['text'], 'Citation did not replay frozen source text')
                require(frozen['versions'] == semantic_status['versions'], 'Semantic citation used different graph/corpus pins')
                semantic_citations += 1
            if neo.get('evidence_type') == 'published_source_passage':
                frozen = neo['snapshot']
                digest = hashlib.sha256(json.dumps(frozen, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()
                require(digest == neo['snapshot_sha256'], 'Published source snapshot hash differs')
                require(detail['source']['text'] == frozen['passage']['text'], 'Frozen raw source text differs')
                if corpus_status is not None:
                    require(frozen['versions'] == corpus_status['versions'], 'Published source version differs')
                published_citations += 1
        if args.expect_semantic:
            require(semantic_citations > 0, 'No frozen semantic evidence was persisted')
        if args.expect_nonvector:
            require(published_citations > 0, 'No frozen non-vector original source citation')
        kb = get('/api/kb/overview')
        require(kb['counts']['papers'] == 24 and kb['counts']['records'] == 66, 'Curated display data changed')
        result = {'status': 'passed', 'real_provider': 'Kimi Coding Plan', 'model': run['model'],
                  'conversation_id': conv['id'], 'run_id': run_id, 'tools': steps,
                  'answer_chars': len(text), 'citation_count': len(citations), 'stats': run.get('stats'),
                  'mock': False, 'display_dataset': kb['dataset']['id']}
        result['semantic_citations'] = semantic_citations
        result['published_source_citations'] = published_citations
        (args.output / 'live-acceptance.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps(result, ensure_ascii=False), flush=True)
        print('ANSWER:\n' + text[:6000], flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print(traceback.format_exc(), flush=True)
        raise SystemExit(1)
