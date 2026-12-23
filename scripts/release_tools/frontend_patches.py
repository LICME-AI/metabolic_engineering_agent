"""Audited exact transformations of the retained compiled React entry points."""

def once(text,before,after):
    if text.count(before)!=1:raise ValueError('Incumbent frontend seam differs; inspect before rebuilding')
    return text.replace(before,after)


def site_model_controls(text, controls):
    """Mount the site action only in the admin instance of the shared model editor."""
    text = once(text, 'return k.useEffect(()=>{l()},[l]),{data:a,reload:()=>l(!0)}',
                'return useModelRefresh(l),k.useEffect(()=>{l()},[l]),{data:a,reload:()=>l(!0)}')
    text = once(text, 'R=a==="mine",B=F=>', 'R=a==="mine",siteChoice=s?.default?.source_id,B=F=>')
    text = once(text, 's?O.length===0&&!c?', '!R&&siteModelSummary(s?.default,N,w),s?O.length===0&&!c?')
    text = once(text, '!R&&r.jsx(lx,{on:F.enabled!==!1,',
                '!R&&siteModelButton(F,siteChoice,N,w),!R&&r.jsx(lx,{disabled:w||F.id===siteChoice,on:F.enabled!==!1,')
    text = once(text, 'onClick:()=>y(F),children:[r.jsx(U,{n:"trash",s:14}),"删除"]',
                'disabled:w||F.id===siteChoice,onClick:()=>y(F),children:[r.jsx(U,{n:"trash",s:14}),"删除"]')
    return controls + '\n' + text


def site_model_admin(text):
    text = once(text, 'label:"默认模型",hint:"回答问题和执行任务用的模型名,要和上面模型服务里的名字一致;留空用服务器默认"',
                'label:"基础模型",hint:"未指定可选模型时用它回答和执行任务。请在下方「可选模型」中切换全站默认。"')
    text = once(text, '点一下填到“默认模型”里', '点一下填到“基础模型”里')
    text = once(text, '留空跟默认模型一样', '留空使用服务端核验设置或基础模型')
    text = once(text, '大家提问时可以在输入框里换着用', '设为默认只影响跟随默认的会话，保留其他模型配置')
    return once(text, 'E("已保存,几秒内对新的提问生效")',
                'i==="model"&&window.dispatchEvent(new Event("ma:models-updated")),E("已保存,几秒内对新的提问生效")')


def chat_pin(text):
    text=once(text,'[E,R]=k.useState(o.draft||""),','[E,R]=k.useState(o.draft||""),kbDraftPin=k.useRef({conversation:a,key:s.key,release:o.knowledge_release_id||null}),')
    text=once(text,'Ze=k.useRef(null);Ze.current=N,','Ze=k.useRef(null);if(kbDraftPin.current.key!==s.key){if(!a||kbDraftPin.current.conversation!==a||o.knowledge_release_id)kbDraftPin.current.release=o.knowledge_release_id||null;kbDraftPin.current.conversation=a;kbDraftPin.current.key=s.key}Ze.current=N,')
    text=once(text,'bt=k.useCallback(async(D,V,J,Re)=>{if(D.trim()){$(!0);try{const oe=', 'bt=k.useCallback(async(D,V,J,Re)=>{if(D.trim()){$(!0);try{const sentDraftRelease=kbDraftPin.current.release;const oe=')
    text=once(text,'mode:J.mode,kb_mode:J.kb_mode,model_id:J.model_id||""});w(','mode:J.mode,kb_mode:J.kb_mode,model_id:J.model_id||"",...(sentDraftRelease?{knowledge_release_id:sentDraftRelease}:{})});w(')
    text=once(text,'Ae.getState().bumpConvs()}catch(oe){ht(oe)}finally{$(!1)}}},[Tt]);','Ae.getState().bumpConvs();if(kbDraftPin.current.conversation===V&&kbDraftPin.current.release===sentDraftRelease)kbDraftPin.current.release=null;return true}catch(oe){ht(oe);return false}finally{$(!1)}}},[Tt]);')
    text=once(text,'bt(o.send,a,{mode:J.mode,kb_mode:J.kb_mode,project_id:J.project_id||"",model_id:J.model_id||""},o.attachments||[]),l(s.pathname,{replace:!0,state:null})','bt(o.send,a,{mode:J.mode,kb_mode:J.kb_mode,project_id:J.project_id||"",model_id:J.model_id||""},o.attachments||[]).then(ok=>{if(ok&&window.location.pathname===s.pathname)l(s.pathname,{replace:!0,state:null})})')
    return once(text,'state:{send:D.trim(),attachments:B}','state:{send:D.trim(),attachments:B,knowledge_release_id:kbDraftPin.current.release}')


def saved_evidence(text,module):
    start='function v(){const r=H.getState().openDrawer;'
    pos=text.index(start);end=text.index('}const $=',pos)
    text=text[:pos]+'function v(){openSavedEvidence(a.id)'+text[end:]
    text=once(text,'onClick:()=>H.getState().openDrawer({type:"record",id:s.record_id})','onClick:()=>openSavedEvidence(s.item_id)')
    return "import {openSavedEvidence} from './"+module+"';\n"+text


