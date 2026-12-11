from .fitting import Need, suitability


def evaluate(query, records, policy, context):
    need = Need.parse(query, policy)
    eligible = []
    reasons = {}
    for row in records:
        reason, candidate = suitability(need, row, policy)
        if candidate:
            eligible.append(candidate)
        else:
            reasons[str(row.get('id'))] = reason
    eligible.sort(key=lambda pair: (tuple(-int(value) for value in pair[0]), pair[1]['id']))
    return {'items': [item for _, item in eligible], 'rejected': reasons,
            'status': 'ready' if eligible else 'inspection_or_supply_needed'}
