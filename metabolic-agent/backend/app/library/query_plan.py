"""Bounded scientific query compiler. Raw user input is never FTS syntax."""
from dataclasses import dataclass, field
from decimal import Decimal
import re

from ..kb.glossary import TERMS
from ..knowledge.contracts import KnowledgeError
from .notation import LIPID, QUANTITY, CHAIN, PH, Lipid, Measure, normalize, unit_key, chain_key
from .notation import POSITIONED,position_forms,position_key

ALIASES = {cn: forms[0] for cn,forms in TERMS.items()}


class QueryError(KnowledgeError):
    """A correctable user input issue, distinct from a failed knowledge service."""


ALIASES.update({'乳酸':'lactic acid','棕榈油酸':'palmitoleic acid','脱饱和酶':'desaturase',
                '去饱和酶':'desaturase','丙二醇':'propanediol','底物':'substrate',
                '1,3-丙二醇':'1,3-propanediol','3-羟基丙酸':'3-hydroxypropionic acid'})
CHINESE = re.compile('|'.join(map(re.escape,sorted(ALIASES,key=len,reverse=True))))
WORD = re.compile(r'[^\W_]+')
STOPS = set('a an the is are of and to in by with on for from was were has have what which how find search show me paper studies study using about please'.split())
CONTEXT = set('expression increases increased increase increasing decreases decreased decrease affects effects effect level levels higher lower enhanced improved improves production produce produced results strategy strategies engineering'.split())
FILLER = re.compile(r'请帮我|请问|检索|查找|查询|一下|相关|论文|文献|研究|是否|哪些|什么|怎么|生产|生成|合成|报道|记录|关于|含有|分别|以及|请|中|的|和|与|在|了|找|吗|有')
TAXA = {'e. coli':'Escherichia coli','s. cerevisiae':'Saccharomyces cerevisiae',
        'c. glutamicum':'Corynebacterium glutamicum','p. putida':'Pseudomonas putida',
        'y. lipolytica':'Yarrowia lipolytica'}
SPECIAL = re.compile(
    r'(?P<quoted>"[^"]+"|“[^”]+”)|(?P<doi>(?:doi:\s*|https?://doi\.org/)?10\.\d{4,9}/[^\s"]+)'
    r'|(?P<id>(?:CHEBI|NCBITaxon|UniProt|GO|NCBIGene|STRAIN|Taxon|NCBITaxonomy):[a-z0-9_.-]+)'
    r'|(?P<paper>\bP\d{3,9}\b|extraction-[a-f0-9]{12,64})'
    r'|(?P<delta>(?:delta[- ]?|Δ)\d{1,2}\b)'
    r'|(?P<species>(?:[A-Za-z]\.\s*[A-Za-z]{3,}|' + '|'.join(map(re.escape,TAXA.values())) + r')\b)'
    r'|(?P<abbr>(?<!\w)\d+(?:,\d+)*-[A-Za-z][\w-]*|[A-Za-z][A-Za-z0-9]*(?:[-_][a-z0-9]+)+)'
    r'|(?P<prefix>[a-z0-9]{4,}\*)|(?P<word>[^\W_]+)', re.I)


def escape(value):
    return '"'+value.replace('"','""')+'"'


@dataclass(frozen=True)
class Part:
    label: str
    forms: tuple
    kind: str = 'word'
    marker: object = None

    def fts(self):
        if self.kind=='positioned':
            chain='('+' OR '.join(map(escape,self.forms))+')'
            positions=[]
            for n,geometry in self.marker[2]:
                term=str(n)+geometry
                positions.append('('+escape(term)+' OR '+escape('Δ'+term)+')')
            return '('+' AND '.join([chain,*positions])+')'
        if self.kind=='measure':
            n,u=self.forms
            if not WORD.search(u):
                return escape(n)
            near='NEAR('+escape(n)+' '+escape(u)+', 3)'
            return '('+near+' OR ('+escape(n)+' AND '+escape(u)+') OR '+escape(n+u)+')'
        if self.kind=='prefix':
            return escape(self.forms[0])+'*'
        forms=tuple(dict.fromkeys(escape(s) for s in self.forms if WORD.search(s)))
        return forms[0] if len(forms)==1 else '('+' OR '.join(forms)+')'


@dataclass
class Plan:
    parts: list = field(default_factory=list)
    context: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    entities: list = field(default_factory=list)
    role: str = ''
    paper: str = ''
    record: str = ''

    def expression(self, parts=None):
        return ' AND '.join(p.fts() for p in (self.parts if parts is None else parts))

    def info(self):
        return {'terms':[p.label for p in self.parts], 'context':self.context,
                'notes':list(dict.fromkeys(self.notes)), 'entities':self.entities,
                'role':self.role,'paper':self.paper, 'channels':{},'partial':False}


