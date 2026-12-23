import {r as React,h as useNavigate,u as useSearchParams} from '__ROOT_MODULE__';
import OriginalKnowledge from '__LEGACY_MODULE__';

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
  const link=document.createElement('link');link.rel='stylesheet';link.href='__CSS_ASSET__';link.dataset.fullLibrary='true';document.head.appendChild(link);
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
