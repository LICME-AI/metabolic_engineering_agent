// This file shares the version-pinned KnowledgeFull module. No separate client or data source.
const relationNames={direct:'直接身份',local:'独立提及',parallel:'并列检索',search:'名称检索',context:'语境线索',
  source_taxon:'来源物种',cell_line:'细胞系',form:'化学形式',taxon:'分类单元',class:'类别'};
const taxonNames={'562':'大肠杆菌','4932':'酿酒酵母','1718':'谷氨酸棒杆菌','1423':'枯草芽孢杆菌',
  '4952':'解脂耶氏酵母','303':'恶臭假单胞菌','460519':'毕赤酵母 · phaffii','4922':'毕赤酵母 · pastoris',
  '9606':'人','10090':'小鼠','10116':'大鼠','3702':'拟南芥','4530':'水稻','7955':'斑马鱼'};
const groupViews={species:'物种',category:'类群',strain:'菌株与品系',cells:'细胞系',
  cell_type:'细胞类型',role:'角色线索',common:'俗名合查',type:'分类层级'};
const humanLabel=(v,k,name)=>v==='species'&&taxonNames[k]?taxonNames[k]+' · '+name:name;
const groupKey=(v,k)=>v==='species'?'NCBITaxon:'+k:'facet:'+v+':'+k;
function Topics({overview,host,product,api,choose,featured,activeLabel}){
  const [mode,modeSet]=React.useState(product?'product':'host');
  const [open,expand]=React.useState(false),[all,load]=React.useState(null),[problem,error]=React.useState('');
  const [view,select]=React.useState('species'),[term,filter]=React.useState(''),[offset,page]=React.useState(0);
  React.useEffect(()=>{
    if(!open||all||mode!=='host'||featured)return;
    let alive=true;error('');
    api('/api/kb/facets').then(x=>{if(alive)load(x.dimensions||{})}).catch(e=>{if(alive)error(e.message)});
    return ()=>{alive=false};
  },[open,all,mode,api,featured]);
  const isHost=mode==='host',chosen=isHost?host:product;
  const data=(isHost?overview.hosts:overview.products)||[];
  const list=data.filter(t=>t.label&&t.label!=='未提取宿主');
  const high=Math.max(1,...list.map(x=>x.records));
  const active=list.find(t=>t.id===chosen);
  const more=isHost&&!featured?all?.[view]||[]:list.map(x=>[x.id,x.label,x.records]);
  const found=more.filter(([k,n])=>(humanLabel(view,k,n)+' '+k).toLowerCase().includes(term.trim().toLowerCase().replace(/^ncbitaxon:/,'')));
  function reset(v){select(v);filter('');page(0)}
  function pick(code,label){choose(mode,chosen===code?'':code,chosen===code?'':label)}
  function topic(code,label,number,total=false){
    return h('button',{className:'tp'+(code===chosen?' on selected':''),type:'button',key:code||'all',
      style:{'--w':(total?100:Math.max(4,number/high*100))+'%'},title:label,'aria-pressed':code===chosen,onClick:()=>pick(code,label)},
      h('b',null,label),h('span',{className:'n'},count(number),h('small',null,' 条')),h('i'));
  }
  return h('section',{className:'v78-topics','aria-label':'分类浏览'},
    h('div',{className:'row wrap'},
      h('div',{className:'v78-switch'},...[['host','按宿主'],['product','按目标产物']].map(([key,label])=>
        h('button',{type:'button',key,'aria-pressed':key===mode,onClick:()=>{
          if(key!==mode){modeSet(key);choose(key,'','');expand(false);reset('species')}
        }},label))),
      h('span',{className:'xs faint hide-narrow'},'点选卡片筛选文献和记录，再点一次取消。'),
      h('span',{className:'sp'}),h('span',{className:'tag'},'全文检索')),
    h('div',{className:'kb-topics fl-hosts'},
      topic('',isHost?'全部宿主':'全部产物',overview.counts.records,true),
      ...list.slice(0,7).map(t=>topic(t.id,t.label,t.records)),
      (!featured&&isHost||list.length>7)&&h('button',{type:'button',className:'tp more','aria-expanded':open,onClick:()=>expand(!open)},
        h('b',null,open?'收起':isHost?'更多宿主':'更多产物'),h('span',{className:'n'},open?'−':'+'))),
    !!chosen&&h('div',{className:'row wrap xs'},h('button',{className:'chip sm',onClick:()=>pick(chosen,'')},
      '已选  '+(activeLabel||active?.label||chosen)+'  ×')),
    open&&h('div',{className:'card v78-picker'},
      h('div',{className:'row wrap'},
        isHost&&!featured&&h('select',{className:'select','aria-label':'宿主分类',value:view,onChange:e=>reset(e.target.value)},
          ...Object.entries(groupViews).map(([k,v])=>h('option',{key:k,value:k},v))),
        h('input',{className:'input','aria-label':'查找分类',placeholder:isHost?'名称、学名或编号':'查找常见目标产物',value:term,
          onChange:e=>{filter(e.target.value);page(0)}}),
        h('span',{className:'xs faint'},count(found.length)+' 项')),
      isHost&&h('p',{className:'xs sub'},'物种、品系和细胞系分别计数。角色线索来自宿主栏，带值表示同一记录有带数值的生产指标。'),
      !isHost&&h('p',{className:'xs sub'},'此处列出记录较多的产物。查找其他名称可在下方选择产物角色检索。'),
      problem&&h('p',{role:'alert'},problem),
      !problem&&isHost&&!featured&&!all&&h('p',{role:'status'},'正在读取分类…'),
      h('div',{className:'v78-choices'},...found.slice(offset,offset+12).map(([k,n,total,papers,metric])=>{
        const id=isHost&&!featured?groupKey(view,k):k;
        const label=humanLabel(view,k,n);
        return h('button',{type:'button',key:id,'aria-pressed':chosen===id,onClick:()=>pick(id,label)},
          h('b',null,label),h('small',null,count(total)+' 条'+(papers!=null?' · '+count(papers)+' 篇 · '+count(metric)+' 条带值':'')));
      })),
      h(Pager,{offset,size:12,total:found.length,onChange:page,label:'更多分类分页'})));
}

