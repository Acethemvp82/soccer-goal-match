"""Display and saved-snapshot helpers; no changes to scoring rates or weights."""
from datetime import timedelta
from collections import defaultdict
import pandas as pd
import streamlit as st
from model import parse_time


def lineup_note(row, now, failed=False, matched=False):
    if row.get('lineup') != 'Unconfirmed':
        return row.get('lineup', 'Unconfirmed')
    if parse_time(row['kickoff'])-now > timedelta(minutes=90):
        return 'Awaiting lineup window'
    if failed:
        return 'Lineup feed unavailable'
    if matched:
        return 'XI pending / player unmatched'
    return 'XI not verified by feed'


def tracking_rows(rows, now):
    """Mark metric leaders before display filters, using only pregame estimates."""
    groups=defaultdict(list)
    for row in rows:
        if parse_time(row['kickoff']) > now and row.get('available') and row.get('probability') is not None:
            groups[(row.get('league','eng.1'),str(row['fixture']))].append(row)
    result=[]
    for (league,fixture),group in groups.items():
        threat=max((r['goalThreat'] for r in group if r.get('goalThreat') is not None),default=None)
        anytime=max(r['probability'] for r in group)
        # Stable tie handling: both methods use the same name/id tie break.
        tie=lambda r:(r['name'],str(r['id']))
        top_t=min((r for r in group if r.get('goalThreat')==threat),key=tie)
        top_a=min((r for r in group if r['probability']==anytime),key=tie)
        scope=f'{league}:{fixture}'
        for row in group:
            result.append(dict(row,league=league,comparisonScope=scope,
                               topThreat=int(row['id']==top_t['id']),
                               topAnytime=int(row['id']==top_a['id'])))
    return result


def rank_comparison(graded):
    """Only compare fixtures for which both saved leaders have known outcomes."""
    required={'topThreat','topAnytime','comparisonScope','Scored'}
    if not required.issubset(graded.columns):
        return pd.DataFrame()
    records=[]
    for scope,g in graded.groupby('comparisonScope'):
        # Accept only single saved leaders, and flags exactly 0/1.
        t=pd.to_numeric(g['topThreat'],errors='coerce')
        a=pd.to_numeric(g['topAnytime'],errors='coerce')
        if not t.isin([0,1]).all() or not a.isin([0,1]).all() or t.sum()!=1 or a.sum()!=1:
            continue
        tr=g.loc[t==1].iloc[0];ar=g.loc[a==1].iloc[0]
        if pd.isna(tr['Scored']) or pd.isna(ar['Scored']):
            continue
        records.append({'Match':scope,'Goal Threat pick':tr['Player'],
                        'Final Anytime pick':ar['Player'],'Different picks':tr['Player']!=ar['Player'],
                        'Goal Threat scored':int(tr['Scored']),'Final Anytime scored':int(ar['Scored'])})
    return pd.DataFrame(records)


def render_rank_comparison(graded):
    result=rank_comparison(graded)
    if result.empty:
        st.caption('Metric comparison needs a full pregame comparison export and known results for both saved leaders.')
        return
    disagree=result[result['Different picks']]
    st.write(f"Saved top-pick comparison: **{len(result)}** settled matches; **{len(disagree)}** with different picks.")
    if len(disagree):
        st.write(f"On disagreements: Goal Threat **{disagree['Goal Threat scored'].sum()}/{len(disagree)}** scored; Final Anytime **{disagree['Final Anytime scored'].sum()}/{len(disagree)}** scored.")
    st.dataframe(result,hide_index=True,use_container_width=True)
    st.caption('Single top pick per match; ties use name then player ID. Missing outcomes and DNPs excluded. User CSV timestamps are not independently authenticated; small samples do not establish accuracy.')
