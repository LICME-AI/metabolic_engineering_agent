"""The published source reader with on-disk metadata instead of a full JSON tree."""
import hashlib,json
from pathlib import Path
from ..corpus.scope import CorpusError
from ..corpus.reader import SourceReader
from .store import file_sha


class Scope:
    def __init__(self,library,profile,pointer):
        self.library=library;self.path=Path(profile);raw=self.path.read_bytes();self.data=json.loads(raw)
        self.pins=self.data['pins'];self.corpus=self.data['corpus'];self.pointer_snapshot=Path(pointer)
        self.pointer_path=self.pointer_snapshot;self.fingerprint=hashlib.sha256(raw).hexdigest()
        if self.fingerprint!=library.manifest['corpus_profile_sha256']:raise CorpusError('全量索引与原文版本不匹配。')
        self.stamps={str(p):self.stamp(p) for p in [self.path,self.corpus['manifest'],self.pins['quality_config'],self.pins['quality_baseline']]}
        self.assert_current()

    @staticmethod
    def stamp(path):
        s=Path(path).stat();return s.st_size,s.st_mtime_ns

    @staticmethod
    def absolute(path):
        p=Path(path)
        if not p.is_absolute() or not p.is_file():raise CorpusError('固定原文资源缺失。')

    def assert_current(self):
        self.library.assert_current()
        if any(self.stamp(path)!=stamp for path,stamp in self.stamps.items()):raise CorpusError('固定原文资源发生变化。')
        if file_sha(self.pointer_path)!=self.pins['pointer_sha256']:raise CorpusError('固定图谱指针SHA不匹配。')
        pointer=json.loads(self.pointer_path.read_bytes())
        if pointer['entity_extension']['release_id']!=self.pins['entity_release'] or pointer['quality_extension']['release_id']!=self.pins['quality_release']:raise CorpusError('固定图谱与原文版本不同。')

    def versions(self):return {k:self.pins[k] for k in ['entity_release','quality_release']}|{'corpus_version':self.corpus['version'],'profile_fingerprint':self.fingerprint}


class CountOnly:
    def __init__(self,count):self.count=count
    def __len__(self):return self.count


class Catalog:
    def __init__(self,library,scope):self.library=library;self.scope=scope;self.papers=CountOnly(library.manifest['counts']['source_papers'])
    @staticmethod
    def summary(paper):return {key:paper[key] for key in ['paper_id','case_id','title']}
    def resolve(self,identifier):
        row=self.library.paper(identifier,private=True)
        if row is None or not row['source_available']:raise CorpusError('论文不在当前正式原文覆盖范围。')
        return row
    def find(self,query,limit=5,offset=0):
        if not isinstance(query,str) or not 1<=len(query.strip())<=200 or not 1<=limit<=10 or not 0<=offset<=500:raise CorpusError('论文发现参数无效。')
        terms=query.casefold().split()
        if len(terms)>12:raise CorpusError('请缩短标题检索词。')
        predicates=['source=1'];params=[]
        for term in terms:predicates.append("instr(lower(title||' '||id||' '||coalesce(case_id,'')),?)>0");params.append(term)
        where=' WHERE '+' AND '.join(predicates)
        with self.library.connect() as db:
            exact=db.execute('SELECT * FROM papers WHERE source=1 AND (lower(id)=? OR lower(case_id)=? OR lower(canonical_id)=?)',(query.casefold(),)*3).fetchall()
            if exact:rows=exact[offset:offset+limit];total=len(exact)
            else:
                total=db.execute('SELECT count(*) FROM papers'+where,params).fetchone()[0]
                rows=db.execute('SELECT * FROM papers'+where+' ORDER BY id LIMIT ? OFFSET ?',params+[limit,offset]).fetchall()
        return {'versions':self.scope.versions(),'papers':[{'paper_id':r['id'],'case_id':r['case_id'],'title':r['title']} for r in rows],
            'matched_metadata_count':total,'eligible_paper_count':len(self.papers),'offset':offset,'has_more':offset+limit<total,
            'scope':'published_paper_metadata_only','used':{'vector':False,'full_text':False}}


class Corpus:
    def __init__(self,library,profile,pointer):
        self.scope=Scope(library,profile,pointer);self.catalog=Catalog(library,self.scope);self.reader=SourceReader(self.catalog)
    def find(self,*args,**kwargs):return self.catalog.find(*args,**kwargs)
    def read(self,*args,**kwargs):return self.reader.read(*args,**kwargs)
