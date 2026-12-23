"""Apply the minimal maintained copy patch to the imported frontend distribution."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / 'metabolic-agent/frontend/dist/assets/Knowledge-BTAX4Fzf.js'
PATCHES = [
    ('title:"知识库",sub:m?', 'title:(h.data?.dataset?.label||"知识库"),sub:m?'),
    ('`${m.papers} 篇文献 ·', '`${h.data?.dataset?"精选展示 · ":""}${m.papers} 篇文献 ·'),
    ('e.source==="kegg"?"KEGG":"文献提及"',
     'e.source==="kegg"?"KEGG":e.source==="reference"?"权威实体":e.source==="literature"?"来源范围实体":"文献提及"'),
]


def main():
    value = ASSET.read_text()
    for old, new in PATCHES:
        if old in value:
            if value.count(old) != 1:
                raise ValueError('Frontend patch target is not unique')
            value = value.replace(old, new, 1)
        elif new not in value:
            raise ValueError('Frontend version changed; review copy patch')
    ASSET.write_text(value)
    print('Applied curated library source labels')


if __name__ == '__main__':
    main()
