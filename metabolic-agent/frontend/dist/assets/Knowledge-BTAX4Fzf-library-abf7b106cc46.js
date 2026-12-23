import {r as React,h as useNavigate,u as useSearchParams} from './index-DgdNZl5o-library-abf7b106cc46.js';
import OriginalKnowledge from './Knowledge-legacy-library-abf7b106cc46.js';

const h=React.createElement;
const count=value=>value==null?'未单列':Number(value).toLocaleString('zh-CN');
const text=value=>value==null||value===''?'未提取':String(value);
const ids=['/api/kb','/api/corpus','/api/neo4j'];
if(!window.__libraryFetchInstalled){
  const nativeFetch=window.fetch.bind(window);
  window.fetch=async(input,options={})=>{
    const url=new URL(typeof input==='string'?input:input.url,location.origin);
    const headers=new Headers(options.headers||(input instanceof Request?input.headers:undefined));
    if(url.origin===location.origin&&ids.some(prefix=>url.pathname.startsWith(prefix))&&window.__libraryRelease&&!headers.has('X-Knowledge-Release'))headers.set('X-Knowledge-Release',window.__libraryRelease);
    const result=await nativeFetch(input,{...options,headers});
    return result;
  };
  window.__libraryFetchInstalled=true;
}
if(!document.querySelector('link[data-full-library]')){
  const link=document.createElement('link');link.rel='stylesheet';link.href='/assets/library-abf7b106cc46.css';link.dataset.fullLibrary='true';document.head.appendChild(link);
}

function Pager({offset,size,total,onChange,label,limited}){
  if(total==null||total<=size&&offset===0)return null;
  return h('nav',{className:'fl-pager','aria-label':label},
    h('button',{className:'btn sm',disabled:offset===0,onClick:()=>onChange(Math.max(0,offset-size))},'上一页'),
    h('span',null,total?`${count(offset+1)}–${count(Math.min(offset+size,total))} / ${limited?'至少 ':''}${count(total)}`:'0 条'),
    h('button',{className:'btn sm',disabled:offset+size>=total,onClick:()=>onChange(offset+size)},'下一页'));
}

const roles={product:'产物',substrate:'底物',host:'宿主',strain:'菌株',modification:'基因'};
function resultCount(group,unit){
  if(!group)return '';
  if(group.total==null)return '未统计';
  if(group.limited&&!group.total)return '暂未核实';
  return (group.limited?'至少 ':'')+count(group.total)+' '+unit;
}
function SearchSummary({info,retry,ask}){
  if(!info)return null;
  const timeout=Object.values(info.channels||{}).includes('timeout');
  const role=roles[info.role];
  return h('section',{className:'fl-summary','aria-label':'检索说明','aria-live':'polite'},
    info.terms?.length>0&&h('div',{className:'fl-parsed'},h('strong',null,role?'限定'+role:'检索词'),
      h('span',null,info.terms.join(' · ')),info.context?.length>0&&h('span',null,'仅用于排序  '+info.context.join(' · ')),
      ask&&h('button',{className:'btn sm',onClick:ask},'带到对话')),
    ...(info.entities||[]).map((item,i)=>h('div',{key:i},(roles[item.role]||'实体')+'  '+item.input+' → '+item.name+'（'+item.id+'）')),
    ...(info.notes||[]).map(note=>h('p',{key:note},note)),
    timeout&&h('button',{className:'btn sm',onClick:retry},'重试检索'));
}

function Value({label,value}){return h('div',{className:'fl-value'},h('span',null,label),h('strong',{title:text(value)},text(value)));}

function EvidenceStatus({status}){
  if(!status?.messages?.length)return null;
  return h('div',{className:'fl-evidence-status',role:'note'},h('strong',null,'证据数据待核对'),
    h('ul',null,...status.messages.map(message=>h('li',{key:message},message))));
}

const locationStates={exact_quote:'已定位完整引句',format_normalized_quote:'已定位引句（格式差异）',
  quoted_segments_with_omission:'已定位引句（含省略）',reported_section_candidate:'按章节找到原文候选',
  reported_figure_candidate:'按图片编号找到原文候选',reported_table_candidate:'按表格编号找到原文候选',
  quote_and_reported_location_not_found:'当前未定位到引句或所报位置',source_not_in_published_reader:'原文暂未纳入当前阅读范围'};

