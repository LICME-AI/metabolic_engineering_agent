"""Display completeness checks; field population is not scientific acceptance."""
from ..kb import labels as L
from .profile import known

CONDITIONS = ('carbon_source', 'medium', 'temperature', 'ph', 'duration', 'aeration', 'nitrogen_source')


def condition_known(key, value):
    if key in {'temperature', 'ph', 'duration'} and isinstance(value, dict):
        return known(value.get('value'))
    return known(value)


def completeness(fields):
    leaves = list(L.iter_leaves(fields))
    present = sum(L.is_known(value) for _, value in leaves)
    conditions = (fields.get('biological_context') or {}).get('culture_conditions') or {}
    coverage = L.coverage_of(fields)
    return {'known_leaves': present, 'total_leaves': len(leaves),
            'known_fraction': present / len(leaves) if leaves else 0,
            'coverage_groups': sum(coverage.values()), 'coverage': coverage,
            'condition_groups': sum(condition_known(key, conditions.get(key)) for key in CONDITIONS)}


def admitted(metrics, policy):
    return (metrics['coverage_groups'] >= policy['min_coverage_groups']
            and metrics['condition_groups'] >= policy['min_condition_groups']
            and metrics['known_fraction'] >= policy['min_known_fraction'])
