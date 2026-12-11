from dataclasses import dataclass


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError('Invalid count or day')
    return value


def dimensions(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError('Provide three internal dimensions')
    return tuple(integer(size, 1, 10000) for size in value)


def label(value):
    if not isinstance(value, str) or not value or len(value) > 100:
        raise ValueError('Invalid label')
    return value


@dataclass(frozen=True)
class Need:
    profile: str
    dimensions: tuple
    quantity: int
    zone: str
    esd_required: bool
    day: int

    @classmethod
    def parse(cls, query, policy):
        profile = label(query.get('profile'))
        if profile not in policy['families']:
            raise ValueError('Unknown optic profile')
        protection = query.get('esd_required')
        if type(protection) is not bool:
            raise ValueError('ESD requirement must be boolean')
        return cls(profile, dimensions(query.get('dimensions')), integer(query.get('quantity'), 1, 10000),
                   label(query.get('zone')), protection, integer(query.get('day'), 1, 100000))


def recall(need, row, policy):
    routes = []
    if row['profile'] == need.profile:
        routes.append('exact_profile')
    if need.profile in row['compatible']:
        routes.append('certified_adapter')
    if row['family'] == policy['families'][need.profile]:
        routes.append('family_geometry')
    return routes


def suitability(need, row, policy):
    if row.get('status') != 'available':
        return 'quarantined', None
    try:
        key = label(row['id'])
        label(row['zone'])
        label(row['profile'])
        label(row['family'])
        if not isinstance(row['compatible'], list) or any(not isinstance(v, str) for v in row['compatible']):
            raise ValueError('Malformed compatibility')
        dim = dimensions(row['dimensions'])
        quantity = integer(row['quantity'], 0, 10000)
        inspected = integer(row['inspected'], 1, 100000)
        expires = integer(row['expires'], 1, 100000)
        esd = row['esd']
        if esd not in ('verified', 'unknown', 'failed'):
            raise ValueError('Unknown ESD state')
        routes = recall(need, row, policy)
    except (KeyError, ValueError, TypeError):
        return 'invalid_lot', None
    if not routes:
        return 'unrelated', None
    if quantity < need.quantity:
        return 'insufficient_quantity', None
    if inspected > need.day or need.day - inspected > policy['max_inspection_age'] or need.day >= expires:
        return 'inspection_expired', None
    if esd == 'failed' or (need.esd_required and esd != 'verified'):
        return 'esd_not_confirmed', None
    gaps = [cavity - size for cavity, size in zip(dim, need.dimensions)]
    if any(not 0 <= value <= policy['max_clearance'] for value in gaps):
        return 'geometry_outside_clearance', None
    weight = {'exact_profile': 3, 'certified_adapter': 2, 'family_geometry': 1}
    rank = (max(weight[route] for route in routes), row['zone'] == need.zone,
            esd == 'verified', -sum(gaps), inspected)
    item = {'id': key, 'zone': row['zone'], 'routes': routes, 'remaining': quantity,
            'clearances': gaps, 'esd': esd, 'inspected': inspected, 'expires': expires}
    return None, (rank, item)