def _unit(value):
    m=QUANTITY.fullmatch(value)
    if not m:
        return None
    return Part(value,(m[1],unit_key(m[2])),'measure',Measure(Decimal(m[1]),unit_key(m[2])))


def compile_query(query):
    text=normalize(query)
    if not text or len(text)>200 or '\x00' in text:
        raise QueryError('请输入 1 到 200 字的检索内容。')
    plan=Plan()
    match=re.match(r'^(product|substrate|host|strain|gene|产物|底物|宿主|菌株|基因)\s*:\s*',text,re.I)
    if match:
        plan.role={'gene':'modification','基因':'modification','产物':'product','底物':'substrate','宿主':'host','菌株':'strain'}.get(match[1].lower(),match[1].lower())
        text=text[match.end():]
    if text.count('"')%2 or text.count('“')!=text.count('”'):
        raise QueryError('检索短语的引号没有配对。')
    def translate(fragment):
        expanded=CHINESE.sub(lambda m:' '+ALIASES[m[0]]+' ',fragment)
        return re.sub(r'[\u4e00-\u9fff]+',lambda m:' '+FILLER.sub(' ',m[0])+' ',expanded)
    text=''.join(piece if i%2 else translate(piece) for i,piece in
                 enumerate(re.split(r'("[^"]*"|“[^”]*”)',text)))
    pos=0
    while pos<len(text):
        if text[pos].isspace():
            pos+=1
            continue
        m=POSITIONED.match(text,pos)
        if m:
            forms=position_forms(m)
            if not forms:
                raise QueryError('请核对脂质链长、双键数量及各位置。也可以用双引号查找原写法。')
            plan.parts.append(Part(m[0],forms,'positioned',position_key(m)))
            pos=m.end()
            continue
        m=LIPID.match(text,pos)
        if m:
            lipid=Lipid.from_match(m)
            plan.parts.append(Part(m[0],lipid.forms(),'lipid',lipid))
            pos=m.end()
            continue
        m=CHAIN.match(text,pos)
        if m:
            carbon,bonds=chain_key(m)
            label=f'{carbon}:{bonds}'
            forms=tuple(prefix+label+suffix for prefix in ('C','') for suffix in ('','n','ω','omega'))
            plan.parts.append(Part(m[0],forms,'chain',(carbon,bonds)))
            plan.notes.append('未指定双键位置，不能据此区分位置异构体。')
            pos=m.end()
            continue
        m=PH.match(text,pos)
        if m:
            plan.parts.append(Part(m[0],('pH '+m[1],'pH'+m[1]),'ph',Decimal(m[1])))
            pos=m.end()
            continue
        m=QUANTITY.match(text,pos)
        if m:
            plan.parts.append(_unit(m[0]))
            pos=m.end()
            continue
        m=SPECIAL.match(text,pos)
        if not m:
            pos+=1
            continue
        pos=m.end()
        label,kind=m[0],m.lastgroup
        key=label.casefold()
        if kind=='quoted':
            term=label[1:-1].strip()
            if WORD.search(term):
                plan.parts.append(_unit(term) or Part(term,(term,),'quoted'))
        elif kind=='doi' or kind=='paper':
            if key.startswith('extraction-'):
                if plan.record and plan.record!=key:
                    raise QueryError('请一次检索一个记录编号。')
                plan.record=key
            else:
                if plan.paper:
                    raise QueryError('请一次检索一篇指定文献。')
                plan.paper=(re.sub(r'^(?:doi:\s*|https?://doi\.org/)','',label,flags=re.I) if kind=='doi' else label.upper())
            plan.parts.append(Part(label,(label,),kind))
        elif kind=='delta':
            number=re.search(r'\d+',label)[0]
            plan.parts.append(Part(label,('delta-'+number,'Δ'+number,'Δ-'+number,'delta'+number),'delta',number))
        elif kind=='species':
            short=re.sub(r'\.\s*','. ',key)
            pair=next(((s,full) for s,full in TAXA.items() if short in (s,full.casefold())),None)
            plan.parts.append(Part(label,pair or (label,),'species'))
        elif kind=='prefix':
            plan.parts.append(Part(label,(label[:-1],),kind))
        elif kind=='word' and key in STOPS:
            continue
        elif kind=='word' and key in CONTEXT:
            plan.context.append(label)
        else:
            plan.parts.append(Part(label,(label,),kind))
    if not plan.parts and plan.context:
        for label in plan.context:
            plan.parts.append(Part(label,(label,),'word'))
        plan.context=[]
    plan.parts=list(dict.fromkeys(plan.parts))
    if plan.role and (plan.paper or plan.record):
        raise QueryError('角色筛选需要术语或实体 ID，请用文献列表选择论文。')
    if not plan.parts or len(plan.parts)>20:
        raise QueryError('请使用 1 到 20 个有效概念或带引号的短语。')
    if plan.context:
        plan.notes.append('部分词用于排序，请核对原文中的比较对象、方向和否定。')
    return plan
