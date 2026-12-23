"""初始的五个技能。首次启动时写入数据库,之后在管理后台里改(每次保存生成一个新版本)。
内置正文更新后:管理员没动过的技能(只有"初始版本"那一版)会自动升到新正文,动过的不碰。"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Skill, SkillVersion

SEED: list[dict[str, str]] = [
    {
        "name": "kb-retrieval", "title": "知识检索",
        "description": "回答涉及具体文献、菌株、基因改造、产量或培养条件的问题前,用它来规划怎样检索知识库。",
        "content": """# 知识检索

适用:用户问到具体的宿主、产物、基因、改造策略、实验条件或文献结论。

步骤:
1. 先看问的是不是概况("有哪些宿主/产物/论文""各有多少记录")。是的话只用一次 `kb_overview`,不要逐个筛选去数。
2. 其余问题拆成 1–3 个检索意图。知识库原文是英文,把中文术语换成英文关键词,基因名、菌株名、化合物名保持原文写法。
3. 每个意图先用 `kb_search` 查一次(top_k 5 左右)。结果不相关就换同义词或更具体的词再查一次,不要重复同样的词。互不依赖的几次查询可以一次并行发出,但一次不超过 5 个。
4. 需要结构化对比(哪些记录用了某个宿主或基因)时用 `kb_find_records`;想看一条记录每个字段的原文依据用 `kb_get_record`;想知道一个化合物、基因在通路里的位置用 `kb_entity`。本次没有开放这三个工具时(只开了文本检索),改用 `kb_search` 并把 type 设为 experiment_summary。
5. 片段不完整、看不出上下文时,用 `kb_read_source` 把前后二三十行读出来再下结论。
6. 用户说"我收藏的""证据夹里的"时先用 `evidence_list`。
7. 两三轮检索仍然没有,就直接说知识库里没有找到,并说明查过哪些词。工具次数是有上限的,够回答问题就停,不要为了"更全"一直查。

注意:
- 检索分数只是排名,不是可信度。
- 实验记录是"信息不完整、尚未独立科学验收"的候选,空字段是"未提取"。
- 标记为"生成的图像解释"的片段只能当线索。
- 每条事实后面写上工具返回的证据编号,如 [E3]。编号只能用这次对话里工具真实返回过的。
- 几条证据说法不一致时两边都列出来,不要只挑一边。""",
    },
    {
        "name": "paper-reading", "title": "文献阅读",
        "description": "用户想了解某一篇论文做了什么、怎么做的、结论是什么时使用。",
        "content": """# 文献阅读

适用:解读单篇论文,或围绕一篇论文连续追问。

步骤:
1. 先确定是哪一篇。论文编号是 P 加数字,以 `kb_overview` 的论文清单为准;不确定时用 `kb_overview` 看清单,或用 `kb_search` 按标题、关键词定位。
2. 用 `kb_search` 加 `paper` 参数在这篇论文内部检索:研究目标、宿主与底盘、关键改造、主要结果、局限,各查一次即可。
3. 关键结论所在的段落用 `kb_read_source` 读完整,避免断章取义。
4. 按"研究问题 → 做法 → 结果 → 局限与未报告的信息"组织回答,每一点带证据编号。

注意:
- 知识库里有的论文只有原文片段、没有结构化记录(`kb_overview` 的论文清单里实验记录数为 0),这属于正常情况,不要虚构记录。
- 补充材料、PDF 页面文字和正文的来源类型不同,引用时保持工具给出的编号即可。
- 论文没写的内容不要替它补上;可以写"推断:",并说明依据。
- 只读了论文的一部分就下结论时,说明读的是哪几段。""",
    },
    {
        "name": "evidence-compare", "title": "证据比较",
        "description": "需要并排比较多条实验记录或多篇论文的做法、条件、结果时使用。",
        "content": """# 证据比较

适用:"这几种策略哪个更好""不同宿主的做法有什么差别"这一类需要并排比较的问题。

步骤:
1. 明确比较对象和比较维度(宿主、菌株、改造、培养条件、测量指标、对照)。对象不清楚时先用 `ask_user_question` 让用户选。
2. 用 `kb_find_records` 或 `kb_search` 找到候选记录,再对每条用 `kb_get_record` 取出已提取字段和原文依据。
3. 用表格呈现:一行一条记录,列是比较维度。字段为空写"未提取",不要留白,也不要写 0。
4. 表格之后分开写两段:"证据直接支持的结论"和"推断"。

比较的规矩:
- 只有测量指标相同、单位相同、对照明确时才能比大小;否则只描述各自报道了什么。
- 一条记录里的多个改造是一个组合,不能拆开当作各自的独立效果。
- 没有核实对照的记录,不能说"提高了多少倍"。
- 指出信息缺口:哪些维度多数记录都没有提取到。""",
    },
    {
        "name": "table-analysis", "title": "表格分析",
        "description": "用户上传了 Excel、CSV 等数据表并希望统计、对比或作图时使用(任务模式下可运行代码)。",
        "content": """# 表格分析

