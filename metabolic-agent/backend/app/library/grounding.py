"""Resolve candidates only within the current immutable identity and term indexes."""
from functools import lru_cache
from pathlib import Path
import re
import sqlite3
import time
import unicodedata

from .query_plan import ALIASES, Part, Plan

ID = re.compile(r'^([A-Za-z0-9_]+):([\w.-]+)$')
NAMESPACES = {'chebi':'CHEBI','ncbitaxon':'NCBITaxon','uniprot':'UniProt','go':'GO',
              'ncbigene':'NCBIGene','strain':'STRAIN'}
ROLE_KINDS = {'host':{'Organism','CellLine','CellType'},'product':{'Compound'},
              'substrate':{'Compound'},'strain':{'Strain'},'modification':{'Gene','GeneSymbol','Protein'}}


def key(text):
    return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',text).strip()).casefold()


def canonical_key(label):
    m=ID.fullmatch(label)
    if not m:
        return label
    return NAMESPACES.get(m[1].casefold(),m[1])+':'+m[2]


def exact(library,label,role=''):
    m=library.manifest
    if not m.get('term_database') or not m.get('entity_database'):
        return None, False
    from . import audited
    current=audited.available(library)
    return _exact(str(m['entity_database']),str(m['term_database']),library.manifest_sha,
                  audited.XREF.get(label,label) if current else label,role,current)


@lru_cache(maxsize=2048)
def _exact(names,terms,release,label,role,current=False):
    # Bound caches by release fingerprint as well as absolute immutable paths.
    db=sqlite3.connect(Path(names).as_uri()+'?mode=ro',uri=True,timeout=1)
    try:
        db.execute('ATTACH DATABASE ? AS a',(Path(terms).as_uri()+'?mode=ro',))
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA cache_size=-4096')
        deadline=time.monotonic()+1.5
        db.set_progress_handler(lambda:int(time.monotonic()>deadline),5000)
        fields='id,name,kind,level'
        explicit=canonical_key(label)
        row=db.execute('SELECT '+fields+' FROM names WHERE id=?',(explicit,)).fetchone()
        if row and (not role or not ROLE_KINDS.get(role) or row[2] in ROLE_KINDS[role]):
            return row,False
        if row:
            return None,True
        if current:
            from .audited import short_targets
            scoped=short_targets(db,label,role,'a')
            if scoped is not None:
                if len(scoped)!=1:return None,len(scoped)>1
                entry=db.execute('SELECT '+fields+' FROM names WHERE id=?',(next(iter(scoped)),)).fetchone()
                if not entry or role and ROLE_KINDS.get(role) and entry[2] not in ROLE_KINDS[role]:
                    return None,True
                return entry,False
        ids=set()
        kinds=ROLE_KINDS.get(role)
        clause=' AND kind IN ('+','.join('?' for _ in kinds)+')' if kinds else ''
        rows=db.execute('SELECT id FROM names WHERE search_name=?'+clause+' LIMIT 2',
                        (key(label),*sorted(kinds or ()))).fetchall()
        ids.update(row[0] for row in rows)
        if len(ids)>1:
            return None,True
        where=' AND role=?' if role else ''
        # Taking a LIMIT on occurrences before DISTINCT can hide ambiguous IDs.
        rows=db.execute('SELECT DISTINCT entity FROM a.terms WHERE search_key=? AND entity IS NOT NULL'+where+' LIMIT 2',
                        (key(label),role) if role else (key(label),)).fetchall()
        ids.update(row[0] for row in rows)
        if len(ids)!=1:
            return None,bool(ids)
        row=db.execute('SELECT '+fields+' FROM names WHERE id=?',(next(iter(ids)),)).fetchone()
        if not row or 'scoped' in (row[3] or '').lower() or (kinds and row[2] not in kinds):
            return None,True
        # Species-specific gene symbols are never inferred globally from a common name.
        if row[2] in {'Gene','GeneSymbol','Protein'} and not role:
            return None,True
        return row,False
    finally:
        db.close()


