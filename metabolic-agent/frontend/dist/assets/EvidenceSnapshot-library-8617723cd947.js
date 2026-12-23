const display=value=>value==null||value===''?'未提取':typeof value==='object'?JSON.stringify(value):String(value);
function element(tag,text,className){const node=document.createElement(tag);if(text!=null)node.textContent=text;if(className)node.className=className;return node;}
export async function openSavedEvidence(identity){
  const previous=document.activeElement;const sheet=element('dialog',null,'fl-saved-sheet');sheet.setAttribute('aria-labelledby','fl-saved-title');
  const header=element('header',null,'fl-section-head');const title=element('h2','已收藏的证据快照');title.id='fl-saved-title';const close=element('button','关闭','btn sm');close.type='button';close.onclick=()=>sheet.close();header.append(title,close);sheet.append(header);
  const body=element('div','正在读取收藏…','fl-saved-body');body.setAttribute('aria-live','polite');sheet.append(body);
  sheet.addEventListener('close',()=>{sheet.remove();previous?.focus();},{once:true});document.body.append(sheet);sheet.showModal();
  if(!document.querySelector('link[data-full-library]')){const css=element('link');css.rel='stylesheet';css.href='/assets/library-8617723cd947.css';css.dataset.fullLibrary='true';document.head.append(css);}
  try{
    const response=await fetch('/api/evidence/'+encodeURIComponent(identity)+'/snapshot',{credentials:'include',cache:'no-store'});if(!response.ok)throw Error('收藏暂时无法读取，请关闭后重试。');
    const item=await response.json();const snapshot=item.snapshot||{};body.textContent='';
    body.append(element('h3',item.title||snapshot.paper_title||snapshot.title||'已收藏条目'),element('p','内容按收藏时保存，未从当前知识版本重新查询。自动提取与身份映射不等于独立科学验收。','fl-caveat'));
    const version=snapshot._knowledge_release_id;body.append(element('p',version?'收藏版本 '+version:'此历史收藏未保存完整版本标识，以下仅展示已有快照。','fl-version'));
    let rows=snapshot.rows;
    if(!rows?.length)rows=[['宿主',snapshot.host],['菌株',snapshot.strain],['产物',snapshot.product],['改造',snapshot.modifications],['测量',snapshot.measurements],['名称',snapshot.name],['类型',snapshot.type]].filter(([,value])=>value!=null).map(([label,value])=>({label,value}));
    const table=element('table');const head=element('tr');head.append(element('th','字段'),element('th','收藏的值'));table.append(head);
    for(const row of rows){const line=element('tr');line.append(element('th',row.label||row.path),element('td',display(row.value)));table.append(line);}
    body.append(table);
    if(snapshot.evidence_status?.messages?.length){body.append(element('h3','收藏时的证据数据状态'));for(const message of snapshot.evidence_status.messages)body.append(element('p',message));}
    if(snapshot.reported_evidence?.length){body.append(element('h3','收藏时的原文引句与位置'));for(const entry of snapshot.reported_evidence){if(entry.claim)body.append(element('h4',display(entry.claim)));body.append(element('p',entry.location_label||display(entry.source_location)),element('blockquote',entry.quote));}}
    if(snapshot.normalization?.length){body.append(element('h3','收藏时的身份映射'));const list=element('ul');for(const entry of snapshot.normalization)list.append(element('li',`${display(entry.raw_name)} → ${display(entry.canonical_name)} · ${display(entry.reference_id||entry.canonical_id)} · ${display(entry.status)}`));body.append(list);}
    if(item.note)body.append(element('h3','备注'),element('p',item.note));
  }catch(error){body.textContent=error.message;body.setAttribute('role','alert');}
}