function PaperNames({api,host,product,featured,onPick,chosen}){
  const [word,edit]=React.useState(''),[needle,setNeedle]=React.useState('');
  const [rows,show]=React.useState(null),[err,fail]=React.useState(''),[offset,page]=React.useState(0);
  React.useEffect(()=>{page(0);setNeedle('');edit('')},[host,product,featured]);
  React.useEffect(()=>{
    let active=true;show(null);fail('');
    if(!needle)return;
    const p=new URLSearchParams({q:needle,offset:String(offset),featured:String(featured)});
    if(host)p.set('host',host);if(product)p.set('product',product);
    api('/api/library/papers?'+p).then(r=>{if(active)show(r)}).catch(e=>{if(active)fail(e.message)});
    return ()=>{active=false};
  },[needle,offset,api,host,product,featured]);
  return h('div',{className:'v78-titles'},
    h('form',{onSubmit:e=>{e.preventDefault();setNeedle(word.trim());page(0)}},
      h('input',{className:'input',value:word,maxLength:160,placeholder:'按标题或编号筛选','aria-label':'按标题或编号筛选',onChange:e=>edit(e.target.value)}),
      h('button',{className:'btn sm',type:'submit'},'筛选')),
    needle&&h('div',{className:'v78-title-results'},h('button',{className:'link',onClick:()=>{setNeedle('');edit('');page(0)}},'清空标题筛选'),
      err?h('p',{role:'alert'},err):!rows?h('p',null,'读取中…'):h(React.Fragment,null,
        h('p',{className:'xs faint'},'按当前分类匹配 '+count(rows.total)+' 篇'),
        h('div',{className:'fl-paper-list'},...rows.items.map(row=>h('button',{key:row.paper_id,
          className:row.paper_id===chosen?'selected':'',onClick:()=>onPick(row)},
          h('span',{className:'tag dark'},row.case_id||'文献'),h('strong',null,row.title),h('small',null,count(row.records)+' 条记录')))),
        h(Pager,{offset,size:20,total:rows.total,onChange:page,label:'标题筛选分页'}))));
}

