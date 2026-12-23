"""Clarify the active non-vector mode in the imported admin build."""
from patch_semantic_status import ASSET, main as semantic_copy

PATCHES = [
    ('children:y.semantic?.enabled?"Neo4j 语义检索":"云端样例向量服务"',
     'children:y.retrieval?.vector_enabled===false?"检索方式":y.semantic?.enabled?"Neo4j 语义检索":"云端样例向量服务"'),
    ('y.semantic?.enabled?s.jsx("span",{className:"tag "+(y.semantic.verified?"ok":"bad"),children:y.semantic.verified?"已核验":"待核验"}):y.embed_key_set?',
     'y.retrieval?.vector_enabled===false?s.jsx("span",{className:"tag ok",children:"非向量"}):y.semantic?.enabled?s.jsx("span",{className:"tag "+(y.semantic.verified?"ok":"bad"),children:y.semantic.verified?"已核验":"待核验"}):y.embed_key_set?'),
    ('children:y.semantic?.enabled?y.semantic.model:y.embed_model',
     'children:y.retrieval?.vector_enabled===false?(y.retrieval.corpus?.verified?"实体 · 关键词 · 原文":"实体 · 关键词"):y.semantic?.enabled?y.semantic.model:y.embed_model'),
    ('!y.embed_key_set&&!(y.semantic?.verified)&&s.jsxs("div",{className:"banner mute"',
     'y.retrieval?.vector_enabled!==false&&!y.embed_key_set&&!(y.semantic?.verified)&&s.jsxs("div",{className:"banner mute"'),
]


def main():
    value = ASSET.read_text()
    if all(new in value for old, new in PATCHES):
        print('Non-vector retrieval status already applied')
        return
    semantic_copy()
    value = ASSET.read_text()
    for old, new in PATCHES:
        if new in value:
            continue
        if value.count(old) != 1:
            raise ValueError('Imported retrieval status target changed')
        value = value.replace(old, new, 1)
    ASSET.write_text(value)
    print('Admin status displays the configured non-vector retrieval mode')


if __name__ == '__main__':
    main()
