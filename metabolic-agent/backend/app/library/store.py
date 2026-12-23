"""Read-only disk queries over a sealed full-library projection."""
from contextlib import contextmanager
import hashlib,json,re,sqlite3,time
from . import audited
from pathlib import Path

from ..knowledge.contracts import KnowledgeError


def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def terms(query):
    from .query_plan import compile_query
    return compile_query(query).expression()


class Library:
    def __init__(self,path,*,verify=True):
        self.path=Path(path);raw=self.path.read_bytes();self.manifest=json.loads(raw)
        if self.manifest.get('schema')!='metabolic_library_v1' or self.manifest.get('sample_only'):
            raise KnowledgeError('全量索引未完成正式构建。')
        self.database=Path(self.manifest['database'])
        if not self.database.is_absolute() or self.database.is_symlink():raise KnowledgeError('索引位置不符合固定版本契约。')
        if verify and file_sha(self.database)!=self.manifest['sha256']:raise KnowledgeError('全量索引摘要不匹配。')
        self.extra_signatures={}
        for key in ['entity_database','term_database','source_database','record_search_database','occurrence_database']:
            if self.manifest.get(key):
                extra=Path(self.manifest[key])
                if verify and file_sha(extra)!=self.manifest[key.replace('database','sha256')]:raise KnowledgeError('身份查询索引摘要不匹配。')
                self.extra_signatures[str(extra)]=(extra.stat().st_size,extra.stat().st_mtime_ns)
        self.signature=self.stamp();self.manifest_sha=hashlib.sha256(raw).hexdigest()
        from .evidence_summary import load_summary
        self.evidence_summary=load_summary(self.manifest)
        if self.evidence_summary is not None:
            summary=Path(self.manifest['evidence_summary'])
            self.extra_signatures[str(summary)]=(summary.stat().st_size,summary.stat().st_mtime_ns)

        if audited.available(self):audited.verify(self)

    def stamp(self):
        stat=self.database.stat();return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns

    def assert_current(self):
        if any((Path(path).stat().st_size,Path(path).stat().st_mtime_ns)!=value for path,value in self.extra_signatures.items()):raise KnowledgeError('身份查询索引发生变化。')
        if self.stamp()!=self.signature or file_sha(self.path)!=self.manifest_sha:raise KnowledgeError('固定索引发生变化，已停止读取。')

    @contextmanager
    def connect(self):
        self.assert_current();db=sqlite3.connect(self.database.as_uri()+'?mode=ro',uri=True,timeout=2);db.row_factory=sqlite3.Row
        if self.manifest.get('term_database'):db.execute('ATTACH DATABASE ? AS identities',(Path(self.manifest['term_database']).as_uri()+'?mode=ro',))
        if self.manifest.get('record_search_database'):db.execute('ATTACH DATABASE ? AS recordfts',(Path(self.manifest['record_search_database']).as_uri()+'?mode=ro',))
        db.execute('PRAGMA query_only=ON');db.execute('PRAGMA cache_size=-8192');db.execute('PRAGMA temp_store=FILE');deadline=time.monotonic()+8
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),10000)
        try:yield db
        finally:db.close();self.assert_current()

    def paper(self,key,*,private=False):
        with self.connect() as db:rows=db.execute('SELECT * FROM papers WHERE id=? OR case_id=? OR canonical_id=? LIMIT 2',(key,key,key)).fetchall()
        if len(rows)!=1:return None
        row=dict(rows[0]);result={'paper_id':row['id'],'case_id':row['case_id'],'title':row['title'],'records':row['n'],
            'source_available':bool(row['source']),'scientific_status':'not_independently_scientifically_accepted'}
        if private:result.update(source_path=row['source_path'],source_sha256=row['source_sha'])
        return result

    def where(self,q=None,host=None,product=None,paper=None,featured=False,gene=None,operation=None):
        parts=[];args=[]
        if featured:parts.append('r.featured=1')
        from .grounding import role_filter
        for name,role in [(host,'host'),(product,'product'),(gene,'modification')]:
            if not name:continue
            match=role_filter(self,name,role)
            if match:
                condition,values=match
                # Only 66 featured records. Keep the featured index in the driving position.
                if featured and condition=='r.host_key=?':condition='+r.host_key=?'
                parts.append(condition);args.extend(values)
            elif role=='host':
                parts.append("(r.host_key=? OR instr(lower(coalesce(r.host,'')||' '||coalesce(r.strain,'')),lower(?))>0)")
                args.extend([name,name])
            else:
                column='product' if role=='product' else 'genes'
                parts.append("instr(lower(r."+column+"),lower(?))>0")
                args.append(name)
        if paper:
            from .ranked import paper_key
            parts.append('r.paper=?');args.append(paper_key(self,paper))
        if operation:parts.append('instr(lower(r.operations),lower(?))>0');args.append(operation)
        if q:
            expression=terms(q)
            if expression:parts.append('r.rowid IN (SELECT rowid FROM '+('recordfts.search' if self.manifest.get('record_search_database') else 'search')+' WHERE search MATCH ?)');args.append(expression)
            else:parts.append('0')
        return (' WHERE '+' AND '.join(parts) if parts else ''),args

    def cards(self,rows):
        items=[]
        for row in rows:
            card=dict(json.loads(row[0]),original_sha256=row[1])
            if self.evidence_summary is not None:
                status=self.evidence_summary['records_with_issues'].get(card['record_id'])
                card['reported_evidence_count']=status['quote_count'] if status else card.get('evidence_count',0)
                card['evidence_status']=status or {'state':'available','codes':[],'messages':[],'quote_count':card['reported_evidence_count']}
            else:card['reported_evidence_count']=None
            items.append(card)
        return items

    def records(self,q=None,paper=None,host=None,product=None,gene=None,operation=None,offset=0,limit=20,featured=False):
        if not 0<=offset<=1000000 or not 1<=limit<=200:raise KnowledgeError('分页参数无效。')
        if q:
            from .retrieval import search
            return search(self,q,search_type='records',include_papers=False,offset=offset,limit=limit,
                paper=paper,host=host,product=product,featured=featured,gene=gene,operation=operation)['records']
        where,args=self.where(q,host,product,paper,featured,gene,operation)
        with self.connect() as db:
            total=db.execute('SELECT count(*) FROM records r'+where,args).fetchone()[0]
            rows=db.execute('SELECT preview,original_sha FROM records r'+where+' ORDER BY r.rid LIMIT ? OFFSET ?',args+[limit,offset]).fetchall()
        items=self.cards(rows)
        result={'items':items,'total':total,'offset':offset,'limit':limit,'has_more':offset+limit<total,
                'search_scope':'extracted_record_fields_and_summary','dataset_id':self.manifest['id']}
        if host or product or gene:
            from .grounding import filter_info,role_reason
            info=filter_info(self,{'host':host,'product':product,'gene':gene})
            info['channels']['records']='ok' if total else 'empty'
            result['search_info']=info
            for card in items:
                card['search_match']=role_reason(card,info['entities']) if info['entities'] else '按指定字段筛选'
        return result

    def papers(self,q=None,host=None,product=None,featured=False,offset=0,limit=30,title_filter=None):
        where,args=self.where(q,host,product,None,featured)
        sub='SELECT DISTINCT r.paper FROM records r'+where
        # Keep papers without records visible in the unfiltered whole-library view.
        condition=(' WHERE p.id IN ('+sub+')') if where else ''
        paper_args=list(args)
        if title_filter:
            term=title_filter.strip().lower()
            condition+=(' AND ' if condition else ' WHERE ')+"instr(lower(coalesce(p.title,'')||' '||p.id||' '||coalesce(p.case_id,'')||' '||coalesce(p.canonical_id,'')),?)>0"
            paper_args.append(term)
        with self.connect() as db:
            total=db.execute('SELECT count(*) FROM papers p'+condition,paper_args).fetchone()[0]
            rows=db.execute('SELECT p.* FROM papers p'+condition+' ORDER BY p.id LIMIT ? OFFSET ?',paper_args+[limit,offset]).fetchall()
            matched={}
            if where and rows:
                values=[row['id'] for row in rows]
                matched=dict(db.execute('SELECT r.paper,count(*) FROM records r'+where+' AND r.paper IN ('+','.join('?' for _ in values)+') GROUP BY r.paper',args+values).fetchall())
        items=[{'paper_id':r['id'],'case_id':r['case_id'],'title':r['title'],'records':matched.get(r['id'],r['n']),
            'all_records':r['n'],'source_available':bool(r['source'])} for r in rows]
        return {'items':items,'total':total,'offset':offset,'has_more':offset+limit<total}

    def overview(self,featured=False):
        counts=self.manifest['counts']
        summary=self.evidence_summary['counts']['featured' if featured else 'all'] if self.evidence_summary else {}
        with self.connect() as db:hosts=json.loads(db.execute('SELECT value FROM meta WHERE key=?',('hosts_featured' if featured else 'hosts',)).fetchone()[0])
        result={'counts':{'papers':counts['featured_papers'] if featured else counts['papers'],'records':counts['featured_records'] if featured else counts['records'],
            'source_papers':counts['source_papers'],'indexed_source_papers':counts.get('indexed_source_papers'),'field_evidence':None,
            'reported_evidence':summary.get('quotes'),'records_with_reported_evidence':summary.get('records_with_quotes'),
            'records_with_evidence_issues':summary.get('records_with_issues'),'entities':counts.get('entities'),'chunks':counts.get('chunks')},
            'evidence_statistics':{'unit':'nonempty_reported_quote_entries','deduplicated':False,'independent_field_validation':False,
                'description':'按记录中的非空原文引句条目计数，保留重复提取，不是逐字段独立核验数量。'},
            'hosts':[{**h,'label':h['name'],'name':h['id']} for h in hosts],'products':[],'operations':[],'field_coverage':[],
            'entity_types':[{'type':key,'count':n} for key,n in self.manifest.get('entity_types',{}).items()],'papers':self.papers(featured=featured,limit=24)['items'],'papers_truncated':True,
            'dataset':{'id':self.manifest['id'],'label':'全量文献与抽取记录','full_library':True},
            'featured':{'papers':counts['featured_papers'],'records':counts['featured_records']},
            'search_scope':'extracted_record_fields_and_summary','vector':False,
            'caveat':'数量是抽取记录规模，不是归一化成功数或独立科学验收数；字段缺失不代表零值。'}

        return audited.overview(self,result,featured) if audited.available(self) else result

    def browse(self,q=None,host=None,product=None,paper=None,featured=False,paper_offset=0,record_offset=0,limit=20,search_type='all'):
        if audited.available(self) and paper and paper.startswith('title:') and not q:
            pages=self.papers(host=host,product=product,featured=featured,offset=paper_offset,limit=20,title_filter=paper[6:])
            return {'papers':pages,'source_hits':[],'records':None,'paper_selector':True}
        if q:
            from .retrieval import search
            return dict(search(self,q,search_type=search_type,paper_offset=paper_offset,offset=record_offset,limit=limit,
                host=host,product=product,featured=featured,paper=paper),overview=self.overview(featured))
        records=(self.records(None,paper,host,product,offset=record_offset,limit=limit,featured=featured)
                 if search_type!='source' else {'items':[],'total':0,'has_more':False,'offset':0,'limit':limit})
        return {'overview':self.overview(featured),'papers':self.papers(None,host,product,featured,paper_offset,20),
            'records':records,'source_hits':[],'search_info':records.get('search_info')}

    def locate(self,identity):
        with self.connect() as db:row=db.execute('SELECT * FROM records WHERE rid=?',(identity,)).fetchone()
        return dict(row) if row else None

    def original(self,identity):
        row=self.locate(identity)
        if row is None:return None
        shard=Path(row['shard'])
        if shard.is_absolute() or '..' in shard.parts or row['size']>8*1024*1024:raise KnowledgeError('来源记录位置无效。')
        with (Path(self.manifest['input_project'])/shard).open('rb') as stream:stream.seek(row['off']);data=json.loads(stream.read(row['size']))
        from .projection import digest
        if data['original']['id']!=identity or digest(data['original'])!=row['original_sha']:raise KnowledgeError('原始记录SHA不匹配。')
        return data

    def decisions(self,data):
        from .projection import mention_id
        original=data['original'];mapping={mention_id(original['id'],d['field_path'],d['role']):d for d in data.get('normalization',{}).get('entities',[])}
        db=sqlite3.connect(Path(self.manifest['decisions']).resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
        try:
            rows=[]
            for identity,old in mapping.items():
                row=db.execute('SELECT payload FROM decisions WHERE id=?',(identity,)).fetchone()
                if row is None:raise KnowledgeError('固定实体决定缺失。')
                decision=json.loads(row[0]);canonical=decision.get('canonical') or {}
                rows.append({**decision,'field_path':old['field_path'],'role':old['role'],'canonical_name':canonical.get('name'),'identity_level':canonical.get('level')})
            return rows
        finally:db.close()