function Card({record,onOpen,onSave}){
  const measurement=record.matched_measurements?.[0]||record.measurements?.[0];
  return h('article',{className:'fl-card'},
    h('div',{className:'fl-card-head'},h('span',{className:'tag dark'},record.case_id||'记录'),h('button',{className:'fl-title',onClick:()=>onOpen(record.record_id)},record.paper_title)),
    h('div',{className:'fl-values'},h(Value,{label:record.host_context?'宿主或对象':'宿主',value:record.host}),h(Value,{label:record.host_context?'菌株或材料':'菌株',value:record.strain}),h(Value,{label:'目标产物',value:record.product}),
      h(Value,{label:'基因改造',value:record.modifications?.map(m=>m.gene||m.operation).filter(Boolean).join(' · ')}),
      h(Value,{label:record.matched_measurements?.length?'命中测量指标':'测量指标',value:measurement?.parameter}),h(Value,{label:'原始报告值',value:measurement?.value==null?null:`${text(measurement.value)} ${measurement.unit||''}`})),
    h('div',{className:'fl-card-foot'},record.search_match&&h('span',{className:'fl-match'},record.search_match),record.host_context&&h('span',{className:'tag'},[record.host_context.axis,record.host_context.role_hint].filter(v=>v&&v!=='原记录对象').join(' · ')),
      record.reported_evidence_count!=null&&h('span',{className:'fl-quote-count'},`${count(record.reported_evidence_count)} 条原文引句`),
      record.evidence_status?.state==='attention'&&h('span',{className:'tag warn',title:record.evidence_status.messages.join(' ')},'证据数据待核对'),
      h('button',{className:'btn sm',onClick:()=>onOpen(record.record_id)},'查看完整记录'),h('button',{className:'btn sm',onClick:()=>onSave('record',record.record_id)},'加入证据夹')));
}

