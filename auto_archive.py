"""Scheduled public-data capture. Never builds new forecasts for started fixtures."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime,timezone,timedelta
from pathlib import Path
import json
import time
from zoneinfo import ZoneInfo
from model import parse_time
from pregame_archive import validate_rows,match_snapshot
from data_source import fetch_url,fetch_board,load_histories,fetch_lineups,BASE_URL
from daily_fixtures import fetch_daily_fixtures
from extra_leagues import LEAGUES,BASE,fetch_schedule,fetch_context,make_board,current_lineups
from lineups import match_event
from analysis_tools import enrich_rows
from hammer import annotate_hammers
from maintenance import lineup_note

ET=ZoneInfo('America/New_York')
HORIZON=timedelta(hours=8)
LIMIT=32
MAX_LEAGUES=3
MAX_GAMES=16
BUDGET_SECONDS=540


def verified_fixture(game):
    try:
        data=fetch_url(BASE+'all/summary?event='+str(game['id']))
        h=data.get('header',{});comps=h.get('competitions',[])
        if str(h.get('id'))!=str(game['id']) or len(comps)!=1:
            return None
        c=comps[0]
        sides={v.get('homeAway'):v for v in c.get('competitors',[])}
        if c.get('status',{}).get('type',{}).get('state')!='pre':
            return None
        if any(str(sides.get(side,{}).get('team',{}).get('id'))!=str(game[k])
               for side,k in [('home','team_h'),('away','team_a')]):
            return None
        code=h.get('league',{}).get('slug')
        if code not in {'eng.1',*LEAGUES}:
            return None
        return code,game,data
    except Exception:
        return None


def epl_forecasts(items, now):
    board=fetch_board()
    players=board['_bootstrap']['elements']
    teams={t['id']:t for t in board['_bootstrap']['teams']}
    games=[]
    for code,game,summary in items:
        event=dict(summary['header'],date=game['kickoff_time'])
        found=[f for f in board['_fixtures'] if not f.get('started') and not f.get('finished') and
               f.get('kickoff_time') and match_event(f,teams,[event])]
        if len(found)==1:games.append(found[0])
    ids={f['id'] for f in games}
    source=[r for r in board['rows'] if r['fixture'] in ids]
    histories,failed=load_histories(sorted({r['id'] for r in source if r.get('seasonMinutes',0)>0}))
    near=[g for g in games if parse_time(g['kickoff_time'])-now<=timedelta(minutes=90)]
    lineups=fetch_lineups(near,players,teams) if near else {'mapping':{},'failures':0,'matchedFixtures':0}
    calculated=datetime.now(timezone.utc)
    rows=enrich_rows([r for r in source if parse_time(r['kickoff'])>calculated],
                     players,histories,lineups['mapping'],calculated)
    for r in rows:
        r.update(league='eng.1',sourceAsOf=board['asOf'],modelBasis='EPL xG-led')
        r['lineupNote']=lineup_note(r,calculated,bool(lineups['failures']),bool(lineups['matchedFixtures']))
    return rows


def basic_forecasts(code,items,now):
    schedule=fetch_schedule(code,now.astimezone(ET).date().isoformat())
    wanted={str(game['id']) for _,game,_ in items}
    games=[g for g in schedule['games'] if str(g['id']) in wanted and
           not g['started'] and not g['finished'] and parse_time(g['kickoff_time'])>now]
    if not games:return []
    context=fetch_context(code,schedule,lambda c,f:fetch_url(BASE+c+'/summary?event='+str(f)))
    rosters={}
    def roster(t):
        data=fetch_url(BASE+code+'/teams/'+str(t)+'/roster?season='+str(schedule['season']))
        if int(data.get('season',{}).get('year',-1))!=schedule['season']:
            raise ValueError('Season mismatch')
        return data
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs={pool.submit(roster,t):t for g in games for t in (g['team_h'],g['team_a'])}
        for future in as_completed(jobs):
            try:rosters[jobs[future]]=future.result()
            except Exception:pass
    now=datetime.now(timezone.utc)
    summaries={g['id']:fetch_url(BASE+code+'/summary?event='+str(g['id'])) for g in games
               if timedelta(0)<parse_time(g['kickoff_time'])-now<=timedelta(minutes=90)}
    lineups=current_lineups(games,summaries)
    rows=make_board(code,games,context,rosters,lineups,datetime.now(timezone.utc))
    for r in rows:r['lineupNote']=lineup_note(r,now,False,bool(summaries.get(r['fixture'])))
    return rows


def retain_boards(document,now):
    result=[]
    for packet in document.get('boards',[]):
        try:
            rows=validate_rows(packet['rows'],now)
            if now-timedelta(days=2)<parse_time(rows[0]['kickoff'])<now+HORIZON+timedelta(days=1):
                result.append(dict(packet,rows=rows))
        except (ValueError,TypeError,KeyError):
            continue
    return result[-250:]


def update_archive(document, clock=lambda:datetime.now(timezone.utc),
                   discovery=fetch_daily_fixtures, verify=verified_fixture,
                   epl=epl_forecasts, basic=basic_forecasts, timer=time.monotonic):
    now=clock();started=timer()
    boards=retain_boards(document,now)
    days={now.astimezone(ET).date(),(now+HORIZON).astimezone(ET).date()}
    discovered={};failures=0
    for day in sorted(days):
        try:
            packet=discovery(day.isoformat())
            failures+=packet.get('failures',0)
            for g in packet['games']:
                if g.get('state')=='pre' and not g.get('started') and not g.get('finished') and now<parse_time(g['kickoff_time'])<=now+HORIZON:
                    discovered[str(g['id'])]=g
        except Exception:failures+=1
    # Prioritize missing snapshots; refresh existing pregame boards hourly.
    def existing(game):
        return match_snapshot(dict(enumerate(boards)),game)
    candidates=[]
    for game in discovered.values():
        old=existing(game)
        if old and now-parse_time(old['savedAt'])<timedelta(minutes=45):
            continue
        candidates.append((old is not None,game))
    candidates.sort(key=lambda item:(item[0],item[1]['kickoff_time']))
    items=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks=[pool.submit(verify,g) for _,g in candidates[:LIMIT]]
        for task in as_completed(tasks):
            try:
                item=task.result()
                if item:items.append(item)
            except Exception:failures+=1
    grouped=defaultdict(list)
    for item in items:grouped[item[0]].append(item)
    codes=sorted(grouped,key=lambda c:min(parse_time(i[1]['kickoff_time']) for i in grouped[c]))
    captured=0;attempted=0
    for code in codes[:MAX_LEAGUES]:
        if timer()-started>BUDGET_SECONDS:break
        group=sorted(grouped[code],key=lambda i:i[1]['kickoff_time'])[:MAX_GAMES]
        attempted+=len(group)
        try:
            rows=epl(group,clock()) if code=='eng.1' else basic(code,group,clock())
            valid_groups=defaultdict(list)
            for row in rows:
                if row.get('probability') is not None:
                    # Keep all player rows below, but only persist games with a forecast.
                    valid_groups[str(row['fixture'])]
            per_fixture=defaultdict(list)
            for row in annotate_hammers(rows,clock()):
                if str(row['fixture']) in valid_groups:
                    per_fixture[str(row['fixture'])].append(row)
            for fixture,rows in per_fixture.items():
                captured_at=clock()
                if parse_time(rows[0]['kickoff'])<=captured_at:continue
                # Recheck provider status before accepting the capture.
                game=next((g for _,g,_ in group if str(g['id'])==fixture),None)
                if code=='eng.1':
                    game=next((g for _,g,_ in group if match_snapshot({0:{'rows':rows}},g)),None)
                if game is None or verify(game) is None:continue
                valid=validate_rows(rows,captured_at)
                packet=dict(rows=valid,savedAt=captured_at.isoformat(),
                            origin='Automatically saved before kickoff',eventId=str(game['id']))
                old=existing(game)
                if old:
                    boards.remove(old)
                boards.append(packet);captured+=1
        except Exception:
            failures+=1
    return dict(version=1,updatedAt=clock().isoformat(),boards=boards,
                status=dict(capturedThisRun=captured,attempted=attempted,discovered=len(discovered),
                            sourceFailures=failures,deferred=max(0,len(candidates)-attempted),
                            note='Best-effort scheduled pregame capture; not all competitions have usable player feeds.'))


def main():
    path=Path('data/pregame-archive.json')
    try:old=json.loads(path.read_text())
    except (OSError,ValueError):old=dict(version=1,boards=[])
    result=update_archive(old)
    path.parent.mkdir(exist_ok=True)
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')))
    temp.replace(path)
    print(json.dumps(result['status']))
    if result['status']['discovered'] and not result['status']['attempted']:
        print('No supported pregame player feeds were verified in this run.')


if __name__=='__main__':main()
