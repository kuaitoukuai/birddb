# -*- coding: utf-8 -*-
"""Shared enum normalizer: exact match first, longest-prefix match second.
Avoids '亚成鸟' -> '成鸟' caused by short-substring-first matching.
"""
import re

def norm_enum(v, allowed, default="不确定"):
    if v is None:
        return default
    s = str(v).strip()
    if not s:
        return default
    # 1) exact match
    for a in allowed:
        if s == a:
            return a
    # 2) longest-substring match (so 亚成鸟 wins over 成鸟)
    hits = [a for a in allowed if a and a in s]
    if hits:
        return max(hits, key=len)
    # 3) normalize spaces/punctuation then exact
    s2 = re.sub(r"[\s:：/\\|（）()\[\]【】，,。.]", "", s)
    for a in allowed:
        if s2 == a:
            return a
    hits2 = [a for a in allowed if a and a in s2]
    if hits2:
        return max(hits2, key=len)
    return default
