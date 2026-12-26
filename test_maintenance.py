import unittest
from datetime import datetime,timezone,timedelta,date
from unittest.mock import patch
import pandas as pd
from maintenance import lineup_note,tracking_rows,rank_comparison
from shortlist_store import encode_shortlist,decode_shortlist
from extra_leagues import fetch_schedule
from league_board import slate_data
from analysis_tools import grade_snapshot
from test_hammer_ui import BASE,GAME,SCHEDULE,CONTEXT,ROWS

NOW=datetime.now(timezone.utc)


class MaintenanceTests(unittest.TestCase):
    def test_lineup_messages_keep_confirmed_roles_and_do_not_guess_publication(self):
        row=dict(BASE,lineup='Unconfirmed',kickoff=(NOW+timedelta(hours=3)).isoformat())
        self.assertEqual(lineup_note(row,NOW),'Awaiting lineup window')
        row['kickoff']=(NOW+timedelta(minutes=45)).isoformat()
        self.assertEqual(lineup_note(row,NOW,failed=True),'Lineup feed unavailable')
        self.assertEqual(lineup_note(row,NOW,matched=True),'XI pending / player unmatched')
        self.assertEqual(lineup_note(dict(row,lineup='Confirmed starter'),NOW),'Confirmed starter')

    def test_shortlist_survives_session_via_link_or_backup_and_prunes_dates(self):
        today=date(2027,1,1)
        data={'2026-12-31':{'42'},'2027-01-02':{'99'},'2026-11-16':{'11'}}
        saved=encode_shortlist(data,today)
        self.assertEqual(decode_shortlist(saved,today),{'2026-12-31':{'42'},'2027-01-02':{'99'}})
        for invalid in ['{}','{"version":1,"matches":{"2027-01-01":["bad"]}}','x'*8001]:
            with self.assertRaises(ValueError):decode_shortlist(invalid,today)

    def test_selected_fixture_requests_only_its_two_rosters_with_same_context(self):
        other=dict(GAME,id=11,team_h=3,team_a=4)
        schedule=dict(SCHEDULE,games=[GAME,other])
        now=datetime.fromisoformat(GAME['kickoff_time'])-timedelta(hours=3)
        with patch('league_board.load_schedule',return_value=schedule),patch('league_board.load_context',return_value=CONTEXT),patch('league_board.load_roster',return_value={'athletes':[]}) as roster,patch('league_board.make_board',return_value=[]) as make:
            day=datetime.fromisoformat(GAME['kickoff_time']).astimezone(__import__('league_board').ET).date()
            slate_data('fra.1',day,fixture=10)
            self.assertEqual({c.args[1] for c in roster.call_args_list},{1,2})
            self.assertEqual(make.call_args.args[2],CONTEXT)
            self.assertEqual([g['id'] for g in make.call_args.args[1]],[10])

    def test_season_uses_metadata_in_january_and_never_july_guess(self):
        for year in (2026,2027):
            with patch('extra_leagues.fetch_url',return_value={'leagues':[{'season':{'year':year}}],'events':[]}):
                self.assertEqual(fetch_schedule('fra.1','2027-01-01')['season'],year)
        with patch('extra_leagues.fetch_url',return_value={'leagues':[{}],'events':[]}):
            with self.assertRaisesRegex(ValueError,'season metadata'):fetch_schedule('fra.1','2027-01-01')

    def test_saved_leaders_are_chosen_before_filters_and_only_known_pairs_compared(self):
        rows=[dict(BASE,id=1,goalThreat=99,probability=.2),dict(BASE,id=2,name='Other',goalThreat=80,probability=.5)]
        saved=tracking_rows(rows,NOW)
        self.assertEqual([r['topThreat'] for r in saved],[1,0])
        self.assertEqual([r['topAnytime'] for r in saved],[0,1])
        frame=pd.DataFrame([{'Player':'A','Scored':1,**{k:r[k] for k in ['comparisonScope','topThreat','topAnytime']}} for r in saved])
        frame.loc[1,'Player']='B';frame.loc[1,'Scored']=0
        summary=rank_comparison(frame)
        self.assertEqual(summary['Goal Threat scored'].tolist(),[1])
        self.assertTrue(summary['Different picks'].iloc[0])
        frame.loc[1,'Scored']=None
        self.assertTrue(rank_comparison(frame).empty)
        self.assertEqual(tracking_rows([dict(rows[0],kickoff=(NOW-timedelta(minutes=1)).isoformat())],NOW),[])

    def test_grader_retains_saved_comparison_fields(self):
        kickoff=NOW-timedelta(days=1)
        row=dict(id=1,fixture=1,name='A',asOf=(kickoff-timedelta(hours=1)).isoformat(),
                 probability=.3,modelVersion='2.0',topThreat=1,topAnytime=1,comparisonScope='eng.1:1',goalThreat=90)
        result=grade_snapshot(pd.DataFrame([row]),{1:[dict(fixture=1,minutes=90,goals_scored=1)]},
                              [dict(id=1,kickoff_time=kickoff.isoformat(),finished=True)])
        self.assertEqual(result['topThreat'].tolist(),[1])
        self.assertEqual(len(rank_comparison(result)),1)


class ShortlistUITests(unittest.TestCase):
    def test_saved_link_restores_in_new_browser_session(self):
        from streamlit.testing.v1 import AppTest
        from test_daily_fixtures_ui import GAMES
        packet={'games':GAMES,'failures':0,'asOf':NOW.isoformat()}
        with patch('daily_fixtures_ui.load_daily',return_value=packet):
            app=AppTest.from_file('app.py',default_timeout=20).run()
            next(b for b in app.button if b.label=='Mark Anytime Goalscorer available').click().run()
            saved=app.query_params['ny_shortlist']
            other=AppTest.from_file('app.py',default_timeout=20)
            other.query_params['ny_shortlist']=saved
            other.run()
            self.assertFalse(other.exception,other.exception)
            self.assertTrue(any(b.label=='Remove from FanDuel NY shortlist' for b in other.button))

if __name__=='__main__':unittest.main()