def resolve_plan(library,plan):
    """Prefer longest unambiguous names. Keep all ambiguous text searchable."""
    if not library.manifest.get('entity_database') or not library.manifest.get('term_database'):
        return plan
    pending=list(plan.parts)
    resolved=[]
    probes=0
    deadline=time.monotonic()+1.5
    while pending:
        part=pending[0]
        if part.kind not in ('id','word','species','abbr') or probes>=24:
            resolved.append(pending.pop(0))
            continue
        width=1
        while width<min(5,len(pending)) and pending[width].kind=='word' and part.kind in ('word','abbr'):
            width+=1
        match=None
        while width:
            if probes>=24 or time.monotonic()>=deadline:
                plan.notes.append('其余术语保留字面写法，未继续扩展别名。')
                break
            name=' '.join(p.label for p in pending[:width])
            role=plan.role if len(pending)==width and not resolved else ''
            if part.kind=='species':
                name=part.forms[-1]
                role='host'
            if part.kind=='word' and len(name)<3 and not role:
                break
            probes+=1
            match,ambiguous=exact(library,name,role)
            if ambiguous and width==1:
                plan.notes.append('“'+name+'”可能有多个含义，保留原词，请结合物种和角色核对。')
            if match:
                break
            width-=1
        if match:
            identity,canonical,kind,level=match
            raw=' '.join(p.label for p in pending[:width])
            # Reverse aliases must themselves be unambiguous in this release.
            forms=list(part.forms if width==1 else (raw,))
            if part.kind=='id':
                forms=[canonical]
            if key(canonical) not in {key(x) for x in forms} and len(canonical)<=100:
                back,_=exact(library,canonical,role)
                if back and back[0]==identity:
                    forms.append(canonical)
            if kind=='Compound':
                forms.extend(compound_names(library,identity))
            plan.entities.append({'id':identity,'name':canonical,'type':kind,'level':level,
                                  'input':raw,'role':role})
            resolved.append(Part(raw,tuple(dict.fromkeys(forms)),'entity',identity))
            del pending[:width]
        else:
            literal=pending.pop(0)
            if literal.kind=='word' and not plan.role and any(x.kind=='lipid' for x in plan.parts):
                from .audited import chemical_literal
                if chemical_literal(library,literal.label):
                    # Keep the literal in the strict pass and never label a catalog hit as a direct identity.
                    literal=Part(literal.label,literal.forms,'catalogue_literal')
            resolved.append(literal)
    plan.parts=resolved
    return plan


def compound_names(library,identity):
    # Only compact single-name spellings from the same identity, never annotations.
    with library.connect() as db:
        rows=db.execute('SELECT search_key FROM identities.terms WHERE entity=? LIMIT 80',(identity,)).fetchall()
    names=[]
    for text in dict.fromkeys(r[0] for r in rows):
        if text and 3<=len(text)<=60 and re.fullmatch(r"[\w,-]+(?: [\w,-]+){0,3}",text):
            row,_=exact(library,text)
            if row and row[0]==identity:
                names.append(text)
        if len(names)>=4:
            break
    return names


def role_filter(library,name,role):
    """Return a parameterized predicate, or no predicate for legacy partial filters."""
    if not name or not library.manifest.get('term_database'):
        return None
    from .audited import material_filter
    selected=material_filter(library,name,role)
    if selected:return selected
    name=ALIASES.get(name,name)
    if role=='host' and (name.startswith('raw:') or ID.fullmatch(name)):
        return 'r.host_key=?',[canonical_key(name)]
    entry,ambiguous=exact(library,name,role)
    if entry:
        if role=='host' and entry[2]=='Organism':
            return 'r.host_key=?',[entry[0]]
        return 'r.rid IN (SELECT record_id FROM identities.terms WHERE entity=? AND role=?)',[entry[0],role]
    if ambiguous or ID.fullmatch(name):
        return 'r.rid IN (SELECT record_id FROM identities.terms WHERE search_key=? AND role=?)',[key(name),role]
    return None


def filter_info(library,filters):
    info=Plan().info()
    for field,role in [('host','host'),('product','product'),('gene','modification')]:
        raw=filters.get(field)
        if not raw:
            continue
        info['terms'].append(raw)
        info['role']=role if len(info['terms'])==1 else ''
        if raw.startswith(('product:','facet:')):continue
        if role=='host' and (raw.startswith('raw:') or ID.fullmatch(raw)):
            continue
        row,ambiguous=exact(library,ALIASES.get(raw,raw),role)
        if row:
            identity,name,kind,level=row
            info['entities'].append(dict(id=identity,name=name,type=kind,level=level,input=raw,role=role))
            info['notes'].append('按指定角色统计同一实体的记录，包括该实体的其他已确认写法。')
        elif ambiguous:
            info['notes'].append('“'+raw+'”未唯一定位到该角色下的实体，仅按提及原词筛选。')
    return info


def role_reason(card,entities):
    for entity in entities:
        role=entity.get('role')
        if role not in ('host','strain','product'):
            continue
        identity=(card.get('identities') or {}).get(role) or {}
        raw=identity.get('raw_name')
        if not isinstance(raw,str) or identity.get('reference_id')!=entity['id']:
            continue
        if key(raw)==key(entity['input']):
            return '该角色的提取原词一致'
        return '同一实体，提取原词为 '+raw[:100]
    return '按指定角色及实体 ID 关联'
