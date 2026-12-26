"""Today's fixtures stay visible across competitions and after kickoff."""
BUILD_ID = 'live-pregame-1'
from datetime import datetime,timedelta
import re
from shortlist_store import decode_shortlist, encode_shortlist
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from data_source import fetch_url
from extra_leagues import BASE,LEAGUES
from daily_fixtures import fetch_daily_fixtures
from match_observations import parse_match_observations
from model import parse_time

ET=ZoneInfo('America/New_York')

@st.cache_data(ttl=120,show_spinner=False)
def load_daily(date_string):return fetch_daily_fixtures(date_string)

@st.cache_data(ttl=120,max_entries=200,show_spinner=False)
def load_daily_summary(fixture, code='all'):
    return {'summary':fetch_url(BASE+code+'/summary?event='+str(fixture)),
            'asOf':datetime.now(ET).isoformat()}


def has_player_stats(observation):
    return any(row[field] is not None for row in observation['rows']
               for field in ('Goals', 'Shots', 'Shots on target'))


def best_match_summary(game, now):
    """Try the competition feed when the all-soccer summary lacks current detail."""
    candidates = []
    codes = [game.get('competitionCode')]
    try:
        packet = load_daily_summary(game['id'])
        observation = parse_match_observations(game, packet['summary'])
        candidates.append((packet, observation))
        if observation['state'] in ('in', 'post') and has_player_stats(observation):
            return packet, observation
        codes.insert(0, packet['summary'].get('header', {}).get('league', {}).get('slug'))
    except Exception:
        pass
    if not candidates or game.get('state') == 'in' or parse_time(game['kickoff_time']) <= now:
        code = next((v for v in codes if isinstance(v, str) and
                     re.fullmatch(r'[a-z0-9_]+(?:[.-][a-z0-9_]+)+', v)), None)
        if code:
            try:
                packet = load_daily_summary(game['id'], code)
                candidates.append((packet, parse_match_observations(game, packet['summary'])))
            except Exception:
                pass
    if not candidates:
        raise ValueError('No verified match summary.')
    return max(candidates, key=lambda c: ({'pre':0,'in':1,'post':2}[c[1]['state']],
                                          has_player_stats(c[1]), bool(c[1]['rows'])))


def open_league(code,day):
    st.session_state['board_view']='Single league'
    st.session_state['league_selection']=code
    st.session_state['match_date' if code=='eng.1' else 'extra_date']=day


def open_scorer_board(game, day):
    try:
        packet, observation = best_match_summary(game, datetime.now(ET))
        code = packet['summary'].get('header', {}).get('league', {}).get('slug')
        if observation['state'] != 'pre' or parse_time(game['kickoff_time']) <= datetime.now(ET):
            raise ValueError('This match has started or its pregame status is unavailable.')
        if code not in {'eng.1', *LEAGUES}:
            raise ValueError('This competition does not have a supported scorer board.')
        fixture = game['id']
        if code == 'eng.1':
            from data_source import fetch_board
            from lineups import match_event
            board = fetch_board()
            teams = {t['id']: t for t in board['_bootstrap']['teams']}
            event = dict(packet['summary']['header'], date=game['kickoff_time'])
            matches = [f for f in board['_fixtures'] if not f.get('started') and
                       not f.get('finished') and f.get('kickoff_time') and
                       match_event(f, teams, [event])]
            if len(matches) != 1:
                raise ValueError('This match could not be matched to the Premier League scorer feed.')
            fixture = matches[0]['id']
        open_league(code, day)
        st.session_state['epl_match' if code == 'eng.1' else 'extra_match'] = fixture
        for suffix in ('team','position','search','hammer_only','starters','screened','availability','rank_limit','rank_sort'):
            st.session_state.pop(('epl_' if code == 'eng.1' else 'extra_') + suffix, None)
        st.session_state.pop('scorer_shortcut_error', None)
    except ValueError as exc:
        st.session_state['scorer_shortcut_error'] = str(exc)
    except Exception:
        st.session_state['scorer_shortcut_error'] = 'Unable to verify the scorer feed. Try again or open match details.'


