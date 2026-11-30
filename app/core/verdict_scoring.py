"""Turns the model's reading of the sources into scores, using the tables shown to users (docs/verdict-scoring.md).

The model only says which numbered sources support, contradict or partly support each part of a claim. Every number
is computed here. The judging step follows CAAFC (arXiv 2605.12436, Fig. 6); the scoring replaces its Algorithm 1.
"""

import json
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.text_safety import clean_unicode_text, extract_json_candidate
from app.core.utils.domain_preferences import matches_preferred_domain
from app.core.utils.url import normalize_domain_name

try:
    from json_repair import repair_json
except ImportError:  # requirements.txt installs it; without it, unparsable replies are simply asked for again
    repair_json = None

VERSION = 6  # part of the verdict cache key: bump it when any number below changes

# A. Source weight: official sites (OFFICIAL_SOURCE_DOMAINS, with TRUSTED_SOURCES_FIRST), then the domain's credibility
OFFICIAL = ("official", 4)
OFFICIAL_CREDIBILITY = 1.0
TIERS = [(0.8, "high", 3), (0.6, "good", 2), (0.4, "limited", 1), (0.0, "low", 0)]
UNRATED = ("unrated", 1)

# B. Part score = 100 * (supporting + PRIOR) / (supporting + contradicting + 2 * PRIOR)
PRIOR = 2
SUPPORTED_ABOVE, CONTRADICTED_BELOW = 60, 40
# "Contradicted" can decide the whole verdict, so thin or unrated evidence alone never earns it
MIN_CONTRADICTING_WEIGHT, MIN_STRONGEST_WEIGHT = 3, 2

# The model's conclusion per part, and the list its sources must be in
FINDINGS = {"confirmed": "supports", "refuted": "contradicts", "unsettled": None}

# C. Final score: weighted average of the parts, then the lowest limit that applies
ROLE_WEIGHTS = {"main": 3, "detail": 1}
LIMITS = {"all_main_contradicted": 0, "some_main_contradicted": 30, "main_unverified": 50, "detail_contradicted": 70}


def source_tier(credibility: Optional[float]) -> tuple[str, int]:
    if credibility is None:
        return UNRATED
    return next((name, weight) for floor, name, weight in TIERS if credibility >= floor)


def is_official(url: str) -> bool:
    domains = settings.OFFICIAL_SOURCE_DOMAINS
    return settings.TRUSTED_SOURCES_FIRST and bool(domains) and matches_preferred_domain(url, domains)


def tier_of(source: Any) -> tuple[str, int]:
    return OFFICIAL if is_official(source.url) else source_tier(source.credibility_score)


def rank_sources(sources: List[Any]) -> List[Any]:
    """One entry per URL, by weight and then credibility, so the most trusted evidence comes first."""
    unique = {source.url: source for source in reversed(sources)}
    return sorted(unique.values(), key=lambda s: (-tier_of(s)[1], -(s.credibility_score or 0)))


def pick_sources(sources: List[Any], limit: int) -> List[Any]:
    """At most `limit` sources, taken in turn from each search (its most trusted first), then ranked.

    Ranking all sources first let one search's official pages fill every place, so a later, targeted search that found
    the story (from less trusted sites) never reached the verdict.
    """
    searches: Dict[Any, List[Any]] = {}
    for source in sources:
        searches.setdefault(getattr(source, "search_id", None), []).append(source)
    queues = [rank_sources(group) for group in searches.values()]
    picked, seen = [], set()
    while len(picked) < limit and any(queues):
        for queue in queues:
            while queue and queue[0].url in seen:
                queue.pop(0)
            if queue and len(picked) < limit:
                source = queue.pop(0)
                picked.append(source)
                seen.add(source.url)
    return rank_sources(picked)


def round_half_up(value: float) -> int:
    return int(value + 0.5)


def _load_json(raw: Optional[str]) -> Any:
    """The reply's JSON object. Llama often leaves out a closing "]" or garbles a key near the end, so a reply that
    doesn't parse is repaired (json-repair); everything is validated afterwards, so a bad repair is still rejected."""
    text = extract_json_candidate(raw or "")
    try:
        # raw_decode: the model sometimes adds a stray closing brace after a complete object
        return json.JSONDecoder().raw_decode(text)[0]
    except json.JSONDecodeError:
        pass
    closed = _close_subclaims(text)
    if closed:
        try:
            return json.JSONDecoder().raw_decode(closed)[0]
        except json.JSONDecodeError:
            pass
    # From the first "{" to the end: the extracted candidate stops at the last "}", cutting off a truncated tail
    start = (raw or "").find("{")
    repaired = repair_json(raw[start:], return_objects=True) if repair_json and start >= 0 else None
    if not isinstance(repaired, dict):
        raise ValueError("reply is not valid JSON")
    return repaired


