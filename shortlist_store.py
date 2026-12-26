"""Portable shortlist persistence in the page URL and a JSON backup; no server disk."""
import json
from datetime import date, timedelta


def decode_shortlist(value, today):
    if len(value)>8000:
        raise ValueError('Shortlist file/link is too large.')
    packet=json.loads(value)
    if not isinstance(packet,dict) or packet.get('version')!=1 or not isinstance(packet.get('matches'),dict):
        raise ValueError('Use a soccer shortlist backup.')
    result={}
    for day,ids in packet['matches'].items():
        parsed=date.fromisoformat(day)
        if not isinstance(ids,list) or len(ids)>150 or any(not isinstance(i,str) or not i.isdigit() or len(i)>15 for i in ids):
            raise ValueError('Invalid shortlist match IDs.')
        if today-timedelta(days=1)<=parsed<=today+timedelta(days=7):
            result[day]=set(ids)
    return result


def encode_shortlist(matches,today):
    packet={'version':1,'matches':{day:sorted(set(map(str,ids))) for day,ids in matches.items()
                                 if today-timedelta(days=1)<=date.fromisoformat(day)<=today+timedelta(days=7)}}
    value=json.dumps(packet,separators=(',',':'))
    decode_shortlist(value,today)
    return value
