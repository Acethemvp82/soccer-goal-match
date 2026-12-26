"""Frozen, session-scoped pregame projections with portable JSON/CSV restoration."""
BUILD_ID = 'automatic-pregame-1'
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
import math
from collections import defaultdict
from model import parse_time
from lineups import team_key

FIELDS=('id','fixture','league','name','short','team','teamName','opponent','home','kickoff',
        'goalThreat','goalMatch','probability','minutes','lineup','lineupNote','limited','available',
        'outlook','overallRank','teamRank','positionRank','hammer','asOf','sourceAsOf','modelVersion')


def validate_rows(rows,now):
    if not isinstance(rows,list) or not rows or len(rows)>2000:
        raise ValueError('Use a pregame snapshot with 1–2,000 player rows.')
    output=[];seen=set()
    for source in rows:
        r={k:source[k] for k in FIELDS if k in source}
        for field in ('id','fixture','name','short','team','teamName','opponent','home','kickoff','asOf','goalThreat','goalMatch','probability','lineup','outlook','available'):
            if field not in r:
                raise ValueError('Snapshot is missing required player fields.')
        capture=parse_time(r['asOf']);kickoff=parse_time(r['kickoff'])
        if capture.tzinfo is None or kickoff.tzinfo is None or not capture<kickoff or capture>now:
            raise ValueError('Snapshot timestamps must be before kickoff and not in the future.')
        for field,low,high in [('goalThreat',0,100),('goalMatch',0,100),('probability',0,1)]:
            if r[field] is not None and (not isinstance(r[field],(int,float)) or not math.isfinite(r[field]) or not low<=r[field]<=high):
                raise ValueError('Snapshot has invalid scoring values.')
        if not isinstance(r['home'],bool) or not isinstance(r['available'],bool):
            raise ValueError('Snapshot has invalid home/availability values.')
        r.setdefault('league','eng.1')
        identity=(str(r['league']),str(r['fixture']),str(r['id']))
        if identity in seen:
            raise ValueError('Duplicate player rows: import one snapshot per match.')
        seen.add(identity)
        output.append(r)
    return output


def capture_boards(archive,rows,now):
    """Refresh a frozen copy only before kickoff; never overwrite with live data."""
    groups=defaultdict(list)
    for row in rows:
        try:
            if parse_time(row['kickoff'])>now and parse_time(row['asOf'])<=now:
                groups[(row.get('league','eng.1'),str(row['fixture']))].append(row)
        except (ValueError,TypeError,KeyError):
            continue
    for identity,group in groups.items():
        try:
            valid=validate_rows(group,now)
        except (ValueError,TypeError,KeyError):
            continue
        archive[identity]=dict(rows=deepcopy(valid),savedAt=now.isoformat(),origin='Captured in this session')
    for key,packet in list(archive.items()):
        if parse_time(packet['rows'][0]['kickoff'])<now-timedelta(days=3):
            del archive[key]
    while len(archive)>100:
        del archive[next(iter(archive))]


def match_snapshot(archive,game):
    """ESPN IDs are distinct from FPL IDs; EPL needs paired home/away names."""
    found=[]
    for packet in archive.values():
        rows=packet['rows']
        if abs(parse_time(rows[0]['kickoff'])-parse_time(game['kickoff_time']))>timedelta(minutes=10):
            continue
        if rows[0].get('league','eng.1')!='eng.1':
            if str(rows[0]['fixture'])==str(game['id']):
                found.append(packet)
            continue
        sides={}
        for row in rows:
            sides.setdefault('home' if row['home'] else 'away',set()).add(team_key(row['teamName']))
        if all(any(team_key(game[side].get(k,'')) in sides.get(side,set())
                   for k in ('displayName','name','shortDisplayName') if game[side].get(k))
               for side in ('home','away')):
            found.append(packet)
    return deepcopy(found[0]) if len(found)==1 else None