def _close_subclaims(text: str) -> Optional[str]:
    """The most common break: the parts list is never closed ('..."partly": []}, "analysis": ...'). Insert its "]"."""
    key = text.find('"analysis"')
    before = text[:key].rstrip() if key > 0 else ""
    if not before.endswith(","):
        return None
    head = before[:-1].rstrip()
    if not head.endswith("}"):
        return None
    return head + "], " + text[key:]


def parse_judgement(
    raw: Optional[str],
    n_parts: int,
    n_sources: int,
    weights: Optional[List[int]] = None,
    roles: Optional[List[str]] = None,
    lenient: bool = False,
) -> Dict[str, Any]:
    """The model's judgement of every part, or ValueError. Numbers of no source are dropped; titles are unusable.

    `weights` are the sources' weights in order; without them each source counts 1 in the consistency check.
    `roles`, when given, replace the roles the model copied: they were decided before any evidence.
    `lenient` (the last attempt) scores a finding its sources point against as "unsettled" instead of rejecting it.
    """
    weight = (lambda n: weights[n - 1]) if weights else (lambda n: 1)
    try:
        data = _load_json(raw)
        by_id = {item["id"]: item for item in data["subclaims"]}
        if len(data["subclaims"]) != n_parts or set(by_id) != set(range(1, n_parts + 1)):
            raise ValueError("sub-claim ids don't match")
        parts = []
        for i in range(1, n_parts + 1):
            item = by_id[i]
            # The decomposer's roles when given; the model doesn't repeat them
            role = roles[i - 1] if roles else item.get("role")
            if role not in ROLE_WEIGHTS:
                raise ValueError(f"unknown role {role!r}")
            stances = {}
            for stance in ("supports", "contradicts", "partly"):
                # A missing list, or titles instead of numbers, must not pass for "no evidence"
                if any(type(n) is not int for n in item[stance]):
                    raise ValueError(f"{stance} holds something other than source numbers")
                stances[stance] = {n for n in item[stance] if 1 <= n <= n_sources}
            # On both sides means it does neither fully
            stances["partly"] |= stances["supports"] & stances["contradicts"]
            stances["supports"] -= stances["partly"]
            stances["contradicts"] -= stances["partly"]
            if item["finding"] not in FINDINGS:
                raise ValueError(f"unknown finding {item['finding']!r}")
            # The model sometimes files a source that refutes a part under "supports"
            opposite = {"confirmed": "contradicts", "refuted": "supports"}.get(item["finding"])
            # By weight: one official source can outweigh two weak ones that the model rightly discounted
            listed = {stance: sum(weight(n) for n in numbers) for stance, numbers in stances.items()}
            if opposite and listed[opposite] > listed[FINDINGS[item["finding"]]]:
                if not lenient:
                    raise ValueError(f"part {i}: finding {item['finding']!r} but sources listed the other way")
                # Repeated on every attempt, it is usually a part with a true and a false fact ("Saskatchewan is a
                # province and its largest city is Regina", refuted, with sources for the province listed as
                # supporting); failing the whole check over it helped no one
                item = {**item, "finding": "unsettled"}
            if item["finding"] == "confirmed" and not (stances["supports"] or stances["partly"]):
                raise ValueError(f"part {i}: confirmed without a source")
            if item["finding"] == "refuted" and not (stances["contradicts"] or stances["partly"]):
                raise ValueError(f"part {i}: refuted without a source")
            if item["finding"] == "unsettled":
                # Support needs the model to confirm the part, so an unsettled part's supporting sources count only
                # partly (half to each side); contradicting sources still count, as a refutation needs no confirmation
                stances = {**stances, "supports": set(), "partly": stances["partly"] | stances["supports"]}
            parts.append(
                {
                    "role": role,
                    "reason": clean_unicode_text(item.get("reason")),
                    **stances,
                }
            )
        analysis = clean_unicode_text(data["analysis"]).strip()
        if not analysis:
            raise ValueError("empty analysis")
        corrected = data.get("corrected_claim")
        corrected = clean_unicode_text(corrected).strip() if isinstance(corrected, str) else ""
        if corrected.lower() in ("null", "none"):
            corrected = ""
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
        raise ValueError(f"unusable judgement: {e!r}") from e
    if all(part["role"] == "detail" for part in parts):
        for part in parts:
            part["role"] = "main"  # a claim always has a main point
    return {"parts": parts, "analysis": analysis, "corrected_claim": corrected or None}