def toggle_fanduel_match(day, fixture):
    shortlist = st.session_state.setdefault('fanduel_ny_shortlist', {})
    marked = shortlist.setdefault(day, set())
    if fixture in marked:
        marked.remove(fixture)
    else:
        marked.add(fixture)
    try:
        st.query_params['ny_shortlist']=encode_shortlist(shortlist,datetime.now(ET).date())
    except ValueError:
        st.session_state['shortlist_save_error']='Shortlist is too large to keep in the link. Remove some matches or download a backup.'


def render_daily_fixtures(style_board=None):
    st.subheader("Today's matches across competitions")
    now=datetime.now(ET)
    today=now.date()
    chosen=st.date_input('Fixture date',value=today,min_value=today-timedelta(days=1),max_value=today+timedelta(days=7),key='daily_fixture_date')
    if st.button('↻ Refresh today’s fixtures',key='daily_refresh'):
        load_daily.clear();load_daily_summary.clear()
    try:packet=load_daily(chosen.isoformat())
    except Exception:st.warning('Cross-competition fixture feed unavailable. Use Single league to check a competition directly.');return
    if packet['failures']:st.warning('Some fixture requests failed; the list may be incomplete. Refresh or check the competition directly.')
    games=[g for g in packet['games'] if not g.get('finished') and g.get('state')!='post']
    if not games:st.info('No live or upcoming matches returned for this date. Finished matches are hidden.');return
    if 'shortlist_link_loaded' not in st.session_state:
        try:
            saved=st.query_params.get('ny_shortlist')
            if saved:
                st.session_state['fanduel_ny_shortlist']=decode_shortlist(saved,today)
        except (ValueError,TypeError):
            st.warning('Saved shortlist link could not be read. Restore a JSON backup or select matches again.')
        st.session_state['shortlist_link_loaded']=True
    with st.expander('Save / restore FanDuel NY shortlist'):
        st.caption('Marked games are saved in this page’s link. Bookmark the updated link to reopen them later, or keep a backup below. A fresh base app link has no saved selections. Markets are manually confirmed and can change.')
        try:
            backup=encode_shortlist(st.session_state.get('fanduel_ny_shortlist',{}),today)
            st.download_button('Download shortlist backup',backup,file_name='soccer-fanduel-ny-shortlist.json',mime='application/json')
        except ValueError:
            st.warning('Too many selections for a portable shortlist. Remove some matches.')
        upload=st.file_uploader('Restore shortlist backup',type=['json'],key='ny_shortlist_restore')
        if st.button('Restore saved matches',disabled=upload is None):
            try:
                restored=decode_shortlist(upload.getvalue().decode('utf-8'),today)
                st.query_params['ny_shortlist']=encode_shortlist(restored,today)
                st.session_state['fanduel_ny_shortlist']=restored
                st.success('Shortlist restored. Old dates were excluded.')
            except (ValueError,TypeError,UnicodeError):
                st.warning('Unable to restore: use a valid soccer shortlist backup.')
    if st.session_state.get('shortlist_save_error'):
        st.warning(st.session_state['shortlist_save_error'])
    search=st.text_input('Find today’s team or competition',key='daily_fixture_search')
    day_key = chosen.isoformat()
    marked = st.session_state.get('fanduel_ny_shortlist', {}).get(day_key, set())
    shortlist_only = st.checkbox('FanDuel NY shortlist only', key='daily_fanduel_only',
                                 help='Shows matches you marked or restored from your saved link. Availability is not checked automatically.')
    if shortlist_only:
        games = [g for g in games if str(g['id']) in marked]
        if not games:
            st.info('No matches marked for this date. Turn off the filter, select a match, and mark it after checking FanDuel.')
            return
    visible=[g for g in games if search.casefold() in (g['matchLabel']+' '+g['competitionLabel']).casefold()]
    if not visible:st.info('No matches match this search.');return
    live=[g for g in visible if g['state']=='in']
    upcoming=[g for g in visible if g['state']=='pre' and parse_time(g['kickoff_time'])>now]
    pending=[g for g in visible if g not in live and g not in upcoming]
    for title, group in [('Upcoming matches', upcoming), ('Live matches', live), ('Status unconfirmed', pending)]:
        if not group:continue
        st.subheader(title)
        records=[]
        for g in group:
            record={'Match':g['matchLabel'], 'Competition':g['competitionLabel']}
            if title=='Live matches':
                record['Score']=f"{g['team_h_score']}–{g['team_a_score']}" if g['team_h_score'] is not None and g['team_a_score'] is not None else '—'
                record['Clock']=g['clock']
            else:
                record['Kickoff ET']=parse_time(g['kickoff_time']).astimezone(ET).strftime('%I:%M %p')
                if title=='Status unconfirmed':
                    record['Status']='Kickoff passed · awaiting feed' if parse_time(g['kickoff_time'])<=now else 'Awaiting feed'
            records.append(record)
        st.dataframe(pd.DataFrame(records),hide_index=True,use_container_width=True,height=min(325,36+35*len(records)))
    if live:st.caption('Live games show match activity only. Scoring forecasts are pregame.')
    lookup={str(g['id']):g for g in [*upcoming,*live,*pending]}
    def match_label(key):
        g=lookup[key]
        time='Live' if g['state']=='in' else 'Status unconfirmed' if g in pending else parse_time(g['kickoff_time']).astimezone(ET).strftime('%I:%M %p ET')
        return f"{g['matchLabel']} · {time}"
    selected=st.selectbox('Match details / open league board',list(lookup),format_func=match_label,key='daily_match_detail')
    game=lookup[selected]
    pregame=game.get('state')=='pre' and parse_time(game['kickoff_time'])>now
    if pregame or selected in marked:
        st.button('Remove from FanDuel NY shortlist' if selected in marked else 'Mark Anytime Goalscorer available',
                  key='daily_fanduel_mark', on_click=toggle_fanduel_match, args=(day_key, selected),
                  help='Mark only after you see the Anytime Goalscorer market in your FanDuel NY app. Moneyline alone does not count.')
    if pregame:
        st.button('View scorer board', key='daily_scorer_shortcut',
                  on_click=open_scorer_board, args=(game,chosen),
                  help='Open this exact upcoming match. Player forecasts depend on competition coverage.')
    else:
        if st.button('View pregame projections',key='daily_live_projections'):
            st.session_state['live_projection_match']=selected
        if st.session_state.get('live_projection_match')==selected:
            from pregame_archive import render_saved_board
            render_saved_board(game,style_board)
    if st.session_state.get('scorer_shortcut_error'):
        st.info(st.session_state['scorer_shortcut_error'])
    if not st.checkbox('Load selected match details',key='daily_load_detail'):return
    try:
        details,observation=best_match_summary(game,now)
    except Exception:st.warning('Verified match details unavailable. No player activity is being inferred.');return
    league=details['summary'].get('header',{}).get('league',{})
    code=league.get('slug')
    st.write('**'+league.get('name',game['competitionLabel'])+'** · '+game['matchLabel'])
    if code in {'eng.1',*LEAGUES}:
        st.button('Open this league’s board',key='daily_open_league',on_click=open_league,args=(code,chosen))
    else:st.info('This competition does not have a supported scorer board. Match observations are shown below when available.')
    retrieved=parse_time(details['asOf']).astimezone(ET).strftime('%I:%M:%S %p ET')
    if observation['state']=='post':
        st.info('ESPN reports this match has finished.')
        return
    if observation['state']=='in':
        st.caption(f"Live · ESPN clock: {observation['clock']} · Summary retrieved {retrieved}")
    elif game.get('state')=='in':
        st.caption(f"Live on the scoreboard · ESPN clock: {game.get('clock') or 'Not reported'} · Player summary has not updated.")
    elif parse_time(game['kickoff_time'])<=now:
        st.info('Scheduled kickoff has passed, but ESPN has not confirmed live play in the match feeds.')
        st.caption(f'ESPN match summary retrieved {retrieved}.')
    else:
        st.caption(f'Scheduled · ESPN match summary retrieved {retrieved}.')
    if observation['rows'] and (observation['state']=='in' or (game.get('state')!='in' and parse_time(game['kickoff_time'])>now)):
        st.dataframe(pd.DataFrame(observation['rows']).style.format(precision=0,na_rep='—'),hide_index=True,use_container_width=True)
    if not has_player_stats(observation) or observation['state']=='pre':
        if observation['state']=='in' or game.get('state')=='in':
            st.info('ESPN has not supplied live player stats for this match. Some fixtures have a live score or clock without player coverage.')
        elif parse_time(game['kickoff_time'])<=now:
            st.caption('No live player stats from ESPN yet. A scheduled kickoff by itself does not establish live coverage.')
        elif not observation['rows']:
            st.caption('ESPN has not published player details yet.')
