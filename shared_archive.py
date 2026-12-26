"""Read durable public model snapshots published by the scheduled repository job."""
from datetime import datetime,timezone
import streamlit as st
from data_source import fetch_url
from pregame_archive import validate_rows,match_snapshot

ARCHIVE_URL='https://raw.githubusercontent.com/Acethemvp82/soccer-goal-match/soccer-pregame-data/pregame-archive.json'


@st.cache_data(ttl=120,show_spinner=False)
def load_shared_archive():
    packet=fetch_url(ARCHIVE_URL)
    if not isinstance(packet,dict) or packet.get('version')!=1 or not isinstance(packet.get('boards'),list):
        raise ValueError('Automatic archive format unavailable.')
    if len(packet['boards'])>300:
        raise ValueError('Automatic archive exceeds supported size.')
    return packet


def lookup_shared(game,document,now):
    valid={}
    for i,packet in enumerate(document['boards']):
        try:
            rows=validate_rows(packet['rows'],now)
            valid[i]=dict(packet,rows=rows,origin='Automatically saved before kickoff')
        except (ValueError,TypeError,KeyError):
            continue
    return match_snapshot(valid,game)