function RecordTable({api,overview,onOpen,onSave}){
  const blank={q:'',host:'',product:'',gene:'',operation:'',paper:''};
  const [draft,edit]=React.useState(blank),[conditions,use]=React.useState(blank),[offset,page]=React.useState(0);
  const [rows,show]=React.useState(null),[err,fail]=React.useState('');
  React.useEffect(()=>{
    let active=true;show(null);fail('');
    const p=new URLSearchParams({offset:String(offset),limit:'20'});
    for(const [k,v] of Object.entries(conditions))if(v.trim())p.set(k,v.trim());
    api('/api/kb/records?'+p).then(r=>{if(active)show(r)}).catch(e=>{if(active)fail(e.message)});
    return ()=>{active=false}
  },[api,conditions,offset]);
  const opts=[['q','关键词'],['host','宿主'],['product','目标产物'],['gene','基因或酶'],['operation','干预方式'],['paper','文献编号']];
  return h('section',{className:'v78-records'},
    h('form',{className:'card v78-fields',onSubmit:e=>{e.preventDefault();use({...draft});page(0)}},
      ...opts.map(([k,name])=>h('label',{key:k},name,h('input',{className:'input',value:draft[k],maxLength:200,
        placeholder:k==='paper'?'编号或 DOI':name,list:k==='operation'?'v78-ops':undefined,onChange:e=>edit({...draft,[k]:e.target.value})}))),
      h('datalist',{id:'v78-ops'},...(overview?.operations||[]).map(v=>h('option',{value:v.name,key:v.name},v.label))),
      h('div',{className:'row'},h('button',{type:'submit',className:'btn primary sm'},'筛选'),
        h('button',{type:'button',className:'btn sm',onClick:()=>{edit(blank);use(blank);page(0)}},'清空筛选'))),
    err&&h('p',{role:'alert'},err),!rows&&!err&&h('p',{role:'status'},'正在读取实验记录…'),
    rows&&h('div',{className:'card'},h('h2',null,resultCount(rows,'条实验记录')),
      h('div',{className:'fl-table-wrap'},h('table',{className:'tbl'},h('thead',null,h('tr',null,
        ...['文献','宿主或对象','菌株或材料','目标产物','测量','原文引句','操作'].map(k=>h('th',{key:k},k)))),
        h('tbody',null,...rows.items.map(v=>h('tr',{key:v.record_id},
          h('td',null,h('button',{className:'link',onClick:()=>onOpen(v.record_id)},v.case_id||v.paper_id)),
          h('td',null,text(v.host)),h('td',null,text(v.strain)),h('td',null,text(v.product)),
          h('td',null,(v.measurements||[]).slice(0,2).map(m=>[m.parameter,m.value,m.unit].filter(x=>x!=null).join(' ')).join(' · ')||'未提取'),
          h('td',null,count(v.reported_evidence_count)),h('td',null,h('button',{className:'btn sm',onClick:()=>onOpen(v.record_id)},'查看完整记录'),
            h('button',{className:'link',onClick:()=>onSave('record',v.record_id)},'加入证据夹'))))))),
      h(Pager,{offset,size:20,total:rows.total,limited:rows.limited,onChange:page,label:'实验记录分页'})));
}

