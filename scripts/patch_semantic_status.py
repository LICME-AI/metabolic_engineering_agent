"""Keep the imported admin status copy aligned with local and cloud retrieval lanes."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / 'metabolic-agent/frontend/dist/assets/Admin-MUaxgPsh.js'
PATCHES = [
    ('children:"向量服务"', 'children:y.semantic?.enabled?"Neo4j 语义检索":"云端样例向量服务"'),
    ('y.embed_key_set?s.jsx("span",{className:"tag ok",children:"已配置"}):s.jsx("span",{className:"tag bad",children:"未配置"})',
     'y.semantic?.enabled?s.jsx("span",{className:"tag "+(y.semantic.verified?"ok":"bad"),children:y.semantic.verified?"已核验":"待核验"}):y.embed_key_set?s.jsx("span",{className:"tag ok",children:"已配置"}):s.jsx("span",{className:"tag bad",children:"未配置"})'),
    ('children:y.embed_model', 'children:y.semantic?.enabled?y.semantic.model:y.embed_model'),
    ('!y.embed_key_set&&s.jsxs("div",{className:"banner mute"',
     '!y.embed_key_set&&!(y.semantic?.verified)&&s.jsxs("div",{className:"banner mute"'),
    ('"没配向量服务的密钥,检索只用全文匹配,不影响使用。"',
     'y.semantic?.enabled?"本地语义检索需要重新核验版本或配置，请查看后端状态。":"云端样例向量服务未配置，样例检索仍可使用全文匹配。"'),
]


def main():
    value = ASSET.read_text()
    if 'children:y.retrieval?.vector_enabled===false?"检索方式"' in value:
        print('Non-vector retrieval status supersedes the earlier copy')
        return
    for old, new in PATCHES:
        if new in value:
            continue
        if value.count(old) != 1:
            raise ValueError('Admin status patch target changed or is not unique')
        value = value.replace(old, new, 1)
    ASSET.write_text(value)
    print('Admin status distinguishes local semantic and cloud sample retrieval')


if __name__ == '__main__':
    main()
