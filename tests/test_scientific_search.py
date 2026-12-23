"""Isolated regression cases. All inputs are synthetic and offline."""
import sqlite3
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app.library.query_plan import compile_query, QueryError
from app.library.notation import definitions
from app.library.ranked import literal_ok, plans
from app.library.passages import matched_text
from app.library import retrieval
from app.knowledge.contracts import KnowledgeError


def interrupted():
    error=sqlite3.OperationalError('interrupted')
    error.sqlite_errorcode=sqlite3.SQLITE_INTERRUPT
    return error


class QueryContract(unittest.TestCase):
    def test_notation(self):
        plan=compile_query('C16:1 n-7')
        self.assertEqual(len(plan.parts),1)
        self.assertNotIn('*',plan.expression())
        for value in ['C16:1 n-7','16 : 1n−7','C16:1, ω-7','16:1(omega-7)']:
            self.assertTrue(literal_ok(plan.parts[0],value))
            self.assertEqual(matched_text(plan.parts,value)[0],[value])
        for value in ['16:1','16:0 n-7','16:1 n-9','16:1 n-77','116:1n-7','16:1 Δ9']:
            self.assertFalse(literal_ok(plan.parts[0],value))

    def test_position_and_context(self):
        plan=compile_query('delta-9 expression increases desaturase C16:1n-7')
        self.assertEqual([p.kind for p in plan.parts],['delta','word','lipid'])
        self.assertEqual(plan.context,['expression','increases'])
        self.assertTrue(literal_ok(plan.parts[0],'Δ9'))
        self.assertFalse(literal_ok(plan.parts[0],'Δ19'))
        self.assertFalse(literal_ok(plan.parts[0],'n-7'))

    def test_unspecified_position_and_ph(self):
        plan=compile_query('C16:1 pH 7.2')
        self.assertEqual([p.kind for p in plan.parts],['chain','ph'])
        self.assertTrue(literal_ok(plan.parts[0],'16:1n-7'))
        self.assertFalse(literal_ok(plan.parts[0],'C16:11'))
        self.assertTrue(literal_ok(plan.parts[1],'pH=7.2'))
        self.assertFalse(literal_ok(plan.parts[1],'pH 7.22'))

    def test_syntax_as_data(self):
        self.assertEqual(compile_query('ldhA').expression(),'"ldhA"')
        self.assertEqual(compile_query('abcd*').expression(),'"abcd"*')
        self.assertNotIn('*',compile_query('a2*').expression())
        self.assertNotIn(' OR ', compile_query('foo OR (bar*)').expression())
        with self.assertRaises(QueryError):compile_query('"test')
        with self.assertRaises(QueryError):compile_query('!!!')
        with self.assertRaises(QueryError):compile_query('a'*201)

    def test_alias_explanation_requires_same_identity_and_role(self):
        from app.library.grounding import role_reason
        item=dict(role='product',input='ABC',id='compound:1')
        card=dict(identities={'product':dict(reference_id='compound:1',raw_name='Alternate')})
        self.assertIn('Alternate',role_reason(card,[item]))
        self.assertIn('一致',role_reason(card,[dict(item,input='alternate')]))
        self.assertNotIn('Alternate',role_reason(card,[dict(item,id='compound:2')]))
        self.assertNotIn('Alternate',role_reason(card,[dict(item,role='host')]))

    def test_unit_boundary(self):
        part=compile_query('"6.2 mM"').parts[0]
        self.assertTrue(literal_ok(part,'6.2 ± 0.1 mM'))
        self.assertTrue(literal_ok(part,'6.2mM'))
        for text in ['6.2 M','16.2 mM','6.2 mm','6.2 and 10 mM','6.2 mM/h']:
            self.assertFalse(literal_ok(part,text))
        self.assertFalse(part.marker.in_record({'measurements':[dict(value=6.2,unit='g/L'),dict(value=10,unit='mM')]}))
        self.assertTrue(compile_query('0 g/L').parts[0].marker.in_record({'measurements':[dict(value=0,unit='g/L')]}))

    def test_goslin_shorthand_and_geometry_are_not_collapsed(self):
        part=compile_query('FA 16:1(9Z)').parts[0]
        self.assertEqual(part.kind,'positioned')
        self.assertTrue(literal_ok(part,'16:1(9Z)'))
        for negative in ['FA 16:1(9E)','FA 16:1(9)','16:1n-7','16:1(7Z)','16:1 and 18:1(9Z)']:
            self.assertFalse(literal_ok(part,negative))
        poly=compile_query('FA 18:2(9Z,12Z)').parts[0]
        self.assertTrue(literal_ok(poly,'18:2(12Z,9Z)'))
        for bad in ['FA 16:1(22)','FA 16:2(9Z)','FA 16:2(9E,9Z)']:
            with self.assertRaises(QueryError):compile_query(bad)

    def test_same_paper_abbreviations_exclude_bibliography(self):
        from app.library.passages import paper_definitions
        from app.corpus.reader import SourceReader
        parts=compile_query('LLM').parts
        one='large language models (LLM) are used.\nOther sections mention LLM.\n# References\nLate light motion (LLM)'
        two='linear logic model (LLM)'
        def find(text):
            return paper_definitions(text,SourceReader.sections(text.splitlines()),parts)
        self.assertEqual(find(one),['LLM → large language models'])
        self.assertEqual(find(two),['LLM → linear logic model'])
        self.assertIn('多义',find(two+'\n'+one)[0])

    def test_measurements_beyond_preview_keep_their_field(self):
        from app.library.ranked import valid_record
        rows=[dict(parameter='other',value=6.2,unit='g/L') for _ in range(6)]
        rows.append(dict(parameter='matched',value=6.2,unit='mM'))
        library=SimpleNamespace(original=lambda rid:{'original':{'fields':{'measurements':rows}}})
        matches={}
        self.assertTrue(valid_record(library,'x',compile_query('6.2 mM').parts,matches))
        self.assertEqual(matches['x'][0]['field_path'],'measurements[6]')
        self.assertEqual(matches['x'][0]['parameter'],'matched')

    def test_scope_and_short_forms(self):
        self.assertEqual(compile_query('底物:1,3-PDO').role,'substrate')
        self.assertEqual(compile_query('产物：CHEBI:16109').role,'product')
        self.assertEqual(compile_query('10.1186/s12934-015-0342-1').paper,'10.1186/s12934-015-0342-1')
        self.assertEqual(compile_query('大肠杆菌 1,3-PDO').parts[0].forms[-1],'Escherichia coli')
        self.assertEqual(definitions('A test paper describes large language models (LLM).','LLM'),('large language models',))
        self.assertEqual(definitions('No expansion for LLM is provided.','LLM'),())

    def test_no_relaxation_for_quotes(self):
        part=compile_query('"fatty acid"').parts[0]
        self.assertTrue(literal_ok(part,'FATTY acid concentration'))
        self.assertFalse(literal_ok(part,'fatty acids'))
        self.assertEqual(len(list(plans(compile_query('"C16:1 n-7"')))),1)

    def test_overlapping_evidence_windows_do_not_consume_multiple_slots(self):
        from app.library.passages import non_overlapping
        rows=[dict(paper_id=p,start=s,end=e) for p,s,e in
              [('a',2,10),('a',1,6),('b',2,10),('a',10,20)]]
        self.assertEqual(list(non_overlapping(rows)),[rows[0],rows[2],rows[3]])


