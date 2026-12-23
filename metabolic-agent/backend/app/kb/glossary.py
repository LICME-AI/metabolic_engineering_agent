"""中文检索词 → 英文关键词。知识库原文是英文,没有向量检索时,中文提问靠这张表转成英文词再做文本检索。
只收常见的代谢工程用语;查不到的词不处理(有向量检索时由多语言向量模型兜底)。"""
from __future__ import annotations

TERMS: dict[str, list[str]] = {
    # 宿主
    "酿酒酵母": ["Saccharomyces cerevisiae", "yeast"],
    "酵母": ["yeast", "Saccharomyces cerevisiae"],
    "毕赤酵母": ["Pichia pastoris"],
    "解脂耶氏酵母": ["Yarrowia lipolytica"],
    "大肠杆菌": ["Escherichia coli", "E. coli"],
    "蓝细菌": ["cyanobacteria", "Synechococcus elongatus"],
    "蓝藻": ["cyanobacteria", "Synechococcus"],
    "聚球藻": ["Synechococcus elongatus"],
    "链霉菌": ["Streptomyces"],
    "根瘤菌": ["Sinorhizobium meliloti"],
    "本氏烟草": ["Nicotiana benthamiana"],
    "烟草": ["Nicotiana benthamiana"],
    "枯草芽孢杆菌": ["Bacillus subtilis"],
    "谷氨酸棒杆菌": ["Corynebacterium glutamicum"],
    "宿主": ["host", "strain"],
    "底盘": ["chassis", "host"],
    "菌株": ["strain"],
    # 产物与代谢物
    "脂肪酸": ["fatty acid", "free fatty acids"],
    "游离脂肪酸": ["free fatty acids", "FFA"],
    "脂肪醇": ["fatty alcohols"],
    "烷烃": ["alkanes"],
    "丙烷": ["propane"],
    "庚烷": ["heptane"],
    "生物燃料": ["biofuels"],
    "油脂化学品": ["oleochemicals"],
    "油脂": ["lipid", "oleochemicals"],
    "异戊二烯": ["isoprene"],
    "萜类": ["terpenoid", "terpene"],
    "萜": ["terpenoid", "terpene"],
    "红没药烯": ["bisabolene"],
    "虾青素": ["astaxanthin"],
    "类胡萝卜素": ["carotenoid"],
    "齐墩果酸": ["oleanolic acid"],
    "生长激素": ["human growth hormone", "rHGH"],
    "乙酰辅酶a": ["acetyl-CoA"],
    "乙酰辅酶A": ["acetyl-CoA"],
    "丙二酰辅酶a": ["malonyl-CoA"],
    "丙二酰辅酶A": ["malonyl-CoA"],
    "丙酮酸": ["pyruvate"],
    "磷酸烯醇式丙酮酸": ["phosphoenolpyruvate", "PEP"],
    "葡萄糖": ["glucose"],
    "木糖": ["xylose"],
    "甘油": ["glycerol"],
    "乙醇": ["ethanol"],
    "聚酮": ["polyketide"],
    "天然产物": ["natural product"],
    "次级代谢产物": ["secondary metabolite"],
    "蛋白": ["protein"],
    "产物": ["product"],
    # 操作与元件
    "敲除": ["knockout", "deletion"],
    "缺失": ["deletion"],
    "过表达": ["overexpression"],
    "异源表达": ["heterologous expression"],
    "表达": ["expression"],
    "敲低": ["knockdown", "repression"],
    "抑制": ["repression", "inhibition"],
    "突变": ["mutation", "mutant"],
    "定向进化": ["directed evolution"],
    "启动子": ["promoter"],
    "质粒": ["plasmid", "vector"],
    "载体": ["vector", "plasmid"],
    "拷贝数": ["copy number"],
    "基因簇": ["gene cluster"],
    "基因": ["gene"],
    "酶": ["enzyme"],
    "硫酯酶": ["thioesterase"],
    "脱羧酶": ["decarboxylase"],
    "还原酶": ["reductase"],
    "合酶": ["synthase"],
    "通路": ["pathway"],
    "途径": ["pathway"],
    "代谢流": ["flux"],
    "通量": ["flux"],
    "辅因子": ["cofactor", "NADPH"],
    "前体": ["precursor"],
    "改造": ["engineering", "modification"],
    "策略": ["strategy"],
    # 条件与指标
    "产量": ["titer", "production", "yield"],
    "滴度": ["titer"],
    "得率": ["yield"],
    "生产强度": ["productivity"],
    "碳源": ["carbon source"],
    "氮源": ["nitrogen source"],
    "培养基": ["medium"],
    "培养条件": ["culture conditions", "cultivation"],
    "发酵": ["fermentation"],
    "补料分批": ["fed-batch"],
    "摇瓶": ["shake flask"],
    "温度": ["temperature"],
    "光照": ["light"],
    "对照": ["control"],
    "野生型": ["wild type", "wild-type"],
    "提高": ["increase", "improved"],
    "降低": ["decrease", "reduced"],
    "动力学模型": ["kinetic model"],
    "代谢模型": ["metabolic model"],
    "基因组挖掘": ["genome mining", "genomic mining"],
}

# 长词优先匹配,避免"酿酒酵母"只命中"酵母"
_ORDER = sorted(TERMS, key=len, reverse=True)


def expand(query: str) -> list[str]:
    """返回查询里出现的中文术语对应的英文短语(去重,保持出现顺序)。"""
    rest = query
    out: list[str] = []
    for term in _ORDER:
        if term in rest:
            rest = rest.replace(term, " ")
            for en in TERMS[term]:
                if en not in out:
                    out.append(en)
    return out
