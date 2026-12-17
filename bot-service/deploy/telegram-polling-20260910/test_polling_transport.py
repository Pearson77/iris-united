import asyncio,json,tempfile,unittest
from pathlib import Path
from polling_transport import Inbox,deliver_pending

class DurableTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.box=Inbox(self.root)
    def tearDown(self):self.tmp.cleanup()
    def deliver(self,fn):asyncio.run(deliver_pending(self.box,fn,lambda *a,**kw:None))
    def test_success_is_persisted_and_not_replayed(self):
        self.box.enqueue([{'update_id':10},{'update_id':11}]);got=[]
        async def forward(p):got.append(p['update_id'])
        self.deliver(forward)
        self.assertEqual(got,[10,11]);self.assertEqual(Inbox(self.root).next_offset,12)
        self.assertEqual(Inbox(self.root).pending(),[])
    def test_forward_failure_preserves_update_and_offset(self):
        self.box.enqueue([{'update_id':10},{'update_id':11}])
        async def fail(p):raise ConnectionError('not delivered')
        with self.assertRaises(ConnectionError):self.deliver(fail)
        self.assertIsNone(Inbox(self.root).next_offset)
        self.assertEqual([i for i,p in Inbox(self.root).pending()],[10,11])
    def test_partial_batch_restarts_at_failed_update(self):
        self.box.enqueue([{'update_id':10},{'update_id':11},{'update_id':12}])
        async def forward(p):
            if p['update_id']==11:raise TimeoutError()
        with self.assertRaises(TimeoutError):self.deliver(forward)
        restarted=Inbox(self.root)
        self.assertEqual(restarted.next_offset,11)
        self.assertEqual([i for i,p in restarted.pending()],[11,12])
    def test_duplicate_fetch_is_not_duplicate_delivery(self):
        self.box.enqueue([{'update_id':10}]);self.box.enqueue([{'update_id':10}])
        self.assertEqual(len(self.box.pending()),1)
        self.box.acknowledge(10);self.box.enqueue([{'update_id':10}])
        self.assertEqual(self.box.pending(),[])
    def test_out_of_order_ack_rejected(self):
        self.box.enqueue([{'update_id':11},{'update_id':10}])
        with self.assertRaises(ValueError):self.box.acknowledge(11)
        self.assertIsNone(self.box.next_offset)
    def test_conflicting_payload_rejected(self):
        self.box.enqueue([{'update_id':10,'message':{'text':'first'}}])
        with self.assertRaises(ValueError):self.box.enqueue([{'update_id':10,'message':{'text':'second'}}])
    def test_invalid_ids_rejected(self):
        for uid in [-1,True,None,'10']:
            with self.assertRaises(ValueError):self.box.enqueue([{'update_id':uid}])
    def test_corrupt_state_fails_closed(self):
        (self.root/'offset.json').write_text('{bad')
        with self.assertRaises(ValueError):Inbox(self.root)
    def test_payload_keeps_callback_context(self):
        raw={'update_id':10,'callback_query':{'id':'sample','from':{'id':123},'data':'broadcast:214:button:0','message':{'message_id':5,'chat':{'id':123,'type':'private'}}}}
        self.box.enqueue([raw]);self.assertEqual(Inbox(self.root).pending()[0][1],raw)

if __name__=='__main__':unittest.main()
