"""Small data contracts for the audited edition. No production data or model calls."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from app.knowledge.contracts import KnowledgeError
from app.library import audited
from app.library.store import Library
from app.library.grounding import role_filter
from release_tools import audited_catalog as catalog
from release_tools.edition import profile_for,bind_file,raw_hash
from release_tools.artifacts import validate_pair


class TestOccurrenceRelease(unittest.TestCase):
    def setUp(self):
        self.base=Path(tempfile.mkdtemp(dir=os.environ['DATA_DIR']))
        self.edition=SimpleNamespace(manifest={'occurrence_database':str(self.base/'audited.sqlite'),
                                'term_database':'terms.sqlite','versions':{'entity_release':'release-a'}})

    def test_safe_field_coordinates_survive_transport_without_storage_paths(self):
        from app.library.details import public,field_rows
        rows=public(list(field_rows({'readings':[{'amount':0},{'amount':None}]})))
        self.assertEqual(rows[0]['path'],'readings[0].amount')
        self.assertEqual(rows[1]['path'],'readings[1].amount')
        self.assertEqual(rows[0]['value'],0)
        for name in ('../../private','source/file.txt','file:///test','/etc/fixture','a..b'):
            self.assertNotIn('path',public(dict(rows[0],path=name,label=name)))
        self.assertNotIn('path',public({'path':'data','status':'reported'}))

    def test_old_library_does_not_accept_edition_filters(self):
        self.assertIsNone(audited.material_filter(SimpleNamespace(manifest={}), 'facet:role:example', 'host'))

    def test_strain_and_species_have_separate_predicates(self):
        condition,args=role_filter(self.edition,'facet:strain:material-1','host')
        self.assertIn('facet_members',condition)
        self.assertEqual(args,['strain','material-1'])
        self.assertEqual(role_filter(self.edition,'NCBITaxon:562','host'),('r.host_key=?',['NCBITaxon:562']))

    def test_notation_fallback_does_not_grant_identity_or_drop_quoted_constraints(self):
        from app.library.ranked import plans
        from app.library.query_plan import Plan,Part
        fixed=Part('fixed',('fixed',),'quoted')
        fatty=Part('acidname',('acidname',),'catalogue_literal')
        notation=Part('notation',('notation',),'lipid')
        query=Plan(parts=[fixed,fatty,notation])
        fallback=dict((label,item) for item,label in plans(query))
        self.assertEqual(fallback['all'].parts,[fixed,fatty,notation])
        self.assertEqual(fallback['notation'].parts,[fixed,notation])
        self.assertEqual(fallback['notation'].entities,[])
        self.assertTrue(all(fixed in stage.parts for stage in fallback.values()))
        self.assertFalse(audited.chemical_literal(self.edition,'XYZ'))

    def test_cell_code_with_namespace_is_not_split(self):
        _,args=role_filter(self.edition,'facet:cells:Cellosaurus:Example','host')
        self.assertEqual(args,['cells','Cellosaurus:Example'])

    def test_unknown_group_rejected(self):
        with self.assertRaises(KnowledgeError):
            role_filter(self.edition,"facet:invalid:sample",'host')
        with self.assertRaises(KnowledgeError):
            role_filter(self.edition,'facet:strain:','host')

    def test_bound_filter_is_not_dynamic_sql(self):
        needle="beta' OR 1=1 --"
        pred,args=role_filter(self.edition,'facet:role:'+needle,'host')
        self.assertNotIn(needle,pred)
        self.assertEqual(args,['role',needle])

    def test_product_filter_uses_published_display_value(self):
        value='product:'+'a'*24
        self.assertEqual(role_filter(self.edition,value,'product'),('r.product_key=?',[value]))

    def test_cell_source_species_is_not_a_whole_organism(self):
        h={'raw':'original','display':'Line A','species':'','cell_line':'Line A','cell_ref':'Cellosaurus:X'}
        self.assertEqual(catalog.host_fields(h),('Line A','Cellosaurus:X'))
        h.update(species='123',cell_ref='',display='Species strain')
        self.assertEqual(catalog.host_fields(h),('Species strain','NCBITaxon:123'))

    def test_scoped_name_cannot_be_promoted(self):
        raw={'original':{'id':'row','paper_id':'paper','fields':{'biological_context':{'host':{'organism':'name'}}}},
             'normalization':{'entities':[{'field_path':'biological_context.host.organism','role':'host'}]}}
        from app.library.projection import mention_id
        mid=mention_id('row','biological_context.host.organism','host')
        entry=dict(role='host',mid=mid,relation='source_taxon',label='example',level='species',ref='example:id')
        host=dict(raw='name',category='细胞系统',axis='细胞系',species='',species_name='',display='line',
                  cell_line='line',cell_ref='line:id',material='',role_hint='原记录对象',cell_origin='123',has_production_metric=1)
        card,key=catalog.project_card(raw,'paper',[entry],host)
        self.assertEqual(key,'line:id')
        self.assertEqual(card['host_context']['cell_origin'],'123')
        self.assertIsNone(card['identities']['host']['reference_id'])
        self.assertEqual(card['identities']['host']['search_ref'],'example:id')
        self.assertEqual(card['identities']['host']['raw_name'],'name')

    def test_title_search_filters_all_papers_before_paging(self):
        path=self.base/'library.sqlite'
        with closing(sqlite3.connect(path)) as con:
            con.execute('create table papers(id,case_id,title,source,n,canonical_id)')
            con.executemany('insert into papers values(?,?,?,?,?,?)',[(str(i),'P'+str(i),'Paper '+str(i),1,2,'doi/'+str(i)) for i in range(100)])
            con.commit()
        lib=object.__new__(Library)
        lib.manifest={'occurrence_database':'fixture'}
        lib.connect=lambda: closing(sqlite3.connect(path))
        from contextlib import contextmanager
        @contextmanager
        def connect():
            with closing(sqlite3.connect(path)) as db:
                db.row_factory=sqlite3.Row
                yield db
        lib.connect=connect
        result=lib.browse(paper='title:paper 99')
        self.assertEqual(result['papers']['items'][0]['case_id'],'P99')
        self.assertEqual(lib.browse(paper="title:' or 1=1")['papers']['total'],0)
        self.assertEqual(lib.browse(paper='title:doi/58')['papers']['total'],1)

    def test_binding_rejects_another_source_with_the_same_counts(self):
        quality={'release_id':'baseline','papers':10,'records':20}
        pointer={'state':'accepted_effective_knowledge_graph','schema':'qualified_knowledge_graph_v4',
                 'quality_extension':quality,'papers':10,'records':20}
        parent={'base_quality_descriptor':quality,'release_id':'release-a','audit':'one','version':'V7.8'}
        browse={'versions':{'entity_release':'release-a','quality_release':'baseline'},
                'edition':'V7.8','occurrence_database':'offline','occurrence_sha256':'two'}
        with self.assertRaises(ValueError):
            validate_pair(pointer,parent,quality,{'pins':{'quality_release':'baseline'}},browse)
        browse['occurrence_sha256']='one'
        validate_pair(pointer,parent,quality,{'pins':{'quality_release':'baseline'}},browse)

    def test_source_projection_cannot_rebind(self):
        path=self.base/'index.sqlite'
        # This assertion exercises sealing, independently of full-library disk capacity.
        with closing(sqlite3.connect(path)) as db:
            db.execute('create table meta(key text primary key,value text)')
            db.executemany('insert into meta values(?,?)',[('stage','unpublished'),('audit_sha256','original')])
            db.commit()
        with self.assertRaises(ValueError):bind_file(path,'database','view','candidate','different')
        bind_file(path,'database','view','candidate','original')
        before=path.read_bytes()
        with self.assertRaises(ValueError):bind_file(path,'database','other','candidate','original')
        self.assertEqual(path.read_bytes(),before)

    def test_full_build_enforces_its_disk_reserve(self):
        from release_tools.library_build import guard
        with closing(sqlite3.connect(':memory:')) as db:
            with patch('release_tools.library_build.shutil.disk_usage',return_value=SimpleNamespace(free=1024)):
                with self.assertRaises(RuntimeError):
                    guard(db,self.base)

    def test_repin_changes_only_version_fields(self):
        data={'pins':{'entity_release':'before','pointer_sha256':'parent','quality_release':'q'},'corpus':{'version':'p'}}
        b=profile_for(json.dumps(data).encode(),b'published','after')
        new=json.loads(b)
        self.assertEqual(new['corpus'],data['corpus'])
        self.assertEqual(new['pins']['pointer_sha256'],raw_hash(b'published'))
        self.assertEqual(new['pins']['quality_release'],'q')
        self.assertEqual(profile_for(b,b'published','after'),b)

    def test_local_id_resolves_to_one_occurrence(self):
        path=Path(self.edition.manifest['occurrence_database'])
        with closing(sqlite3.connect(path)) as db:
            db.execute('create table node(seq,mid,raw,word,relation,r,kind)')
            db.execute('create table type_label(seq,kind)')
            db.executemany('insert into node values(?,?,?,?,?,?,?)', [
                (i,'mention:'+str(i)*32,'Sample','sample','local',i,'Material') for i in (1,2)])
            db.commit()
        rows=audited.local_entities(self.edition,'Sample',None,10)
        self.assertEqual(len(rows),2)
        self.assertEqual(audited.local_entities(self.edition,'local:'+'1'*32,None,10),rows[:1])
        self.assertEqual(audited.local_entities(self.edition,'Sample','Protein',10),[])


if __name__=='__main__':
    unittest.main()
