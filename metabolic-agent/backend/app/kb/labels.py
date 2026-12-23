"""记录字段树的中文标签、叶子遍历和字段覆盖分组。"""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

# 不属于实验内容的元字段,不计入已知/总叶子数
SKIP_TOP = {"case_id", "case_type", "created_at", "updated_at", "evidence_spans", "validation_status", "version", "source"}

_IDX = re.compile(r"\[\d+\]")

LABELS: dict[str, str] = {
    "biological_context.host": "宿主",
    "biological_context.host.organism": "宿主物种",
    "biological_context.host.strain": "菌株",
    "biological_context.host.genotype": "基因型",
    "biological_context.host.taxonomy_id": "分类号",
    "biological_context.target_product": "目标产物",
    "biological_context.target_product.compound_name": "目标产物",
    "biological_context.target_product.compound_id": "产物编号",
    "biological_context.target_product.product_type": "产物类型",
    "biological_context.culture_conditions": "培养条件",
    "biological_context.culture_conditions.aeration": "通气",
    "biological_context.culture_conditions.carbon_source": "碳源",
    "biological_context.culture_conditions.nitrogen_source": "氮源",
    "biological_context.culture_conditions.medium": "培养基",
    "biological_context.culture_conditions.duration": "培养时长",
    "biological_context.culture_conditions.duration.value": "培养时长",
    "biological_context.culture_conditions.duration.unit": "培养时长单位",
    "biological_context.culture_conditions.temperature": "温度",
    "biological_context.culture_conditions.temperature.value": "温度",
    "biological_context.culture_conditions.temperature.unit": "温度单位",
    "biological_context.culture_conditions.ph": "pH",
    "biological_context.culture_conditions.ph.value": "pH",
    "biological_context.culture_conditions.ph.unit": "pH 单位",
    "biological_context.culture_conditions.other_conditions[]": "其他条件",
    "genetic_modifications": "遗传改造",
    "genetic_modifications[]": "遗传改造",
    "genetic_modifications[].gene_name": "基因",
    "genetic_modifications[].gene_id": "基因编号",
    "genetic_modifications[].ko_id": "KO 编号",
    "genetic_modifications[].operation": "操作",
    "genetic_modifications[].rationale": "改造理由",
    "genetic_modifications[].operation_details.method": "操作方法",
    "genetic_modifications[].operation_details.promoter": "启动子",
    "genetic_modifications[].operation_details.vector": "载体",
    "genetic_modifications[].operation_details.copy_number": "拷贝数",
    "measurements": "测量",
    "measurements[]": "测量",
    "measurements[].parameter": "测量参数",
    "measurements[].value": "测量值",
    "measurements[].unit": "单位",
    "measurements[].time_point": "时间点",
    "measurements[].standard_deviation": "标准差",
    "measurements[].replicate_count": "重复数",
    "measurements[].measurement_method": "测量方法",
    "comparisons": "对照比较",
    "comparisons.control": "对照",
    "comparisons.control.strain": "对照菌株",
    "comparisons.control.genotype": "对照基因型",
    "comparisons.control.description": "对照描述",
    "comparisons.effect_size": "效应量",
    "comparisons.fold_change": "倍数变化",
    "comparisons.percent_change": "百分比变化",
    "comparisons.p_value": "P 值",
    "comparisons.statistical_significance": "统计显著性",
    "outcome": "结果",
    "outcome.description": "结果描述",
    "outcome.status": "结果状态",
    "outcome.qualitative_outcome": "定性结果",
    "outcome.quantitative_outcome": "定量结果",
    "outcome.quantitative_outcome.parameter": "定量结果参数",
    "outcome.quantitative_outcome.unit": "定量结果单位",
    "outcome.quantitative_outcome.engineered_value": "改造后数值",
    "outcome.quantitative_outcome.control_value": "对照数值",
    "outcome.unexpected_observations": "意外观察",
    "lessons_learned": "经验总结",
}

OPERATION_LABELS = {
    "knockout": "敲除",
    "overexpression": "过表达",
    "heterologous_expression": "异源表达",
    "knockdown": "敲低",
    "deletion": "缺失",
    "mutation": "突变",
    "insertion": "插入",
    "promoter_replacement": "启动子替换",
}

# 字段覆盖分组:(key, 中文, 规范化路径前缀)
COVERAGE_GROUPS: list[tuple[str, str, tuple[str, ...]]] = [
    ("host", "宿主", ("biological_context.host.organism",)),
    ("strain", "菌株", ("biological_context.host.strain", "biological_context.host.genotype")),
    ("product", "产物", ("biological_context.target_product.",)),
    ("gene", "基因", ("genetic_modifications[].gene_name", "genetic_modifications[].gene_id", "genetic_modifications[].ko_id")),
    ("operation", "操作", ("genetic_modifications[].operation",)),
    ("conditions", "培养条件", ("biological_context.culture_conditions.",)),
    ("measurement", "测量", ("measurements[].",)),
    ("comparison", "对照比较", ("comparisons.",)),
    ("outcome", "结果", ("outcome.",)),
]


def norm_path(path: str) -> str:
    return _IDX.sub("[]", path)


def label_for(path: str) -> str:
    """带序号的中文标签,如 genetic_modifications[1].gene_name -> 遗传改造 #2 · 基因。"""
    np_ = norm_path(path)
    base = LABELS.get(np_)
    if base is None:
        # 逐级回退到父路径
        parts = np_.split(".")
        while parts and base is None:
            parts.pop()
            base = LABELS.get(".".join(parts))
        base = (base + " · " if base else "") + path.rsplit(".", 1)[-1]
    m = re.match(r"(genetic_modifications|measurements)\[(\d+)\]", path)
    if m:
        group = "改造" if m.group(1) == "genetic_modifications" else "测量"
        return f"{group} #{int(m.group(2)) + 1} · {base}"
    m = re.search(r"other_conditions\[(\d+)\]", path)
    if m:
        return f"{base} #{int(m.group(1)) + 1}"
    return base


def is_known(v: Any) -> bool:
    return v is not None and v != "" and v != [] and v != {}


def iter_leaves(fields: dict | None) -> Iterator[tuple[str, Any]]:
    """遍历实验内容叶子,产出 (路径, 值)。空列表/空字典算作一个空叶子。"""
    def walk(v: Any, path: str):
        if isinstance(v, dict):
            if not v:
                yield path, None
            for k, x in v.items():
                yield from walk(x, f"{path}.{k}" if path else k)
        elif isinstance(v, list):
            if not v:
                yield path, None
            for i, x in enumerate(v):
                yield from walk(x, f"{path}[{i}]")
        else:
            yield path, v

    for k, v in (fields or {}).items():
        if k in SKIP_TOP:
            continue
        yield from walk(v, k)


def coverage_of(fields: dict | None) -> dict[str, bool]:
    known = [norm_path(p) for p, v in iter_leaves(fields) if is_known(v)]
    return {key: any(p.startswith(pre) or p == pre.rstrip(".") for p in known for pre in prefixes)
            for key, _, prefixes in COVERAGE_GROUPS}
