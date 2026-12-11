from unittest import TestCase
from app.domain.contracts import POLICY, RECORDS, DEMOS
from app.domain.engine import evaluate
from app.domain.workflow import apply

CTX = {'actor':'demo-viewer','role':'viewer','generation':1,'revision':1}
QUERY = DEMOS[0][0]


class FoamTests(TestCase):
    def query(self, body=QUERY, records=RECORDS, policy=POLICY):
        return evaluate(body, records, policy, CTX)

    def test_recall_fuses_channels_without_duplicate_rows(self):
        result = self.query()
        self.assertEqual([row['id'] for row in result['items']], ['FM-31','FM-32'])
        self.assertEqual(set(result['items'][1]['routes']), {'certified_adapter','family_geometry'})

    def test_quarantine_changes_live_top(self):
        new = apply('quarantine_lot', {'id':'FM-31','revision':1,'reason':'Torn edge'}, RECORDS,POLICY,CTX)['changes'][0]
        result = self.query(records=[new,*RECORDS[1:]])
        self.assertEqual(result['items'][0]['id'],'FM-32')
        self.assertEqual(result['rejected']['FM-31'],'quarantined')

    def test_unknown_esd_excluded_when_required(self):
        self.assertEqual(self.query()['rejected']['FM-33'],'esd_not_confirmed')
        self.assertIn('FM-33',[row['id'] for row in self.query({**QUERY,'esd_required':False})['items']])

    def test_overlarge_axis_rejected_even_with_adapter(self):
        result = self.query({**QUERY,'dimensions':[51,35,20]})
        self.assertEqual(result['rejected']['FM-31'],'geometry_outside_clearance')
        self.assertEqual(result['items'][0]['id'],'FM-32')

    def test_bad_dimensions_degrade_lot(self):
        result = self.query(records=[{**RECORDS[0],'dimensions':[50]},*RECORDS[1:]])
        self.assertEqual(result['rejected']['FM-31'],'invalid_lot')

    def test_inspection_after_request_is_invalid(self):
        self.assertEqual(self.query({**QUERY,'day':11})['items'],[])

    def test_allocate_updates_inventory_and_rejects_insufficient_stock(self):
        payload = {'id':'FM-31','revision':1,'need':{**QUERY,'quantity':6},'receipt':'SHIP-28'}
        new = apply('allocate_foam',payload,RECORDS,POLICY,CTX)['changes'][0]
        self.assertEqual(new['quantity'],2)
        with self.assertRaisesRegex(ValueError,'insufficient'):
            apply('allocate_foam',{**payload,'revision':2},[new,*RECORDS[1:]],POLICY,CTX)

    def test_reinspection_cannot_reuse_stale_date(self):
        old = {**RECORDS[0],'status':'quarantined'}
        body = {'id':'FM-31','revision':1,'inspected':12,'expires':30,'proof':'CHECK-1','esd':'verified'}
        with self.assertRaisesRegex(ValueError,'newer'):
            apply('clear_inspection',body,[old,*RECORDS[1:]],POLICY,CTX)
        new = apply('clear_inspection',{**body,'inspected':15},[old,*RECORDS[1:]],POLICY,CTX)['changes'][0]
        self.assertEqual(new['status'],'available')
        self.assertEqual(new['proof'],'CHECK-1')

    def test_boolean_quantity_rejected(self):
        with self.assertRaises(ValueError):
            self.query({**QUERY,'quantity':True})

    def test_stale_lot_revision_cannot_mutate(self):
        with self.assertRaisesRegex(ValueError,'revision'):
            apply('quarantine_lot',{'id':'FM-31','revision':2,'reason':'Retest'},RECORDS,POLICY,CTX)