export default function KnowledgeFull(){
  const navigate=useNavigate();const [params,setParams]=useSearchParams();const tab=params.get('tab')||'browse';
  const [bundle,setBundle]=React.useState(null),[legacy,setLegacy]=React.useState(false),[versionError,setVersionError]=React.useState('');
  const [draft,setDraft]=React.useState(params.get('q')||''),[query,setQuery]=React.useState(params.get('q')||''),[searchType,setSearchType]=React.useState('all'),[host,setHost]=React.useState(params.get('host')||''),[product,setProduct]=React.useState(params.get('product')||''),[retry,setRetry]=React.useState(0),[featured,setFeatured]=React.useState(false);
  const [paper,setPaper]=React.useState(null),[paperOffset,setPaperOffset]=React.useState(0),[recordOffset,setRecordOffset]=React.useState(0);
  const [data,setData]=React.useState(null),[busy,setBusy]=React.useState(false),[error,setError]=React.useState(''),[notice,setNotice]=React.useState('');
  const [detail,setDetail]=React.useState(null),[detailBusy,setDetailBusy]=React.useState(false),[source,setSource]=React.useState(null),[sourceBusy,setSourceBusy]=React.useState(false);
  const [evidenceBusy,setEvidenceBusy]=React.useState(''),[evidenceResult,setEvidenceResult]=React.useState(null);
  const detailRef=React.useRef(null),requestVersion=React.useRef(0);
  const pin=bundle?.release_id;
  const [initial,setInitial]=React.useState(null),[activeLabel,setLabel]=React.useState('');
  const audited=initial?.dataset?.edition==='V7.8';
  function choose(mode,id,label){
    requestVersion.current++;setDetail(null);setSource(null);setNotice('');setEvidenceResult(null);
    setHost(mode==='host'?id:'');setProduct(mode==='product'?id:'');setLabel(label);
    setPaper(null);setPaperOffset(0);setRecordOffset(0);
  }
  function pickPaper(item){requestVersion.current++;setQuery('');setDraft('');setPaper(item);setRecordOffset(0);setDetail(null);setSource(null)}
  React.useEffect(()=>{requestVersion.current++;setDetail(null);setSource(null);setDetailBusy(false);setEvidenceResult(null);setEvidenceBusy('');setNotice('')},[tab,pin]);
  const [role,setRole]=React.useState('');
  async function refresh(){
    setVersionError('');setData(null);setDetail(null);setSource(null);requestVersion.current++;
    try{const response=await fetch('/api/knowledge/release',{cache:'no-store',credentials:'include'});if(!response.ok)throw Error('数据版本暂时不可用，请重试。');const value=await response.json();
      if(!value.release_id){setLegacy(true);return;}
      const check=await fetch('/api/kb/overview',{cache:'no-store',credentials:'include',headers:{'X-Knowledge-Release':value.release_id}});
      if(!check.ok)throw Error('知识库当前不可读，请稍后重试。');
      const overview=await check.json();window.__libraryRelease=value.release_id;
      if(!overview.dataset?.full_library){setLegacy(true);return;}
      requestVersion.current++;setInitial(overview);setLegacy(false);setBundle(value);setRetry(current=>current+1);setPaper(null);setPaperOffset(0);setRecordOffset(0);setDetail(null);setSource(null);
    }catch(failure){setVersionError(failure.message);}
  }
  React.useEffect(()=>{refresh();},[]);
  const api=React.useCallback(async(path,options={})=>{
    const response=await fetch(path,{credentials:'include',cache:'no-store',...options,headers:{'X-Knowledge-Release':pin,...options.headers}});
    if(!response.ok){let message='读取失败，请稍后重试。';try{message=(await response.json()).detail||message;}catch(failure){if(!(failure instanceof SyntaxError))throw failure;}
      throw Error(typeof message==='string'?message:'查询参数不符合要求，请调整后重试。');}
    const value=await response.json();if(path.startsWith('/api/library')&&window.__libraryRelease!==pin)throw new DOMException('浏览版本已更新','AbortError');return value;
  },[pin]);
  const deepKey=JSON.stringify([params.get('q'),params.get('host'),params.get('product'),params.get('paper')]);
  React.useEffect(()=>{setDraft(params.get('q')||'');setQuery(params.get('q')||'');setHost(params.get('host')||'');setProduct(params.get('product')||'');setPaper(null);setPaperOffset(0);setRecordOffset(0);},[deepKey]);
  React.useEffect(()=>{const key=params.get('paper');if(!pin||!key)return;let live=true;api('/api/kb/papers/'+encodeURIComponent(key)).then(value=>{if(live&&value)setPaper(value);}).catch(failure=>{if(live)setError(failure.message);});return()=>{live=false;};},[pin,params.get('paper'),api]);
  React.useEffect(()=>{
    if(!pin||['entities','heat','stats'].includes(tab)||(audited&&tab==='records'))return;
    const controller=new AbortController();let live=true;setData(null);setBusy(true);setError('');
    const search=new URLSearchParams({search_type:searchType,paper_offset:String(paperOffset),record_offset:String(recordOffset),limit:'20'});
    if(query)search.set('q',query);if(host)search.set('host',host);if(product)search.set('product',product);if(featured)search.set('featured','true');if(paper)search.set('paper',paper.paper_id);
    api('/api/library/browse?'+search,{signal:controller.signal}).then(value=>{if(live)setData(value);}).catch(failure=>{if(live&&failure.name!=='AbortError')setError(failure.message);}).finally(()=>{if(live)setBusy(false);});
    return()=>{live=false;controller.abort();};
  },[pin,query,searchType,host,product,featured,paper?.paper_id,paperOffset,recordOffset,tab,api,retry,audited]);
  React.useEffect(()=>{if(detail&&detailRef.current)detailRef.current.focus();},[detail]);
  async function openRecord(identity){
    const token=++requestVersion.current;setDetailBusy(true);setSource(null);setNotice('');setEvidenceResult(null);setEvidenceBusy('');
    try{const value=await api('/api/library/record/'+encodeURIComponent(identity));if(token===requestVersion.current)setDetail(value);}
    catch(failure){setNotice(failure.message);}finally{if(token===requestVersion.current)setDetailBusy(false);}
  }
  async function readSource(paperId,start){
    setSourceBusy(true);setNotice('');const selected=pin;
    try{const search=new URLSearchParams({paper_id:paperId});if(start!=null)search.set('start',String(start));const value=await api('/api/library/source?'+search);
      if(window.__libraryRelease===selected)setSource(value);
    }catch(failure){setNotice(failure.message);}finally{setSourceBusy(false);}
  }
  async function readEvidence(identity){
    const token=++requestVersion.current;setEvidenceBusy(identity);setNotice('');setEvidenceResult(null);setSource(null);
    try{const value=await api('/api/library/evidence/'+encodeURIComponent(identity));
      if(token!==requestVersion.current)return;setEvidenceResult(value);
      if(value.source)setSource({state:'found',passage:value.source});
    }catch(failure){if(token===requestVersion.current)setNotice(failure.message);}
    finally{if(token===requestVersion.current)setEvidenceBusy('');}
  }
  async function save(kind,identity){
    try{await api('/api/evidence',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind,ref_id:identity})});setNotice('已加入证据夹。');}
    catch(failure){setNotice(failure.message);}
  }
  function ask(){if(!paper)return;navigate('/chat',{state:{draft:`请阅读论文 ${paper.case_id||paper.paper_id}，回答：`,knowledge_release_id:pin}});}
  function reset(){setLabel('');setNotice('');setRole('');setDraft('');setQuery('');setSearchType('all');setHost('');setProduct('');setFeatured(false);setPaper(null);setPaperOffset(0);setRecordOffset(0);setDetail(null);setSource(null);}
  function askQuery(){
    const filters=[paper&&('论文 '+(paper.case_id||paper.paper_id)),host&&('宿主或对象 '+(activeLabel||host)),product&&('产物 '+(activeLabel||product))].filter(Boolean);
    const scope={all:'记录和原文',source:'原文',records:'抽取记录'}[searchType];
    const draft='请在当前知识版本检索'+scope+'，保留查询原文「'+query+'」。'+(filters.length?'筛选条件为'+filters.join('、')+'。':'')+'列出匹配依据和原文出处，单独标明仅部分匹配的结果。';
    navigate('/chat',{state:{draft,knowledge_release_id:pin}});
  }
  if(legacy)return h(OriginalKnowledge);
  if(versionError)return h('section',{className:'page'},h('h1',null,'知识库'),h('p',{role:'alert'},versionError),h('button',{className:'btn',onClick:refresh},'重试'));
  if(!pin)return h('section',{className:'page','aria-busy':true},h('h1',null,'知识库'),h('p',null,'正在读取数据版本…'));
  if(['heat','stats'].includes(tab)||tab==='entities'&&!audited)return h('div',null,h('div',{className:'fl-version-note'},audited?'V7.8　·　按当前全量文献记录统计。完整度展示记录数较多的 50 组，按原字段是否有值计算。':'本次浏览已固定数据版本。',h('button',{className:'btn sm',onClick:()=>setParams({})},'返回全量浏览')),h(OriginalKnowledge));
  const overview=data?.overview||initial,counts=overview?.counts||{},papers=data?.papers,records=data?.records;
  const browseMode=!audited||!['entities','records'].includes(tab);
  return h('section',{className:'page fl-page'},
    h('header',{className:'fl-header'},h('div',null,h('h1',null,'全量知识库'),h('p',null,audited&&h('span',{className:'v78-edition'},'V7.8'),`${count(bundle.papers)} 篇文献 · ${count(bundle.records)} 条抽取记录`,counts.source_papers!=null?` · 原文覆盖 ${count(counts.source_papers)} 篇`:''),
      audited&&!featured&&h('p',{className:'v78-counts'},count(initial.scope_counts?.measurements)+' 条测量 · '+count(initial.scope_counts?.mentions)+' 次提及（含参考目录）'),
      counts.reported_evidence!=null&&h('p',{className:'fl-evidence-total',title:overview?.evidence_statistics?.description},`${featured?'精选记录':'全量记录'}保留 ${count(counts.reported_evidence)} 条原文引句，覆盖 ${count(counts.records_with_reported_evidence)} 条记录`)),
      h('button',{className:'btn sm',onClick:refresh,title:'当前页面保持同一数据版本；点击读取最新已发布版本'},'刷新版本')),
    h('nav',{className:'fl-tabs','aria-label':'知识库视图'},...[["browse","浏览与检索"],["records","实验记录"],["entities","实体"],["heat","完整度"],["stats","统计"]].map(([id,label])=>h('button',{key:id,className:tab===id?'active':'',onClick:()=>{setError('');setLabel('');setParams(id==='browse'?{}:{tab:id})}},label))),
    audited&&tab==='entities'&&h(EntityView,{key:pin,api,overview:initial,onOpen:openRecord}),
    audited&&tab==='records'&&h(RecordTable,{key:pin,api,overview:initial,onOpen:openRecord,onSave:save}),
    browseMode&&h(React.Fragment,null,
    audited?h(Topics,{key:pin+String(featured),overview,api,host,product,featured,activeLabel,choose}):h('div',{className:'fl-hosts'},h('button',{className:!host?'selected':'',onClick:()=>{setHost('');setPaper(null);setRecordOffset(0);setPaperOffset(0);}},h('strong',null,'全部宿主'),h('span',null,`${count(counts.records??bundle.records)} 条记录`)),
      ...(overview?.hosts||[]).filter(item=>item.label&&item.label!=='未提取宿主').slice(0,7).map(item=>h('button',{key:item.id,className:host===item.id?'selected':'','aria-pressed':host===item.id,onClick:()=>{setHost(item.id);setPaper(null);setRecordOffset(0);setPaperOffset(0);}},h('strong',{title:item.label},item.label),h('span',null,`${count(item.records)} 条`)))),
    h('form',{className:'fl-search card',onSubmit:event=>{event.preventDefault();const value=draft.trim();const term=role&&value?role+':'+value:value;
      if(term.length>200){setNotice('检索内容包含角色后最多 200 个字符，请缩短后再试。');return;}
      if(role&&!value){setNotice('请填写要检索的'+role+'名称或编号。');return;}
      setNotice('');setQuery(term);setRetry(n=>n+1);setPaper(null);setPaperOffset(0);setRecordOffset(0);setDetail(null);setSource(null);}},
      h('label',{className:'fl-search-label'},h('span',{className:'sr-only'},'检索提取字段与摘要'),h('input',{value:draft,onChange:event=>setDraft(event.target.value),maxLength:200,placeholder:'输入术语、文献编号或数值单位，双引号查完整短语'})),
      h('select',{'aria-label':'术语角色',value:role,onChange:event=>setRole(event.target.value),className:'fl-search-type'},h('option',{value:''},'不限角色'),...Object.values(roles).map(r=>h('option',{key:r,value:r},r))),
      h('select',{'aria-label':'检索范围',value:searchType,onChange:event=>{setSearchType(event.target.value);setPaperOffset(0);setRecordOffset(0);},className:'fl-search-type'},h('option',{value:'all'},'全部类型'),h('option',{value:'records'},'提取记录'),h('option',{value:'source'},'原文片段')),
      h('label',{className:'fl-featured'},h('input',{type:'checkbox',checked:featured,onChange:event=>{choose('host','','');setFeatured(event.target.checked);setPaper(null);setPaperOffset(0);setRecordOffset(0);}}),'仅看24篇精选记录'),
      h('button',{className:'btn primary',type:'submit'},'检索'),h('button',{className:'btn',type:'button',onClick:reset},'清空')),
    audited&&h('div',{className:'row wrap v78-examples'},h('span',{className:'xs faint'},'试试'),...['Escherichia coli','Saccharomyces cerevisiae','wax esters','PRKAA1'].map(v=>h('button',{key:v,type:'button',className:'chip sm',onClick:()=>{setDraft(v);setQuery(v);setRole('');setPaper(null);setRecordOffset(0);setPaperOffset(0)}},v))),
    h('p',{className:'fl-caveat'},'按原文报告值展示。空字段表示未提取，零值保留。检索片段需结合正文和实验语境阅读。'),
    !busy&&h(SearchSummary,{info:data?.search_info,retry:()=>setRetry(n=>n+1),ask:query&&!featured?askQuery:null}),
    error&&h('div',{className:'fl-error',role:'alert'},error,h('button',{className:'btn sm',onClick:()=>setRetry(value=>value+1)},'重试')),
    notice&&h('div',{className:'fl-notice',role:'status'},notice),
    h('div',{className:'fl-layout','aria-busy':busy},
      tab!=='records'&&searchType!=='source'&&h('aside',{className:'fl-papers'},h('div',{className:'fl-section-head'},h('h2',null,'文献'),h('span',null,resultCount(papers,'篇'))),
        audited&&h(PaperNames,{api,host,product,featured,onPick:pickPaper,chosen:paper?.paper_id}),
        paper&&h('button',{className:'btn sm',onClick:()=>{setPaper(null);setRecordOffset(0);setDetail(null);setSource(null);}},'查看全部匹配记录'),
        h('div',{className:'fl-paper-list'},...(papers?.items||[]).map(item=>h('button',{key:item.paper_id,className:paper?.paper_id===item.paper_id?'selected':'',onClick:()=>{requestVersion.current++;setPaper(item);setRecordOffset(0);setDetail(null);setSource(null);}},
          h('span',{className:'tag dark'},item.case_id||'文献'),h('strong',null,item.title),h('span',{className:'fl-muted'},`${count(item.records)} 条提取记录`)))),
        papers&&h(Pager,{offset:paperOffset,size:20,total:papers.total,limited:papers.limited,onChange:setPaperOffset,label:'文献分页'})),
      h('div',{className:'fl-main'},paper&&h('section',{className:'fl-paper-info'},
        h('div',{className:'fl-paper-actions'},h('span',{className:'tag dark'},paper.case_id||'文献'),h('span',{className:'fl-id'},paper.paper_id),
          h('button',{className:'btn sm',onClick:()=>save('paper',paper.paper_id)},'收藏'),h('button',{className:'btn sm',onClick:ask},'就这篇提问'),
          h('button',{className:'btn sm primary',disabled:!paper.source_available||sourceBusy,onClick:()=>readSource(paper.paper_id,0)},sourceBusy?'读取中…':'阅读原文')),
        h('h2',null,paper.title),!paper.source_available&&h('p',{className:'fl-muted'},'本论文暂未纳入当前正式原文覆盖，仍可查看抽取记录。')),
        !!data?.source_hits?.length&&h('section',{className:'fl-source-results'},h('h2',null,`原文片段候选 · 本次返回${data.source_hits.length}条`),...data.source_hits.map(hit=>h('article',{key:hit.chunk_id},h('button',{className:'fl-title',onClick:()=>readSource(hit.paper_id,hit.start)},`${hit.case_id||'文献'} · ${hit.paper_title}`),hit.search_match&&h('small',{className:'fl-match'},hit.search_match),
          hit.matched_literals?.length>0&&h('div',{className:'fl-match'},'片段原词  '+hit.matched_literals.join(' · ')),
          hit.local_definitions?.length>0&&h('div',{className:'fl-match'},'本篇缩写候选  '+hit.local_definitions.join(' · ')),
          h('p',null,hit.text),h('small',null,hit.evidence_role==='reference_section'?'参考文献段落：仅用于寻找原论文':'原文片段：需核对宿主、培养条件与实验上下文'),h('button',{className:'btn sm',onClick:()=>readSource(hit.paper_id,hit.start)},'阅读该处原文')))),
        h('div',{className:'fl-section-head'},h('h2',null,searchType==='source'?(query?'原文检索范围':'请输入关键词检索原文'):paper?'这篇文献的抽取记录':'抽取记录'),h('span',null,searchType==='source'?'有限检索候选':resultCount(records,'条')),busy&&h('span',{role:'status'},'读取中…')),
        !busy&&!data?.search_info?.partial&&data?.search_info?.channels?.source!=='identifier'&&records?.total===0&&!data?.source_hits?.length&&h('div',{className:'fl-empty'},'当前条件没有命中。可以减少关键词、清空宿主或精选筛选；无命中不代表没有相关研究。'),
        !busy&&!records?.limited&&records?.total===0&&!!data?.source_hits?.length&&searchType!=='source'&&h('p',{className:'fl-muted'},'没有匹配的提取记录，上方原文候选仍可阅读。'),
        busy&&!data&&h('div',{className:'fl-skeleton'},'正在读取这一页…'),
        h('div',{className:'fl-records'},...(records?.items||[]).map(record=>h(Card,{key:record.record_id,record,onOpen:openRecord,onSave:save}))),
        searchType!=='source'&&records&&h(Pager,{offset:recordOffset,size:20,total:records.total,limited:records.limited,onChange:setRecordOffset,label:'抽取记录分页'}))),
    ),
    !browseMode&&notice&&h('p',{role:'status'},notice),
    detailBusy&&h('p',{role:'status'},'正在校验并读取完整记录…'),
    detail&&h('section',{className:'fl-details',tabIndex:-1,ref:detailRef},h('div',{className:'fl-section-head'},h('h2',null,'完整提取记录'),h('button',{className:'btn sm',onClick:()=>{requestVersion.current++;setDetail(null);}},'关闭记录')),
      h('p',{className:'fl-id'},detail.record_id),h('p',null,detail.caveat),
      h(EvidenceStatus,{status:detail.evidence_status}),
      h('section',{className:'fl-evidence-list','aria-label':'原文引句与提取位置'},h('h3',null,`原文引句与提取位置 · ${count(detail.reported_evidence_count??detail.reported_evidence?.length)} 条`),
        h('p',{className:'fl-muted'},'保留提取时的主张、引句和章节或表图位置。引句属于这条记录，不代表每个字段都已逐项核验。'),
        !detail.reported_evidence?.length&&h('p',null,'这条记录没有可展示的非空原文引句，仍保留原始提取字段和来源追溯。'),
        ...(detail.reported_evidence||[]).map(item=>h('article',{className:'fl-evidence-entry',key:item.evidence_id},
          item.claim&&h('h4',null,text(item.claim)),h('p',{className:'fl-evidence-location'},item.location_label||'未提取章节或表图位置'),
          h('blockquote',null,item.quote),
          item.extraction_metadata&&h('details',{className:'fl-evidence-metadata'},h('summary',null,'提取附注'),h('pre',null,JSON.stringify(item.extraction_metadata,null,2))),
          h('button',{className:'btn sm',disabled:!!evidenceBusy,onClick:()=>readEvidence(item.evidence_id)},evidenceBusy===item.evidence_id?'正在核对原文…':'核对这条引句的原文')))),
      evidenceResult&&h('div',{className:'fl-evidence-result',role:'status'},h('strong',null,locationStates[evidenceResult.evidence?.location_status]||'原文定位结果'),
        h('p',null,evidenceResult.evidence?.verified?'已找到对应原文，下面展示来源文件中的实际文字；定位不等于科学结论验收。':evidenceResult.source?'下方是按记录所报位置找到的候选原文，尚未确认它对应这条引句。':'保留现有引句和提取位置；可从论文入口继续阅读原文。')),
      h('h3',null,'原始提取字段'),
      h('div',{className:'fl-table-wrap'},h('table',null,h('thead',null,h('tr',null,h('th',null,'原始字段'),h('th',null,'提取值'))),h('tbody',null,...(detail.rows||[]).map((row,i)=>h('tr',{key:row.path||row.field_path||i},h('th',null,row.path||row.field_path||row.label),h('td',null,text(row.value))))))),
      h(Assessment,{detail})),
    source?.state==='found'&&h('section',{className:'fl-source'},h('div',{className:'fl-section-head'},h('h2',null,'已校验来源文件的原文'),h('button',{className:'btn sm',onClick:()=>setSource(null)},'关闭原文')),
      h('p',null,`${source.passage.title} · 第${source.passage.line_start}–${source.passage.line_end}行`),h('pre',null,source.passage.text),
      source.next_start!=null&&h('button',{className:'btn sm',disabled:sourceBusy,onClick:()=>readSource(source.passage.paper_id,source.next_start)},'继续阅读下一段')),
    h('footer',{className:'fl-version'},'本次浏览固定数据版本 ',h('code',null,pin.slice(0,16)),'；更新版本前不会混入其他发布的数据。'));
}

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
