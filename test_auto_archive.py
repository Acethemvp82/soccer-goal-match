import unittest
from datetime import datetime,timezone,timedelta
from copy import deepcopy
from unittest.mock import patch
from auto_archive import update_archive
from shared_archive import lookup_shared
from test_pregame_archive import saved_rows,live_game,NOW,KICK

class AutomaticArchiveTests(unittest.TestCase):
    def test_background_captures_without_browser_session_and_serves_new_session(self):
        rows=saved_rows()
        game=dict(live_game(),state='pre',started=False)
        def verify(g):return ('ecu.1',g,{})
        packet=update_archive({'boards':[]},clock=lambda:NOW,
            discovery=lambda d:{'games':[game],'failures':0},verify=verify,
            basic=lambda *a:rows)
        self.assertEqual(len(packet['boards']),1)
        self.assertEqual(packet['status']['capturedThisRun'],1)
        found=lookup_shared(live_game(),packet,NOW+timedelta(minutes=5))
        self.assertIsNotNone(found)
        self.assertEqual(found['rows'][0]['probability'],rows[0]['probability'])

    def test_already_live_games_never_generate_new_pregame_forecasts(self):
        def fail(*a):raise AssertionError('Must never call model for a live game')
        packet=update_archive({'boards':[]},clock=lambda:NOW,
            discovery=lambda d:{'games':[live_game()],'failures':0},
            verify=fail,basic=fail,epl=fail)
        self.assertEqual(packet['boards'],[])

    def test_game_starting_while_model_runs_cannot_be_saved(self):
        game=dict(live_game(),state='pre',started=False)
        moments=iter([NOW,NOW,NOW+timedelta(minutes=3),NOW+timedelta(minutes=3),NOW+timedelta(minutes=3)])
        packet=update_archive({'boards':[]},clock=lambda:next(moments,NOW+timedelta(minutes=3)),
            discovery=lambda d:{'games':[game],'failures':0},
            verify=lambda g:('ecu.1',g,{}),basic=lambda *a:saved_rows())
        self.assertEqual(packet['boards'],[])

    def test_failure_retains_existing_frozen_boards(self):
        old={'rows':saved_rows(),'savedAt':NOW.isoformat(),'origin':'Auto'}
        later=NOW+timedelta(hours=1)
        before=deepcopy(old)
        def fail(*a):raise OSError('Feed unavailable')
        packet=update_archive({'boards':[old]},clock=lambda:later,discovery=fail)
        self.assertEqual(packet['boards'][0]['savedAt'],before['savedAt'])
        self.assertEqual(packet['boards'][0]['rows'][0]['probability'],before['rows'][0]['probability'])
        self.assertGreater(packet['status']['sourceFailures'],0)

    def test_provider_changes_to_live_before_commit_prevents_capture(self):
        game=dict(live_game(),state='pre',started=False)
        with patch('auto_archive.annotate_hammers',side_effect=lambda r,n:r):
            calls=[]
            def verify(g):
                calls.append(g)
                return ('ecu.1',g,{}) if len(calls)==1 else None
            packet=update_archive({'boards':[]},clock=lambda:NOW,
                discovery=lambda d:{'games':[game],'failures':0},
                verify=verify,basic=lambda *a:saved_rows())
        self.assertFalse(packet['boards'])

if __name__=='__main__':unittest.main()
