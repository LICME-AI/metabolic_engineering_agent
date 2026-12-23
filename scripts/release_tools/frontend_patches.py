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