def _weights(sources: List[Any]) -> List[int]:
    """Weight per distinct domain, so several pages of one site count once."""
    by_domain: Dict[str, int] = {}
    for source in sources:
        domain = normalize_domain_name(source.url)
        by_domain[domain] = max(by_domain.get(domain, 0), tier_of(source)[1])
    return list(by_domain.values())


def score_part(supports: List[Any], contradicts: List[Any], partly: List[Any]) -> Dict[str, Any]:
    against, half = _weights(contradicts), sum(_weights(partly)) / 2
    support_weight, contradict_weight = sum(_weights(supports)) + half, sum(against) + half
    score = round_half_up(100 * (support_weight + PRIOR) / (support_weight + contradict_weight + 2 * PRIOR))
    weak = sum(against) < MIN_CONTRADICTING_WEIGHT or max(against, default=0) < MIN_STRONGEST_WEIGHT
    raised = score < CONTRADICTED_BELOW and weak
    if raised:
        score = CONTRADICTED_BELOW
    if score > SUPPORTED_ABOVE:
        label = "supported"
    elif score < CONTRADICTED_BELOW:
        label = "contradicted"
    else:
        label = "mixed" if support_weight and contradict_weight else "unverified"
    return {
        "score": score,
        "label": label,
        "support_weight": support_weight,
        "contradict_weight": contradict_weight,
        "weak_contradiction": raised,
    }


def combine(parts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Final score from scored parts ("role", "score", "label"), with the average and limit that produced it."""
    total = sum(ROLE_WEIGHTS[p["role"]] for p in parts)
    average = round_half_up(sum(ROLE_WEIGHTS[p["role"]] * p["score"] for p in parts) / total)
    main = [p["label"] for p in parts if p["role"] == "main"]
    if all(label == "contradicted" for label in main):
        limit = "all_main_contradicted"
    elif "contradicted" in main:
        limit = "some_main_contradicted"
    elif any(label != "supported" for label in main):
        limit = "main_unverified"
    elif any(p["label"] == "contradicted" for p in parts):
        limit = "detail_contradicted"
    else:
        limit = None
    maximum = LIMITS[limit] if limit else None
    return {
        "average": average,
        "limit": limit,
        "limit_value": maximum,
        "final_score": average if maximum is None else min(average, maximum),
    }


def build_details(subclaims: List[str], judgement: Dict[str, Any], sources: List[Any]) -> Dict[str, Any]:
    """Everything the result page shows. `sources` is the numbered list the model saw."""

    def shown(source):
        tier, weight = tier_of(source)
        return {
            "title": clean_unicode_text(source.title),
            "url": source.url,
            "credibility_score": source.credibility_score,
            "tier": tier,
            "weight": weight,
        }

    parts = []
    for text, part in zip(subclaims, judgement["parts"]):
        picked = {s: [sources[n - 1] for n in sorted(part[s])] for s in ("supports", "contradicts", "partly")}
        parts.append(
            {
                "text": clean_unicode_text(text),
                "role": part["role"],
                "reason": part["reason"],
                **score_part(**picked),
                **{stance: [shown(source) for source in listed] for stance, listed in picked.items()},
            }
        )
    rated = [s.credibility_score for s in sources if s.credibility_score is not None]
    needs_correction = any(p["label"] in ("contradicted", "mixed") for p in parts)
    return {
        "version": VERSION,
        "subclaims": parts,
        **combine(parts),
        # A supported or merely unverified claim is not corrected, whatever the model wrote
        "corrected_claim": judgement["corrected_claim"] if needs_correction else None,
        "sources": {
            "average": sum(rated) / len(rated) if rated else None,
            "rated": len(rated),
            "total": len(sources),
        },
    }