def restore_board(raw,now):
    if len(raw)>2_000_000:
        raise ValueError('Snapshot must be under 2 MB.')
    if raw.lstrip().startswith('{'):
        packet=json.loads(raw)
    else:
        import pandas as pd
        from io import StringIO
        frame=pd.read_csv(StringIO(raw))
        data=[{k:(None if not isinstance(v,(dict,list)) and pd.isna(v) else v) for k,v in row.items()}
              for row in frame.to_dict('records')]
        packet=dict(version=1,rows=data)
    if not isinstance(packet,dict) or packet.get('version')!=1:
        raise ValueError('Use a saved pregame projections JSON file.')
    rows=validate_rows(packet.get('rows'),now)
    if len({(r['league'],str(r['fixture'])) for r in rows})!=1:
        raise ValueError('Restore one match at a time.')
    return dict(rows=rows,savedAt=max(r['asOf'] for r in rows),origin='Imported snapshot — timestamps supplied by file')


def shortlist(rows,show_all=False):
    rows=sorted(rows,key=lambda r:(r['probability'] is None,-(r['probability'] or 0),r['name']))
    if show_all:return rows
    counts=defaultdict(int);result=[]
    for row in rows:
        if not row['available'] or row['probability'] is None:continue
        if counts[row['team']]<5:
            result.append(row);counts[row['team']]+=1
    return result


def render_saved_board(game,style_board):
    import pandas as pd
    import streamlit as st
    from league_board import board_frame
    now=datetime.now(timezone.utc)
    if game.get('finished') or game.get('state')=='post':
        st.info('This match has finished.')
        return
    st.subheader('Pregame projections')
    st.caption('Frozen before kickoff. Goal Threat, Goal Match and Final Anytime describe the original full-match forecast—not the chance of another goal from now. Lineup and 🔨 markers are pregame records; verify who is currently on the pitch.')
    archive=st.session_state.setdefault('saved_pregame_boards',{})
    with st.expander('Restore a saved pregame board'):
        upload=st.file_uploader('Pregame projections JSON or board CSV',type=['json','csv'],key='live_pregame_upload')
        if st.button('Restore pregame board',disabled=upload is None,key='live_pregame_restore'):
            try:
                restored=restore_board(upload.getvalue().decode('utf-8'),now)
                if not match_snapshot({0:restored},game):
                    raise ValueError('This snapshot belongs to a different match.')
                row=restored['rows'][0]
                archive[(row['league'],str(row['fixture']))]=restored
                st.success('Saved pregame board restored.')
            except (ValueError,TypeError,KeyError,UnicodeError):
                st.warning('Unable to restore: use this match’s pregame projections JSON or board CSV, captured before kickoff.')
    packet=match_snapshot(archive,game)
    try:
        from shared_archive import load_shared_archive, lookup_shared
        shared=load_shared_archive()
        auto=lookup_shared(game,shared,now)
        if auto and (not packet or parse_time(auto['savedAt'])>parse_time(packet['savedAt'])):
            packet=auto
        updated=shared.get('updatedAt')
        if updated:
            st.caption('Automatic saver last completed '+parse_time(updated).astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).strftime('%b %d · %I:%M %p ET')+'. Scheduled about every 15 minutes; provider coverage and scheduler delays can leave gaps.')
        else:
            st.caption('Automatic saver is waiting for its first completed run.')
    except Exception:
        st.caption('Automatic archive could not be checked right now. Showing any board retained in this session or restored from a file.')
    if not packet:
        st.info('No saved pregame board for this match. The background saver may not have captured it before kickoff, or its player feed may lack coverage. It cannot reconstruct a pregame forecast after the game starts. A previously exported board can still be restored below.')
        return
    show_all=st.checkbox('Show all saved players',key='live_pregame_all')
    rows=shortlist(packet['rows'],show_all)
    if not rows:
        st.info('No calculated pregame estimates were saved. Choose Show all saved players to inspect the available records.')
        return
    st.caption(packet['origin']+' · Saved '+parse_time(packet['savedAt']).astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).strftime('%b %d · %I:%M %p ET'))
    frame=board_frame(rows)
    st.dataframe(style_board(frame,[r['outlook'] for r in rows]),hide_index=True,use_container_width=True,
                 column_config={'Final Anytime':st.column_config.NumberColumn(format='%.1f%%',help='Saved full-match pregame probability, not a live remaining-time forecast.'),
                                'Goal Threat':st.column_config.NumberColumn(format='%d'),
                                'Goal Match':st.column_config.NumberColumn(format='%d'),
                                'Lineup':st.column_config.TextColumn(help='Status at capture time. Does not confirm the player is currently on the pitch.')})