适用:处理用户上传的数据表(发酵数据、产量表、基因列表等)。

步骤:
1. 用 `material_list` 找到文件,先用 `material_read` 看前面一部分,弄清每一列的含义、单位和缺失情况,再动手。材料很长时返回的末尾会告诉你接着读该传的 offset;文末写着"只提取了前 N 字/前 N 行"的,要告诉用户后面的没读到。
2. 问答模式下只能阅读和口算:给出描述性结论,并说明如需精确统计或作图请切换到任务模式。
3. 任务模式下,材料已放在工作目录的 `inputs/` 里:用 Python(pandas)读取并计算,结果表和图保存到 `outputs/`,文件名用有意义的英文或拼音。
4. 回答里说明:用了哪些列、怎样处理缺失值和异常值、得到了什么;列出生成的文件名。

注意:
- 缺失值不是 0。先报告缺失情况,再决定是剔除还是保留。
- 不要改动 `inputs/` 里的原文件。
- 用 `material_read` 读到的内容用它返回的材料编号标注,如 [M1];用代码从 `inputs/` 里的文件算出来的结果,写明来自哪个文件即可,不要自己编 M 编号。与知识库文献的对比另外用 [E#] 标注。
- 图片材料经 `material_read` 返回的是模型对图的文字转述,不是原图:从里面读出的数值要提醒用户对照原图。""",
    },
    {
        "name": "report-writing", "title": "报告撰写",
        "description": "需要把检索到的证据整理成一份结构化的小结或报告(综述段落、方案依据、组会材料)时使用。",
        "content": """# 报告撰写

适用:用户要一份成文的材料,而不是一问一答。

结构(可按需要增减):
1. 问题与范围:这份材料回答什么,不回答什么。
2. 证据概览:查了哪些论文和记录,各自的信息完整度。
3. 主要发现:每一条发现后面带证据编号;能列表对比的用表格。
4. 信息缺口:知识库里缺什么(例如多数记录没有提取到产量数值)。
5. 推断与建议:明确写"推断",说明依据的是哪几条证据。

写作要求:
- 先检索再动笔,证据不够就少写,不要用常识性的话凑篇幅。
- 数值必须来自工具返回的内容,并带单位和出处。
- 任务模式下把成稿保存到 `outputs/`:用户指定了格式(Word、HTML、Excel 等)就按指定的来,没指定用 Markdown;在回答里只列文件名并说明各是什么,不写完整路径。问答模式下直接在回答里给出全文。
- 结尾不附"参考文献"列表,证据编号就是出处。""",
    },
]


def seed_skills(db: Session) -> None:
    for s in SEED:
        sk = db.scalar(select(Skill).where(Skill.name == s["name"]))
        if sk is None:
            sk = Skill(name=s["name"], title=s["title"], description=s["description"], enabled=True, current_version=1)
            db.add(sk)
            db.flush()
            db.add(SkillVersion(skill_id=sk.id, version=1, content=s["content"], note="初始版本"))
            continue
        # 已经有了:只有管理员一次都没改过(仅有"初始版本"一版)时,才把内置正文的更新带进来
        vers = list(db.scalars(select(SkillVersion).where(SkillVersion.skill_id == sk.id)))
        if len(vers) == 1 and vers[0].note == "初始版本" and vers[0].content.strip() != s["content"].strip():
            db.add(SkillVersion(skill_id=sk.id, version=vers[0].version + 1, content=s["content"], note="内置正文更新"))
            sk.current_version = vers[0].version + 1
    db.commit()


def materialize(db: Session, target: Path, disabled: set[str]) -> list[dict]:
    """把当前启用的技能写成 dsh 能加载的目录结构,返回本次用到的版本(记到运行快照里)。"""
    used = []
    keep = set()
    for sk in db.scalars(select(Skill).where(Skill.enabled.is_(True))):
        if sk.name in disabled:
            continue
        ver = db.scalar(select(SkillVersion).where(SkillVersion.skill_id == sk.id, SkillVersion.version == sk.current_version))
        if ver is None:
            continue
        d = target / sk.name
        d.mkdir(parents=True, exist_ok=True)
        desc = sk.description.replace("\n", " ").replace('"', "'")
        (d / "SKILL.md").write_text(f'---\nname: {sk.name}\ndescription: "{desc}"\n---\n\n{ver.content.strip()}\n', encoding="utf-8")
        keep.add(sk.name)
        used.append({"name": sk.name, "title": sk.title, "version": ver.version})
    for d in target.iterdir() if target.exists() else []:
        if d.is_dir() and d.name not in keep:
            for f in d.glob("*"):
                f.unlink(missing_ok=True)
            d.rmdir()
    return used