def home_evidence(text):
    text=once(text,'r.jsx(hs,{value:((ee=E==null?void 0:E.counts)==null?void 0:ee.field_evidence)||0})',
        'libraryEvidenceValue(E)==null?"未汇总":r.jsx(hs,{value:libraryEvidenceValue(E)})')
    text=once(text,'children:"条字段证据"',
        'title:E?.dataset?.full_library?"按记录中的非空原文引句计数，保留重复提取，不代表逐字段核验":"字段对应的来源证据",children:E?.dataset?.full_library?"条原文引句":"条字段证据"')
    text=once(text,'children:["平均 ",Math.round(te*100),"%"]',
        'children:Q.length?["平均 ",Math.round(te*100),"%"]:"未汇总"')
    text=once(text,'Q.length?r.jsx(ox,{data:Q,size:230,color:"var(--amber)"}):r.jsx(vf,{lines:3})',
        'Q.length?r.jsx(ox,{data:Q,size:230,color:"var(--amber)"}):E?.dataset?.full_library?r.jsx("p",{className:"sub",children:"字段覆盖率尚未汇总"}):r.jsx(vf,{lines:3})')
    return 'function libraryEvidenceValue(overview){return overview?.dataset?.full_library?overview?.counts?.reported_evidence:overview?.counts?.field_evidence;}\n'+text


def legacy_evidence(text):
    text=once(text,'${D(m.field_evidence)} 条字段证据',
        '${h.data?.dataset?.full_library?(m.reported_evidence==null?"未汇总":D(m.reported_evidence)):(m.field_evidence==null?"未汇总":D(m.field_evidence))} 条${h.data?.dataset?.full_library?"原文引句":"字段证据"}')
    text=once(text,'${h.data?.dataset?"精选展示 · ":""}',
        '${h.data?.dataset?.full_library?"全量展示 · ":h.data?.dataset?"精选展示 · ":""}')
    text=once(text,'["field_evidence","字段证据"]',
        '[a.dataset?.full_library?"reported_evidence":"field_evidence",a.dataset?.full_library?"原文引句":"字段证据"]')
    text=once(text,'s.jsx(as,{value:h[e]||0})','h[e]==null?"未汇总":s.jsx(as,{value:h[e]})')
    # Keep the original paper, charts and heat map layout with full-release semantics.
    text=once(text,'["entities","实体"],["assertions","关系断言"]',
        '[ "entities",a.scope_counts?"参考目标":"实体"],a.scope_counts?["measurements","测量"]:["assertions","关系断言"]')
    text=once(text,'a.hosts.slice(0,9).map(e=>({label:e.name,value:e.records}))',
        'a.hosts.slice(0,9).map(e=>({label:e.label||e.name,value:e.records}))')
    text=once(text,'g("/kb?host="+encodeURIComponent(e))',
        'g("/kb?host="+encodeURIComponent(a.hosts.find(t=>t.label===e)?.id||e))')
    text=once(text,'g("/kb?product="+encodeURIComponent(e))',
        'g("/kb?product="+encodeURIComponent(a.products.find(t=>t.name===e)?.id||e))')
    text=once(text,'children:[a.papers.length," 篇"]',
        'children:[a.papers_truncated?"当前显示 "+a.papers.length+" / "+h.papers:a.papers.length," 篇"]')
    text=once(text,'g("/kb?paper="+e.case_id)',
        'g("/kb?paper="+encodeURIComponent(e.case_id||e.paper_id))')
    text=once(text,'children:e.sha_ok?s.jsxs("span",{className:"tag ok"',
        'children:e.verified_on_import!=null?s.jsx("span",{className:"tag "+(e.verified_on_import?"ok":""),children:e.verified_on_import?"入库已核":"未收录全文"}):e.sha_ok?s.jsxs("span",{className:"tag ok"')
    text=once(text,'向量检索还没有启用(没有配置向量服务的密钥),现在用全文匹配。配置后会自动建立索引,不影响已有功能。',
        '按原文、文献记录和名称检索。全文覆盖以实际收录为准。')
    text=once(text,'p?p.columns.map((e,n)=>','p?p.field_coverage||p.columns.map((e,n)=>')
    text=once(text,'children:"哪类字段最缺"','children:p?.field_coverage?"全库字段未提取比例":"分组字段未提取比例"')
    # Keep one read slot available for other page and agent requests.
    text=once(text,'o=t.records.slice(0,30),u=await Promise.all(o.map(f=>C.get("/api/kb/records/"+F(f.record_id)).catch(()=>null)));',
        'o=t.records.slice(0,20),u=[];for(const f of o)u.push(await C.get("/api/kb/records/"+F(f.record_id)));')
    text=once(text,' 条记录,这里显示信息最多的前 ',' 条记录，当前展示前 ')
    text=once(text,'r.rec.rows.filter(t=>z(t.path,r.g)).length','r.rec.rows.filter(t=>z(t.path||t.field_path||"",r.g)).length')
    text=once(text,'r.rec.rows.filter(t=>z(t.path,r.g)).slice','r.rec.rows.filter(t=>z(t.path||t.field_path||"",r.g)).slice')
    text=once(text,'total:t.records.length,rows:u.filter(Boolean)','total:t.record_count??t.records.length,rows:u.filter(Boolean)')
    text=once(text,'k=>z(k.path,o)','k=>z(k.path||k.field_path||"",o)')
    text=once(text,'k=>k.status==="supported");return f.some','k=>k.status==="supported"||k.status==="reported");return f.some')
    text=once(text,'u.status==="missing"&&(t[','(u.status==="missing"||u.status==="not_extracted")&&(t[')
    return text
