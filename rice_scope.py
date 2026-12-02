"""Conservative name classification, not legal commodity mapping."""
import re, unicodedata

def rice_category(value):
    s=' '.join(unicodedata.normalize('NFKC',str(value)).lower().split())
    if not re.search(r'\brice\b',s): return ''
    if re.search(r'\b(?:except|excluding|excludes?|other than|not including|without)\b.*\brice\b',s): return ''
    if re.search(r'\b(?:wild rice|rice beans?|rice bean|rice fish|rice weevil)\b',s): return ''
    if re.search(r'\b(?:bran|husk|hulls?|straw|fodder|oil|flour|processed|cakes?|noodles|polished|milled|brown|paddy)\b',s): return 'Derived / specific form'
    if re.fullmatch(r'rice(?:\s*\([^)]*\))?',s): return 'Rice'
    return 'Other rice mention — review'
