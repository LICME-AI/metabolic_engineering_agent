import unittest
import os,json,tempfile
from pathlib import Path
from app.library.projection import project,mention_id,digest


class ProjectionTests(unittest.TestCase):
    def test_long_build_sql_is_interrupted_by_deadline(self):
        import sqlite3
        from release_tools.library_build import guard
        root=Path(os.environ['DATA_DIR']);db=sqlite3.connect(':memory:')
        guard(db,root,seconds=.005,minimum_free=0)
        with self.assertRaises(sqlite3.OperationalError):
            db.execute('WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<1000000) SELECT sum(x) FROM n').fetchone()
        db.close()

    def test_normalization_detail_exposes_the_published_canonical_identifier(self):
        from types import SimpleNamespace
        from app.library.details import record
        card={'record_id':'r','paper_id':'p','case_id':'P1','paper_title':'Fixture'}
        library=SimpleNamespace(locate=lambda key:{'preview':json.dumps(card),'original_sha':'a'*64},
            original=lambda key:{'original':{'fields':{}}},paper=lambda key:{'source_available':False},
            decisions=lambda data:[{'canonical_id':'chebi:123','canonical_name':'Fixture','status':'resolved_reference'}])
        self.assertEqual(record(library,None,'r')['normalization'][0]['reference_id'],'chebi:123')

    def test_agent_can_request_next_record_page_with_same_filters(self):
        from app.agent import tools
        from unittest.mock import MagicMock,patch
        cards=[{'record_id':'r'+str(i),'case_id':'P1','paper_title':'Fixture'} for i in range(24)]
        def page(db,**kwargs):
            offset=kwargs.get('offset',0);return {'total':24,'items':cards[offset:offset+kwargs['limit']]}
        with patch.object(tools,'SessionLocal',return_value=MagicMock()),patch('app.kb.service.list_records',side_effect=page) as query,patch.object(tools,'_cite_card',return_value='E1'):
            first=tools.kb_find_records(MagicMock(),host='coli',offset=0,limit=12)
            second=tools.kb_find_records(MagicMock(),host='coli',offset=12,limit=12)
        self.assertIn('r0 ·',first);self.assertNotIn('r0 ·',second);self.assertIn('r23 ·',second)
        self.assertEqual(query.call_args.kwargs['host'],'coli');self.assertEqual(query.call_args.kwargs['offset'],12)

    def test_unaggregated_full_library_statistics_are_not_called_absent(self):
        from app.agent import tools
        from unittest.mock import MagicMock,patch
        overview={'dataset':{'full_library':True},'counts':{'papers':46174,'records':816767},'products':[],'operations':[],'field_coverage':[]}
        with patch.object(tools,'SessionLocal',return_value=MagicMock()),patch('app.kb.service.overview',return_value=overview),patch.object(tools,'cite',return_value='E1'):
            text=tools.kb_overview(MagicMock())
        for line in text.splitlines():
            if line.startswith(('按目标产物分','按改造操作分','各类信息的提取覆盖率')):self.assertIn('未汇总',line)

    def test_structured_gene_filter_includes_modifications_beyond_preview(self):
        from app.library.projection import full_filter_texts
        row={'original':{'fields':{'genetic_modifications':[{'gene_name':'gene'+str(n),'operation':'edit'+str(n)} for n in range(12)]}}}
        genes,operations=full_filter_texts(row)
        self.assertIn('gene11',genes);self.assertIn('edit11',operations)

    def test_source_window_recomputes_hash_lines_identity_and_padding(self):
        import hashlib
        from types import SimpleNamespace
        from app.library.details import source
        text='First line\nSecond line\nThird line\n'
        paper={'paper_id':'p','case_id':'P1','title':'Fixture','source_sha256':'a'*64}
        corpus=SimpleNamespace(catalog=SimpleNamespace(resolve=lambda key:paper),reader=SimpleNamespace(source=lambda p:text))
        result=source(corpus,'p',start=12,end=18,pad=2)
        self.assertEqual((result['start'],result['end']),(10,20));self.assertEqual(result['text'],text[10:20])
        self.assertEqual(result['chunk_hash'],hashlib.sha256(text[10:20].encode()).hexdigest())
        self.assertEqual(result['line_end'],text.count('\n',0,19)+1)

    def test_real_citation_seam_resolves_explicit_null_schema(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import MagicMock,patch
        from app.agent import tools
        from app.knowledge.releases.selection import release_scope
        ctx=SimpleNamespace(conversation_id='fixture-cite',user_id='u',run_id='r',lock=threading.RLock(),citations_new=[])
        db=MagicMock();db.scalar.side_effect=[None,0];session=MagicMock();session.__enter__.return_value=db
        with release_scope(None),patch.object(tools,'SessionLocal',return_value=session),patch('app.kb.dataset.current_schema',return_value='demo_fixture'),patch('app.knowledge.client.remote_enabled',return_value=False):
            tag=tools.cite(ctx,'record','record1',extra={'kb_schema':None})
        self.assertEqual(tag,'E1');self.assertEqual(db.add.call_args.args[0].extra['kb_schema'],'demo_fixture')

    def test_agent_saved_evidence_uses_original_snapshot_and_release_offline(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import MagicMock,patch
        from app.agent import tools
        from app.knowledge.releases.selection import release_scope
        ctx=SimpleNamespace(conversation_id='fixture-saved',user_id='u',run_id='r',project_id='',lock=threading.RLock(),citations_new=[],library_full=True)
        original='kbr_'+'a'*64;current=SimpleNamespace(release_id='kbr_'+'b'*64)
        snap={'record_id':'r1','case_id':'P1','host':'old-host','paper_title':'Frozen','_knowledge_release_id':original,'_kb_schema':'demo_old'}
        item=SimpleNamespace(id='saved1',kind='record',ref_id='r1',snapshot=snap,note='')
        db=MagicMock();db.scalars.return_value=[item];db.scalar.side_effect=[None,0];session=MagicMock();session.__enter__.return_value=db
        with release_scope(current),patch.object(tools,'SessionLocal',return_value=session),patch('app.kb.service.get_record',side_effect=AssertionError('offline')):
            text=tools.evidence_list(ctx)
        self.assertIn('old-host',text);citation=db.add.call_args.args[0]
        self.assertEqual(citation.extra['knowledge_snapshot']['release_id'],original)
        self.assertEqual(citation.extra['knowledge_snapshot']['record']['host'],'old-host')

    def test_complete_detail_does_not_inherit_preview_measurement_truncation(self):
        from types import SimpleNamespace
        from app.library.details import record
        values=[{'parameter':'titer','value':n,'unit':'g/L'} for n in range(7)]
        data={'original':{'fields':{'measurements':values,'genetic_modifications':[],
            'biological_context':{'culture_conditions':{'temperature':0}},'comparisons':{'control':False}}}}
        preview={'record_id':'r','paper_id':'p','case_id':'P1','paper_title':'Fixture','measurements':values[:5],'leaf_count':10}
        library=SimpleNamespace(locate=lambda key:{'preview':json.dumps(preview),'original_sha':'a'*64},original=lambda key:data,decisions=lambda data:[],paper=lambda key:{'source_available':False})
        result=record(library,None,'r')
        self.assertEqual(len(result['measurements']),7)
        self.assertEqual(result['conditions']['temperature'],0)
        self.assertIs(result['control']['control'],False)

    def test_agent_reads_reported_fields_without_promoting_them_to_supported(self):
        from app.agent import tools
        from unittest.mock import MagicMock,patch
        rec={'record_id':'r1','case_id':'P1','source_kind':'frozen_extraction_record','fields':{},
            'rows':[{'path':'measurements[0].value','value':7.1,'status':'reported'},
                    {'path':'measurements[0].unit','value':'g/L','status':'reported'},
                    {'path':'measurements[1].value','value':0,'status':'reported'}]}
        with patch.object(tools,'SessionLocal',return_value=MagicMock()),patch('app.kb.service.get_record',return_value=rec),patch.object(tools,'_cite_card',return_value='E1'):
            result=tools.kb_get_record(MagicMock(), 'r1')
        self.assertIn('7.1',result);self.assertIn('g/L',result);self.assertIn('= 0',result)
        self.assertIn('尚未逐字段核验',result)

    def test_full_detail_citation_has_a_different_identity_from_preview(self):
        from app.agent import tools
        from types import SimpleNamespace
        from unittest.mock import patch
        ctx=SimpleNamespace(library_full=True);card={'record_id':'r1'}
        with patch.object(tools,'cite',return_value='E1') as cite:
            tools._cite_card(ctx,card);first=cite.call_args.args[2]
            tools._cite_card(ctx,dict(card,fields={'measurement':0}));second=cite.call_args.args[2]
        self.assertNotEqual(first,second)

    def test_identity_terms_bind_to_requested_version_and_reject_mixed_version(self):
        import sqlite3,sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from release_tools.library_terms import build_terms
        from release_tools.artifacts import catalog_artifacts,file_hash
        root=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']));(root/'data').mkdir()
        db=sqlite3.connect(root/'data/mentions.sqlite');db.execute('CREATE TABLE mentions(id TEXT,record_id TEXT,paper TEXT,role TEXT,kind TEXT,raw_name TEXT)');db.execute('INSERT INTO mentions VALUES(?,?,?,?,?,?)',('m1','r1','p1','product','chemical','Raw product'));db.commit();db.close()
        db=sqlite3.connect(root/'decisions.sqlite');db.execute('CREATE TABLE decisions(id TEXT PRIMARY KEY,canonical_id TEXT)');db.execute('INSERT INTO decisions VALUES(?,?)',('m1','new:identity'));db.commit();db.close()
        (root/'entity.json').write_text('{}');(root/'entity-config.json').write_text(json.dumps({'task_root':str(root)}));pointer=root/'pointer.json';pointer.write_text(json.dumps({'entity_extension':{'release_id':'new-entity-version','manifest_path':str(root/'entity.json'),'config_path':str(root/'entity-config.json')}}))
        term=root/'terms.sqlite'
        from unittest.mock import patch
        with patch('release_tools.library_terms.shutil.disk_usage',return_value=type('Capacity',(),{'free':1000*2**30})()):
            self.assertEqual(build_terms(pointer,term,'new-input-identity'),1)
        with sqlite3.connect(term.as_uri()+'?mode=ro',uri=True) as db:
            self.assertEqual(db.execute('SELECT entity FROM terms').fetchone()[0],'new:identity')
            self.assertEqual(dict(db.execute('SELECT key,value FROM meta'))['entity_release'],'new-entity-version')
        manifest={'schema':'metabolic_library_v1','database':str(root/'data/mentions.sqlite'),'sha256':file_hash(root/'data/mentions.sqlite'),
            'term_database':str(term),'term_sha256':file_hash(term),'input_identity':'new-input-identity','versions':{'entity_release':'new-entity-version'}}
        manifest.update(database=str(term),sha256=file_hash(term),complete=True,record_canary={'query':'fixture','record_id':'r1','paper_id':'p1'},source_canary={'query':'fixture','paper_id':'p1'})
        for key in ['entity_database','source_database','record_search_database']:
            manifest[key]=str(term);manifest[key.replace('database','sha256')]=file_hash(term)
        path=root/'manifest.json';path.write_text(json.dumps(manifest));catalog_artifacts(path)
        partial=dict(manifest);partial.pop('record_search_database');path.write_text(json.dumps(partial))
        with self.assertRaisesRegex(ValueError,'complete index inventory'):catalog_artifacts(path)

        manifest['versions']['entity_release']='old-entity-version';path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError,'another accepted version'):catalog_artifacts(path)

    def test_connection_reuse_does_not_cache_admission_data(self):
        import sys
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
        from release_tools.readonly_cache import Connections
        from unittest.mock import Mock
        state={'accepted':True};graph=Mock();graph.query.side_effect=lambda:dict(state)
        factory=Mock(return_value=graph);cache=Connections(factory)
        first=cache({},'/private','read');self.assertTrue(first.query()['accepted']);first.close()
        state['accepted']=False;second=cache({},'/private','read');self.assertFalse(second.query()['accepted'])
        factory.assert_called_once();graph.close.assert_not_called();cache.close();graph.close.assert_called_once()

    def test_streaming_skips_large_non_target_arrays_and_reads_unicode_values(self):
        from app.library.streaming import array_items
        root=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']));path=root/'manifest.json'
        rows=[{'title':'α酵母','n':0},{'title':'quote \\" escape','n':False}]
        path.write_text(json.dumps({'large':list(range(60000)),'papers':rows,'tail':{}},ensure_ascii=False))
        self.assertEqual(list(array_items(path,'papers')),rows)
    def test_identity_overlay_is_separate_from_original_and_zero_is_known(self):
        original={'id':'r1','paper_id':'p1','case_id':'P1','fields':{'biological_context':{'host':{'organism':'E. coli'}},
            'measurements':[{'parameter':'yield','value':0,'unit':'g/g'}]}}
        row={'original':original,'normalization':{'entities':[{'field_path':'biological_context.host.organism','role':'host'}]}}
        before=digest(original);identity=mention_id('r1','biological_context.host.organism','host')
        card,text=project(row,{identity:{'canonical_id':'taxon:562','status':'resolved_reference','canonical':{'name':'Escherichia coli','level':'species'}}},'Fixture')
        self.assertEqual(card['host'],'Escherichia coli');self.assertEqual(card['identities']['host']['raw_name'],'E. coli')
        self.assertEqual(card['measurements'][0]['value'],0);self.assertEqual(digest(original),before)
        self.assertEqual(card['review_status'],'not_independently_scientifically_accepted')

    def test_unresolved_identity_is_not_dropped_or_promoted(self):
        row={'original':{'id':'r','paper_id':'p','fields':{'biological_context':{'target_product':{'compound_name':'reported mixture'}}}},'normalization':{'entities':[]}}
        card,_=project(row,{},'Fixture');self.assertEqual(card['product'],'reported mixture')
        self.assertEqual(card['identities']['product']['status'],'not_indexed')
