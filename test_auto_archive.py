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


    def test_fresh_app_session_opens_automatic_board_without_upload(self):
        from streamlit.testing.v1 import AppTest
        from pathlib import Path
        document={'version':1,'updatedAt':NOW.isoformat(),'boards':[
            {'rows':saved_rows(),'savedAt':NOW.isoformat(),'origin':'Automatic'}]}
        packet={'games':[live_game()],'failures':0,'asOf':NOW.isoformat()}
        with patch('daily_fixtures_ui.load_daily',return_value=packet),patch('shared_archive.load_shared_archive',return_value=document):
            app=AppTest.from_file(str(Path(__file__).parent/'app.py'),default_timeout=20).run()
            next(b for b in app.button if b.label=='View pregame projections').click().run()
            self.assertFalse(app.exception,app.exception)
            frame=next(d.value for d in app.dataframe if 'Final Anytime' in d.value)
            self.assertEqual(frame['Final Anytime'].tolist(),[30.,30.])
            self.assertTrue(any('Automatically saved before kickoff' in c.value for c in app.caption))

if __name__=='__main__':unittest.main()
