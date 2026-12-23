"""Build a versioned React route using the incumbent runtime; preserve all old assets."""
import argparse,hashlib,json,re
from pathlib import Path
from release_tools.frontend_patches import chat_pin,saved_evidence,home_evidence,legacy_evidence
from release_tools.frontend_patches import site_model_admin, site_model_controls


def build(root):
    frontend=root/'metabolic-agent/frontend';dist=frontend/'dist';assets=dist/'assets';source=frontend/'library'
    incumbent=source/'incumbent.json'
    if incumbent.exists():original=json.loads(incumbent.read_bytes())['index_html']
    else:
        original=(dist/'index.html').read_text();incumbent.write_text(json.dumps({'index_html':original},ensure_ascii=False,indent=2)+'\n')
    entry=re.search(r'/assets/(index-[^" ]+\.js)',original)[1]
    marker=entry.split('-httpcompat-',1)[1][:-3]
    modules={p.name:p.read_text() for p in assets.glob('*-httpcompat-'+marker+'.js')}
    knowledge=next(name for name in modules if name.startswith('Knowledge-'))
    script=(source/'KnowledgeFull.js').read_text()+'\n'+(source/'Audited.js').read_text();style=(source/'library.css').read_text();snapshot=(source/'EvidenceSnapshot.js').read_text()
    patches=(root/'scripts/release_tools/frontend_patches.py').read_text()
    controls = (source/'SiteDefault.js').read_text()
    digest=hashlib.sha256((script+style+snapshot+patches+controls+''.join(name+modules[name] for name in sorted(modules))).encode()).hexdigest()[:12]
    mapping={name:name.replace('-httpcompat-'+marker,'-library-'+digest) for name in modules}
    legacy='Knowledge-legacy-library-'+digest+'.js';css='library-'+digest+'.css'
    def remap(text):
        for old,new in mapping.items():text=text.replace(old,new)
        return text
    output={mapping[name]:remap(text) for name,text in modules.items()}
    output[mapping[entry]]=home_evidence(chat_pin(output[mapping[entry]]))
    admin = next(name for name in modules if name.startswith('Admin-'))
    output[mapping[admin]] = site_model_admin(output[mapping[admin]])
    output[mapping[entry]] = site_model_controls(output[mapping[entry]], controls)
    evidence=next(name for name in modules if name.startswith('Evidence-'))
    sheet='EvidenceSnapshot-library-'+digest+'.js'
    output[mapping[evidence]]=saved_evidence(output[mapping[evidence]],sheet)
    output[sheet]=snapshot.replace('__CSS_ASSET__','/assets/'+css)
    output[legacy]=legacy_evidence(remap(modules[knowledge]))
    output[mapping[knowledge]]=script.replace('__ROOT_MODULE__','./'+mapping[entry]).replace('__LEGACY_MODULE__','./'+legacy).replace('__CSS_ASSET__','/assets/'+css)
    output[css]=style
    for name,text in output.items():
        path=assets/name
        if path.exists() and path.read_text()!=text:raise ValueError('Versioned asset collision')
        if not path.exists():path.write_text(text)
    (dist/'index.html').write_text(remap(original))
    manifest={'version':digest,'entry':mapping[entry],'knowledge':mapping[knowledge],'legacy':legacy,'css':css,
        'files':{name:hashlib.sha256(text.encode()).hexdigest() for name,text in output.items()}}
    (source/'release.json').write_text(json.dumps(manifest,indent=2)+'\n');return manifest


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1]);args=parser.parse_args()
    result=build(args.root);print(json.dumps({'frontend_release':result['version'],'new_assets':len(result['files'])}))
