"""Audited exact transformations of the retained compiled React entry points."""

def once(text,before,after):
    if text.count(before)!=1:raise ValueError('Incumbent frontend seam differs; inspect before rebuilding')
    return text.replace(before,after)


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
    return once(text,'s.jsx(as,{value:h[e]||0})','h[e]==null?"未汇总":s.jsx(as,{value:h[e]})')
