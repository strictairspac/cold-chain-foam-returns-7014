from .fitting import Need, integer, label, suitability


def apply(command, payload, records, policy, context):
    key = label(payload.get('id'))
    item = next((row for row in records if row['id'] == key), None)
    if item is None:
        raise ValueError('Unknown foam lot')
    revision = integer(payload.get('revision'), 1, 1000000)
    if revision != item['revision']:
        raise ValueError('Lot revision mismatch')
    updated = {**item, 'revision': revision + 1}
    if command == 'quarantine_lot':
        if item['status'] != 'available':
            raise ValueError('Lot already isolated')
        reason = label(payload.get('reason')).strip()
        if len(reason) < 3:
            raise ValueError('Isolation justification required')
        updated.update(status='quarantined', reason=reason)
    elif command == 'clear_inspection':
        if item['status'] != 'quarantined':
            raise ValueError('Isolated lot required')
        inspected = integer(payload.get('inspected'), 1, 100000)
        expires = integer(payload.get('expires'), 1, 100000)
        if inspected <= item['inspected'] or expires <= inspected:
            raise ValueError('Inspection must be newer with valid expiry')
        proof = label(payload.get('proof'))
        esd = payload.get('esd')
        if esd not in ('verified','unknown'):
            raise ValueError('Release requires passing inspection')
        updated.update(status='available', inspected=inspected, expires=expires, esd=esd, proof=proof)
    elif command == 'allocate_foam':
        need = Need.parse(payload.get('need', {}), policy)
        reason, candidate = suitability(need, item, policy)
        if candidate is None:
            raise ValueError('Allocation blocked: ' + reason)
        updated['quantity'] -= need.quantity
        updated['allocation'] = label(payload.get('receipt'))
    else:
        raise ValueError('Unknown lot operation')
    return {'changes': [updated], 'response': {'id': key, 'revision': revision + 1,
                                               'status':updated['status'], 'quantity': updated['quantity']}}