function EntityView({api,overview,onOpen}){
  const [input,edit]=React.useState(''),[term,setTerm]=React.useState('');
  const [type,choose]=React.useState(''),[list,show]=React.useState([]),[err,fail]=React.useState('');
  const [id,select]=React.useState(''),[result,display]=React.useState(null);
  React.useEffect(()=>{
    let active=true;show([]);fail('');select('');display(null);
    const p=new URLSearchParams({q:term,limit:'50'});if(type)p.set('type',type);
    api('/api/kb/entities?'+p).then(items=>{if(active){show(items);select(items[0]?.entity_id||'')}}).catch(e=>{if(active)fail(e.message)});
    return ()=>{active=false}
  },[api,term,type]);
  React.useEffect(()=>{
    let active=true;display(null);if(!id)return;fail('');
    api('/api/kb/entities/'+encodeURIComponent(id)).then(v=>{if(active)display(v)}).catch(e=>{if(active)fail(e.message)});
    return ()=>{active=false}
  },[api,id]);
  const entity=result?.entity;
  return h('section',{className:'v78-entities'},
    h('form',{className:'card row wrap',onSubmit:e=>{e.preventDefault();setTerm(input.trim())}},
      h('input',{className:'input',value:input,onChange:e=>edit(e.target.value),maxLength:200,'aria-label':'实体名或编号',placeholder:'原名、标准编号或本地编号'}),
      h('select',{className:'select',value:type,onChange:e=>choose(e.target.value),'aria-label':'实体类型'},h('option',{value:''},'全部类型'),
        ...(overview.entity_types||[]).map(v=>h('option',{key:v.type,value:v.type},v.type))),
      h('button',{className:'btn primary',type:'submit'},'查找实体')),
    err&&h('p',{role:'alert'},err),
    h('div',{className:'fl-layout'},h('aside',{className:'fl-papers'},
      h('div',{className:'fl-paper-list'},...list.map(v=>h('button',{className:v.entity_id===id?'selected':'',key:v.entity_id,onClick:()=>select(v.entity_id)},
        h('strong',null,v.name),h('small',null,v.entity_id),h('span',null,v.type))))),
      h('div',{className:'card v78-entity-info'},!entity?h('p',null,id?'正在读取…':'请输入原名或编号，查看检索结果。'):
        h(React.Fragment,null,h('h2',null,entity.name),h('div',{className:'row wrap'},h('span',{className:'tag dark'},id),entity.type,
          entity.taxon&&h('span',null,'来源分类号 '+entity.taxon)),
          h('p',{className:'sm sub'},result.caveat),
          ...(result.cross_references||[]).map(x=>h('p',{key:x.rel+x.dst},x.src+' · '+x.rel+' · '+x.dst)),
          h('div',{className:'row wrap'},...Object.entries(result.by_relation||{}).map(([rel,n])=>h('span',{className:'tag',key:rel},(relationNames[rel]||rel)+' '+count(n)))),
          h('h3',null,'关联记录 · '+count(entity.record_count)+' 条'),
          h('p',{className:'xs faint'},'展示前 20 条。不同关系可能出现在同一条记录里。'),
          ...(result.records||[]).map(v=>h('button',{className:'v78-ref',key:v.record_id,onClick:()=>onOpen(v.record_id)},
            h('b',null,v.case_id||v.paper_id),v.paper_title,h('small',null,(v.entity_links||[]).map(x=>relationNames[x.relation]).join(' · '))))))));
}

function Assessment({detail}){
  const reviews=(detail.measurement_annotations||[]).filter(x=>x.review_no);
  return h(React.Fragment,null,!!reviews.length&&h('section',{className:'v78-opinion'},
    h('h3',null,'人工核对'),...reviews.map(v=>h('p',{key:v.mid},'第 '+(v.pos+1)+' 项测量 · '+v.answer+(v.conflict_preserved?' · 已保留正文与表格分歧':'')))),
    h('h3',null,'当前版本的身份映射'),
    h('ul',{className:'fl-identities'},...(detail.normalization||[]).map(item=>h('li',{key:item.mention_id},
      h('strong',null,text(item.raw_name)),h('span',null,relationNames[item.relation]||item.status),
      h('small',null,(item.links||[]).map(k=>k.id).join(' · ')||item.local_id||item.reference_id||'保留原名'),
      !!item.review&&h('small',null,'已复核')))));
}
