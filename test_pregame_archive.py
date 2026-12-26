import unittest
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from unittest.mock import patch
import json
from pathlib import Path
from streamlit.testing.v1 import AppTest
from pregame_archive import capture_boards,match_snapshot,restore_board
from test_hammer_ui import BASE,ROWS,BOARD
from test_daily_fixtures_ui import GAMES
from model import rank_slate

ROOT=Path(__file__).resolve().parent
NOW=datetime.now(timezone.utc)
KICK=(NOW+timedelta(minutes=2)).isoformat()


def saved_rows(league='ecu.1'):
    return [dict(BASE,id=1,fixture=GAMES[0]['id'],league=league,kickoff=KICK,asOf=NOW.isoformat(),teamName='Home',home=True,outlook='Strong'),
            dict(BASE,id=2,fixture=GAMES[0]['id'],league=league,kickoff=KICK,asOf=NOW.isoformat(),teamName='Away',home=False,team='AWY',outlook='Strong')]


def live_game(league='ecu.1'):
    return dict(GAMES[0],kickoff_time=KICK,state='in',started=True,finished=False,
                home={'displayName':'Home'},away={'displayName':'Away'},clock="5'")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        import streamlit as st
        st.cache_data.clear()
        stub=patch('shared_archive.load_shared_archive',return_value={'version':1,'boards':[]})
        stub.start()
        self.addCleanup(stub.stop)

    def test_capture_is_copy_and_cannot_be_overwritten_after_kickoff(self):
        archive={};rows=saved_rows()
        capture_boards(archive,rows,NOW)
        rows[0]['probability']=.99
        self.assertEqual(match_snapshot(archive,live_game())['rows'][0]['probability'],BASE['probability'])
        frozen=deepcopy(archive)
        capture_boards(archive,rows,NOW+timedelta(minutes=3))
        self.assertEqual(archive,frozen)

    def test_fpl_event_id_is_matched_by_both_team_names_and_time(self):
        archive={};rows=saved_rows('eng.1')
        for row in rows:row['fixture']=88
        capture_boards(archive,rows,NOW)
        self.assertIsNotNone(match_snapshot(archive,live_game()))
        self.assertIsNone(match_snapshot(archive,dict(live_game(),away={'displayName':'Other'})))
        self.assertIsNone(match_snapshot(archive,dict(live_game(),kickoff_time=(NOW+timedelta(days=1)).isoformat())))

    def test_portable_snapshot_validates_and_rejects_late_capture(self):
        rows=saved_rows()
        result=restore_board(json.dumps(dict(version=1,rows=rows)),NOW)
        self.assertIsNotNone(match_snapshot({0:result},live_game()))
        for row in rows:row['asOf']=KICK
        with self.assertRaises(ValueError):restore_board(json.dumps(dict(version=1,rows=rows)),NOW+timedelta(minutes=3))

    def test_existing_pregame_csv_can_restore_but_live_csv_cannot(self):
        import pandas as pd
        data=pd.DataFrame(saved_rows())
        self.assertIsNotNone(match_snapshot({0:restore_board(data.to_csv(index=False),NOW)},live_game()))
        data['asOf']=KICK
        with self.assertRaises(ValueError):restore_board(data.to_csv(index=False),NOW+timedelta(minutes=3))

    def test_live_view_displays_frozen_scores_and_has_no_pricing_or_simulator(self):
        archive={};capture_boards(archive,saved_rows(),NOW)
        packet=dict(games=[live_game()],failures=0,asOf=NOW.isoformat())
        with patch('daily_fixtures_ui.load_daily',return_value=packet):
            app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=20)
            app.session_state['saved_pregame_boards']=archive
            app.run()
            next(b for b in app.button if b.label=='View pregame projections').click().run()
            self.assertFalse(app.exception,app.exception)
            frame=next(d.value for d in app.dataframe if 'Final Anytime' in d.value)
            self.assertEqual(frame['Final Anytime'].tolist(),[30.,30.])
            self.assertEqual(frame['Goal Threat'].tolist(),[90,90])
            self.assertFalse(any(b.label=='Run 10,000 scoring simulations' for b in app.button))
            self.assertFalse(any(t.label=='American odds' for t in app.text_input))
            self.assertTrue(any('original full-match forecast' in c.value for c in app.caption))

    def test_live_match_without_capture_does_not_invent_scores(self):
        packet=dict(games=[live_game()],failures=0,asOf=NOW.isoformat())
        with patch('daily_fixtures_ui.load_daily',return_value=packet):
            app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=20).run()
            next(b for b in app.button if b.label=='View pregame projections').click().run()
            self.assertFalse(app.exception,app.exception)
            self.assertTrue(any('No saved pregame board' in i.value for i in app.info))
            self.assertFalse(any('Final Anytime' in d.value for d in app.dataframe))

    def test_opening_pregame_board_saves_before_player_filters(self):
        rows=rank_slate([dict(BASE,id=i,name=f'Scorer {i}',short=f'Scorer {i}',probability=.5-i*.02) for i in range(7)])
        with patch('data_source.fetch_board',return_value=dict(BOARD,rows=rows)),patch('data_source.load_histories',return_value=({},[])),patch('analysis_tools.enrich_rows',side_effect=lambda r,*a,**k:r):
            app=AppTest.from_file(str(ROOT/'app.py'),default_timeout=20)
            app.session_state['board_view']='Single league'
            app.run()
            self.assertFalse(app.exception,app.exception)
            saved=app.session_state['saved_pregame_boards'][('eng.1',str(BASE['fixture']))]
            self.assertEqual(len(saved['rows']),7)
            self.assertTrue(any(b.label=='Save pregame projections for live viewing' for b in app.get('download_button')))

if __name__=='__main__':unittest.main()
