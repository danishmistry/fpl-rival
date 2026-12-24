"""Offline installation checks: python scripts/test_scout_archive.py"""
import copy
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import scout_archive as archive, scout_feedback as feedback, scout
spec=importlib.util.spec_from_file_location('archive_client',Path(__file__).with_name('scout_archive.py'))
client=importlib.util.module_from_spec(spec);spec.loader.exec_module(client)

class InstallationChecks(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  env=patch.dict(os.environ,{'SCOUT_DB_PATH':self.temp.name+'/test.db','SCOUT_DATABASE_URL':'','DATABASE_URL':''});env.start();self.addCleanup(env.stop)
  self.future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
 def test_private_snapshot_roundtrip_and_no_overwrite(self):
  data={'id':'test','entry_id':1,'gw':17,'captured_at':datetime.now(timezone.utc).isoformat(),'deadline':self.future,'inputs':{'history':{1:2,'_samples':2}}}
  self.assertEqual(archive.save(data)['status'],'saved');before=archive.download('test')
  data['gw']=18;self.assertEqual(archive.save(data)['status'],'already_saved');self.assertEqual(archive.download('test'),before)
 def test_late_snapshot_rejected(self):
  with self.assertRaises(ValueError):archive.save({'id':'late','entry_id':1,'gw':17,'captured_at':self.future,'deadline':'2020-01-01T00:00:00+00:00'})
 def test_captain_feedback_is_collected_and_exportable(self):
  import uuid
  key=feedback.register_many([('captain',{'entry_id':1,'title':'Test captain'},self.future)])[0]
  feedback.vote(key,str(uuid.uuid4()),{'verdict':'sensible','reason':'eye_test'})
  self.assertEqual(feedback.review_feedback('captain')['total'],1)
 def test_season_capped_and_default_current(self):
  squad=[{'id':1,'position':3,'available':True,'weeks':[{'gw':17,'fixtures':[{'difficulty':3,'home':True}]}]}]
  elements={1:{'minutes':900,'total_points':50}};summaries={1:{'history':[{'round':w,'minutes':90,'starts':1,'total_points':100} for w in range(11,17)]}}
  line={'gw':17,'starting_xi':[{'id':1}]}
  current=scout.apply_planned_captaincy(copy.deepcopy(line),squad,elements,summaries,set(range(11,17)),include_ranking=True)
  season=scout.apply_planned_captaincy(copy.deepcopy(line),squad,elements,summaries,set(range(11,17)),form_mode='season',include_ranking=True)
  self.assertAlmostEqual(season['ranking'][0]['merit'],5*1.1*1.05)
  self.assertGreater(current['ranking'][0]['merit'],season['ranking'][0]['merit'])
 def test_vice_and_triple_captain(self):
  stats={1:{'minutes':0,'total_points':0},2:{'minutes':90,'total_points':8}}
  self.assertEqual(client.extra_points({'captain_id':1,'vice_captain_id':2},{1,2},stats,3)[0],16)

if __name__=='__main__':unittest.main()
