"""Reported fields and accepted identity overlays; neither implies scientific truth."""
import hashlib
import json
from collections import Counter


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def mention_id(record,path,role):return 'mention:'+digest([record,path,role])[:32]


def full_filter_texts(row):
    changes=(row['original'].get('fields') or {}).get('genetic_modifications') or []
    genes=' '.join(str(m.get('gene_name') or '') for m in changes if isinstance(m,dict))
    operations=' '.join(str(m.get('operation') or '') for m in changes if isinstance(m,dict))
    return genes,operations


def known(value):
    if isinstance(value,dict):return any(known(v) for v in value.values())
    if isinstance(value,list):return any(known(v) for v in value)
    return value is not None and value!=''


def leaves(value):
    if isinstance(value,dict):
        for v in value.values():yield from leaves(v)
    elif isinstance(value,list):
        for v in value:yield from leaves(v)
    else:yield value


def assessment(row,decisions,path,raw):
    old=next((d for d in row.get('normalization',{}).get('entities',[]) if d.get('field_path')==path),None)
    decision=decisions.get(mention_id(row['original']['id'],path,old['role'])) if old else None
    if decision is None:return {'raw_name':raw,'canonical_name':None,'reference_id':None,'status':'not_indexed','identity_level':None}
    canonical=decision.get('canonical') or {}
    return {'raw_name':raw,'canonical_name':canonical.get('name'),'reference_id':decision.get('canonical_id'),
        'status':decision['status'],'identity_level':canonical.get('level')}


def project(row,decisions,title):
    from .evidence import extracted_evidence
    original=row['original'];fields=original.get('fields') or {};context=fields.get('biological_context') or {}
    host=context.get('host') or {};product=context.get('target_product') or {}
    identities={key:assessment(row,decisions,path,raw) for key,path,raw in [
        ('host','biological_context.host.organism',host.get('organism')),
        ('strain','biological_context.host.strain',host.get('strain')),
        ('product','biological_context.target_product',product.get('compound_name'))]}
    def label(key):return identities[key]['canonical_name'] or identities[key]['raw_name']
    modifications=[{'gene':m.get('gene_name'),'operation':m.get('operation')} for m in fields.get('genetic_modifications') or [] if isinstance(m,dict)]
    measurements=[{key:m.get(key) for key in ['parameter','value','unit','time_point']} for m in fields.get('measurements') or [] if isinstance(m,dict)]
    raw_leaves=list(leaves(fields));count=sum(known(v) for v in raw_leaves)
    card={'record_id':original['id'],'paper_id':original['paper_id'],'case_id':original.get('case_id'),
        'paper_title':title,'host':label('host'),'strain':label('strain'),'product':label('product'),
        'modifications':modifications[:8],'measurements':measurements[:5],
        'known_count':count,'leaf_count':len(raw_leaves),'completeness':'partial',
        'review_status':'not_independently_scientifically_accepted','identities':identities,
        'missing_critical':[key for key in ('host','strain','product') if not label(key)],'evidence_count':len(extracted_evidence(fields)[0])}
    # Preview values are bounded; the immutable original remains available in detail.
    for key in ('host','strain','product'):card[key]=str(card[key])[:600] if card[key] is not None else None
    text=' '.join(str(v) for v in [title,original['paper_id'],original.get('case_id'),label('host'),host.get('organism'),
        label('product'),product.get('compound_name'),label('strain'),*(m.get('gene') for m in modifications),
        *(m.get('operation') for m in modifications),*(m.get('parameter') for m in measurements),
        (fields.get('outcome') or {}).get('description')] if v is not None)
    return card,text[:18000]
