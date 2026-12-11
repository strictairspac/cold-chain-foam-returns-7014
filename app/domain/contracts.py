PROFILE = {'title': '澜壳回运·光学泡棉回收召回',
 'direction': '多路归还批次检索与隔离',
 'summary': '光学展具租赁团队回收运输箱内的可周转防静电泡棉。发运临近时需要按几何和检验历史找到可复用批次。',
 'object': '非食品光学运输保护泡棉归还批次、内腔尺寸和检验凭证',
 'outcome': '按精确适配和兼容路径给出的合格泡棉领用候选及隔离原因',
 'workflow': ['收录归还批次和最近检验结果。', '根据内腔、材质和资格召回。', '核对静电和检验时效。', '异常批次隔离后即时阻断推荐。', '领用员查重新可用候选。']}

RECORDS = [{'id': 'FM-31',
  'profile': 'optic-50',
  'dimensions': [50, 35, 20],
  'compatible': ['optic-55'],
  'family': 'precision',
  'zone': 'north',
  'quantity': 8,
  'esd': 'verified',
  'inspected': 12,
  'expires': 20,
  'status': 'available',
  'revision': 1},
 {'id': 'FM-32',
  'profile': 'optic-55',
  'dimensions': [54, 38, 21],
  'compatible': ['optic-50'],
  'family': 'precision',
  'zone': 'south',
  'quantity': 8,
  'esd': 'verified',
  'inspected': 13,
  'expires': 30,
  'status': 'available',
  'revision': 1},
 {'id': 'FM-33',
  'profile': 'optic-50',
  'dimensions': [50, 35, 20],
  'compatible': [],
  'family': 'precision',
  'zone': 'north',
  'quantity': 20,
  'esd': 'unknown',
  'inspected': 15,
  'expires': 23,
  'status': 'available',
  'revision': 1}]

POLICY = {'max_clearance': 5,
 'max_inspection_age': 7,
 'families': {'optic-50': 'precision', 'optic-55': 'precision', 'wide-50': 'wide'}}

OTHER_POLICY = {'max_clearance': 5,
 'max_inspection_age': 5,
 'families': {'optic-50': 'precision', 'optic-55': 'precision', 'wide-50': 'wide'}}

DEMOS = [({'profile': 'optic-50',
   'dimensions': [50, 35, 20],
   'quantity': 4,
   'zone': 'north',
   'esd_required': True,
   'day': 16},
  'FM-31'),
 ({'profile': 'optic-50',
   'dimensions': [50, 35, 20],
   'quantity': 4,
   'zone': 'north',
   'esd_required': False,
   'day': 16},
  'FM-31'),
 ({'profile': 'optic-50',
   'dimensions': [50, 35, 20],
   'quantity': 4,
   'zone': 'north',
   'esd_required': True,
   'day': 32},
  None)]

COMMANDS = {'quarantine_lot': '按批次修订号隔离并记录原因。',
 'clear_inspection': '按新检验日期和证明解除隔离。',
 'allocate_foam': '按可领用数量和资格做库存扣减。'}

# 领用员（viewer 身份的扫描枪账号）可以登记领用；隔离与复检仍需发布角色。
VIEWER_COMMANDS = ('allocate_foam',)
PUBLISHER_COMMANDS = frozenset({'quarantine_lot', 'clear_inspection'})


WALKTHROUGH = {'dirty_status': 400, 'dirty_items': 0, 'expected_top': 'FM-32'}
