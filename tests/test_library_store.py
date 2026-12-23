"""Small independent fixtures exercise full-library boundaries, including no-mention rows."""
import json,os,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from app.library.projection import digest
from app.library.store import Library,file_sha
from app.knowledge.contracts import KnowledgeError


class FullLibraryTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']));f=self.root
        raw={'original':{'id':'r1','paper_id':'p1','case_id':'P1','fields':{'biological_context':{'host':{'organism':'E. coli'}},
            'measurements':[{'parameter':'yield','value':0,'unit':'g/g'}],'evidence_spans':[{'quote':'reported zero yield','claim':'fixture'}]}},'normalization':{'entities':[]}}
        self.raw=raw;data=(json.dumps(raw)+'\n').encode();(f/'shard.jsonl').write_bytes(data)
        db=sqlite3.connect(f/'library.sqlite');db.executescript('''CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE papers(id TEXT PRIMARY KEY,case_id TEXT,title TEXT,source INTEGER,n INTEGER,source_path TEXT,source_sha TEXT,canonical_id TEXT);
CREATE TABLE records(rid TEXT PRIMARY KEY,paper TEXT,case_id TEXT,host TEXT,host_key TEXT,product TEXT,strain TEXT,genes TEXT,operations TEXT,preview TEXT,shard TEXT,off INTEGER,size INTEGER,original_sha TEXT,featured INTEGER);
CREATE VIRTUAL TABLE search USING fts5(body,content='');''')
        db.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?,?)',('p1','P1','Fixture glucose paper',1,2,None,None,None));db.execute('INSERT INTO papers VALUES(?,?,?,?,?,?,?,?)',('p2','P2','No extracted records',0,0,None,None,None))
        self.card={'record_id':'r1','paper_id':'p1','case_id':'P1','paper_title':'Fixture glucose paper','host':'Escherichia coli','identities':{},'known_count':3,'leaf_count':4,'review_status':'not_independently_scientifically_accepted'}
        for identity,host,key,feature in [('r1','Escherichia coli','taxon:562',1),('r2',None,'raw:unknown',0)]:
            card=dict(self.card,record_id=identity,host=host);cursor=db.execute('INSERT INTO records VALUES('+','.join('?' for _ in range(15))+')',(identity,'p1','P1',host,key,None,None,'ldhA','knockout',json.dumps(card),'shard.jsonl',0,len(data),digest(raw['original']),feature));db.execute('INSERT INTO search(rowid,body) VALUES(?,?)',(cursor.lastrowid,'glucose ldhA '+identity))
        for key in ['hosts','hosts_featured']:db.execute('INSERT INTO meta VALUES(?,?)',(key,json.dumps([{'id':'taxon:562','name':'Escherichia coli','records':1}])))
        db.commit();db.close()
        for name,sql in [('entity.sqlite','CREATE TABLE names(id TEXT,name TEXT,search_name TEXT,kind TEXT,level TEXT,authority TEXT);CREATE TABLE links(entity TEXT,record TEXT,role TEXT,path TEXT);'),('terms.sqlite','CREATE TABLE terms(id TEXT,record_id TEXT,paper TEXT,role TEXT,kind TEXT,search_key TEXT,entity TEXT);')]:
            db=sqlite3.connect(f/name);db.executescript(sql);db.commit();db.close()
        db=sqlite3.connect(f/'decisions.sqlite');db.execute('CREATE TABLE decisions(id TEXT PRIMARY KEY,payload TEXT)');db.commit();db.close()
        manifest={'schema':'metabolic_library_v1','id':'demo_full_fixture','sample_only':False,'database':str(f/'library.sqlite'),'sha256':file_sha(f/'library.sqlite'),
            'entity_database':str(f/'entity.sqlite'),'entity_sha256':file_sha(f/'entity.sqlite'),'term_database':str(f/'terms.sqlite'),'term_sha256':file_sha(f/'terms.sqlite'),
            'input_project':str(f),'decisions':str(f/'decisions.sqlite'),'counts':{'papers':2,'records':2,'source_papers':1,'featured_papers':1,'featured_records':1}}
        self.path=f/'manifest.json';self.path.write_text(json.dumps(manifest));self.library=Library(self.path)

    def test_all_records_and_no_mention_record_remain_visible(self):
        result=self.library.records();self.assertEqual(result['total'],2);self.assertEqual({c['record_id'] for c in result['items']},{'r1','r2'})
        self.assertEqual(self.library.papers()['total'],2)

    def test_host_filter_supports_case_insensitive_partial_names(self):
        self.assertEqual(self.library.records(host='eSCHERICHIA')['total'],1)

    def test_private_relative_windows_and_array_source_locations_are_removed(self):
        from app.library.details import public
        value={'source':{'doi':'10.1/example','title':'Fixture','files':['raw/private.jsonl']},
               'source_paths':['relative/file.md'],'source_path':r'C:\private\sample.md','field_path':'measurements[0].value','value':0}
        result=public(value)
        self.assertEqual(result,{'source':{'doi':'10.1/example','title':'Fixture'},'field_path':'measurements[0].value','value':0})

    def test_featured_and_pagination_do_not_drop_or_duplicate(self):
        self.assertEqual(self.library.records(featured=True)['total'],1)
        self.assertEqual(self.library.papers(featured=True)['items'][0]['records'],1)
        self.assertEqual(self.library.papers(featured=True)['items'][0]['all_records'],2)
        first=self.library.records(limit=1);second=self.library.records(limit=1,offset=1)
        self.assertNotEqual(first['items'][0]['record_id'],second['items'][0]['record_id'])

    def test_full_summary_search_filters_and_parameter_boundaries(self):
        self.assertEqual(self.library.records(q='glucose')['total'],2)
        self.assertEqual(self.library.records(host='taxon:562')['total'],1)
        self.assertEqual(self.library.records(q='never_seen_marker')['total'],0)
        self.assertEqual(self.library.records(host="' OR 1=1 --")['total'],0)
        with self.assertRaises(KnowledgeError):self.library.records(limit=1000)

    def test_original_hash_zero_and_private_source_paths(self):
        from app.library.details import record,public
        row=record(self.library,None,'r1');self.assertEqual(row['fields']['measurements'][0]['value'],0)
        self.assertEqual(row['review_status'],'not_independently_scientifically_accepted')
        self.assertEqual(public({'source_path':'/data/private/source','field_path':'biological_context.host','unit':'g/L'}),{'field_path':'biological_context.host','unit':'g/L'})
        (self.root/'shard.jsonl').write_text('invalid')
        with self.assertRaises((KnowledgeError,ValueError)):self.library.original('r1')

    def test_index_mutation_is_not_silently_read(self):
        db=sqlite3.connect(self.root/'library.sqlite');db.execute("UPDATE records SET host='tampered' WHERE rid='r1'");db.commit();db.close()
        with self.assertRaises(KnowledgeError):self.library.records()

    def test_contentless_source_index_returns_only_original_text_positions(self):
        from app.library.search import sources
        from app.corpus.reader import SourceReader
        path=self.root/'source.sqlite';db=sqlite3.connect(path);db.executescript("CREATE TABLE chunks(id INTEGER PRIMARY KEY,paper TEXT,start INTEGER,end INTEGER,line_start INTEGER,line_end INTEGER);CREATE VIRTUAL TABLE search USING fts5(body,content='');")
        text='Glucose culture fixture.\nReferences\n'
        db.execute('INSERT INTO chunks VALUES(1,?,?,?,?,?)',('p1',0,23,1,1));db.execute('INSERT INTO search(rowid,body) VALUES(1,?)',(text[:23],));db.commit();db.close()
        self.library.manifest['source_database']=str(path)
        metadata={'paper_id':'p1','case_id':'P1','title':'Fixture','source_sha256':'a'*64}
        corpus=SimpleNamespace(catalog=SimpleNamespace(resolve=lambda key:metadata),reader=SimpleNamespace(source=lambda paper:text,sections=SourceReader.sections))
        result=sources(self.library,corpus,'glucose');self.assertEqual(len(result),1)
        self.assertEqual(result[0]['text'],text[:23]);self.assertEqual(result[0]['chunk_type'],'source_passage')
        self.assertFalse(result[0]['generated_hint']);self.assertEqual(sources(self.library,corpus,'absent'),[])
        self.assertEqual(sources(self.library,corpus,'glucose',host='never seen host'),[])
        self.assertEqual(len(sources(self.library,corpus,'glucose',host='taxon:562',featured=True)),1)

    def test_explicit_no_knowledge_scope_does_not_fetch_an_active_release(self):
        from app.knowledge.releases.selection import release_scope,selected_release
        with patch('app.config.get_settings',return_value=SimpleNamespace(knowledge_release_mode='registry')),patch('app.knowledge.releases.selection.fetch_active') as fetch:
            with release_scope(None):self.assertIsNone(selected_release())
            fetch.assert_not_called()

    def test_full_source_worker_does_not_require_account_database(self):
        from app.knowledge.service import KnowledgeService
        settings=SimpleNamespace(knowledge_api_url='',knowledge_catalog_manifest=self.path,knowledge_bundle_manifest=None,neo4j_pinned_release=False)
        with patch('app.config.get_settings',return_value=settings),patch.object(KnowledgeService,'current_pins',return_value=SimpleNamespace()),patch.dict('sys.modules',{'app.db':None}):
            service=KnowledgeService();self.assertIsNone(service.admission)