class SearchContract(unittest.TestCase):
    def setUp(self):
        self.library=SimpleNamespace(manifest={},corpus=None,assert_current=lambda:None)
        self.record={'total':1,'items':[],'limited':False}
        self.papers={'total':1,'items':[]}

    def test_record_timeout(self):
        hit=dict(match_mode='all',chunk_id='fixture')
        with patch.object(retrieval,'record_set',side_effect=interrupted()),patch.object(retrieval,'ranked_sources',return_value=([hit],False)):
            response=retrieval.search(self.library,'glucose')
            self.assertIsNone(response['records']['total'])
            self.assertEqual(response['source_hits'],[hit])
            self.assertTrue(response['search_info']['partial'])

    def test_source_timeout(self):
        with patch.object(retrieval,'record_set',return_value=(self.record,self.papers)),patch.object(retrieval,'ranked_sources',side_effect=interrupted()):
            response=retrieval.search(self.library,'glucose')
            self.assertEqual(response['records']['total'],1)
            self.assertEqual(response['search_info']['channels'],{'records':'ok','source':'timeout'})

    def test_all_timeouts(self):
        with patch.object(retrieval,'record_set',side_effect=interrupted()),patch.object(retrieval,'ranked_sources',side_effect=interrupted()):
            response=retrieval.agent_search(self.library,{'query':'glucose'})
            self.assertEqual(response['hits'],[])
            self.assertTrue(response['search_info']['partial'])
            self.assertEqual(response['search_info']['channels'],{'records':'timeout','source':'timeout'})

    def test_digest_error_cannot_be_masked(self):
        with patch.object(retrieval,'record_set',return_value=(self.record,self.papers)),patch.object(retrieval,'ranked_sources',side_effect=KnowledgeError('hash')):
            with self.assertRaises(KnowledgeError):retrieval.search(self.library,'glucose')

    def test_unrelated_sql_error(self):
        with patch.object(retrieval,'record_set',side_effect=sqlite3.OperationalError('missing schema')):
            with self.assertRaises(sqlite3.OperationalError):retrieval.search(self.library,'glucose')

    def test_invalid_is_not_no_results(self):
        result=retrieval.agent_search(self.library,{'query':'"unclosed'})
        self.assertTrue(result['search_info']['invalid'])
        self.assertEqual(result['hits'],[])

    def test_agent_remarks(self):
        from app.agent import tools
        from app.kb import service
        partial=dict(hits=[],search_info=dict(partial=True,notes=['原文检索超时。']))
        with patch.object(tools,'SessionLocal'),patch.object(service,'search_chunks',return_value=partial):
            msg=tools.kb_search(SimpleNamespace(),'glucose')
            self.assertIn('不能断言',msg)
            self.assertNotIn('没有检索到',msg)
        row=dict(record_id='r1',case_id='P1',paper_id='pid',paper_title='Fixture')
        page=dict(items=[row],limited=True,total=1,has_more=False)
        with patch.object(tools,'SessionLocal'),patch.object(tools,'_cite_card',return_value='E1'),patch.object(service,'list_records',return_value=page):
            msg=tools.kb_find_records(SimpleNamespace(),q='glucose')
            self.assertIn('至少',msg)
            self.assertNotIn('下一页',msg)
            self.assertIn('[E1]',msg)
