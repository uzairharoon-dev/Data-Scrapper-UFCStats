"""Compact fight-card digest of a ufc.com event page or its live stats feed.

During an event the page HTML keeps its result fields empty; the page's JavaScript fills them from a
live stats JSON feed. So live_event reads that feed (parse_live_feed, URL from live_feed_url) and
falls back to the page markup (parse_card), which carries results only once ufc.com rebuilds the page
after the event. Both return the same bouts, one line per bout. The digest is both the change signal
(its hash) and what the live agent reads.
"""
import datetime
import hashlib
import json

from selectolax.lexbor import LexborHTMLParser


def _text(node):
    return " ".join(node.text(separator=" ").split()) if node is not None else ""


def _outcome(corner):
    """'Win', 'Loss', 'Draw', 'NC' or '' for one corner."""
    for node in corner.css("[class*='c-listing-fight__outcome--']") if corner is not None else []:
        text = _text(node)
        if text:
            return text
    return ""


def parse_card(html):
    """Return a list of bouts: {fight_id, weight_class, red, blue, red_outcome, blue_outcome, round, time, method}."""
    tree = LexborHTMLParser(html)
    bouts = []
    for fight in tree.css(".c-listing-fight"):
        results = {}
        for result in fight.css(".c-listing-fight__results--desktop .c-listing-fight__result"):
            label = _text(result.css_first(".c-listing-fight__result-label"))
            value = _text(result.css_first(".c-listing-fight__result-text"))
            if label and value:
                results[label.lower()] = value
        bouts.append({
            "fight_id": fight.attributes.get("data-fmid") or "",
            "weight_class": _text(fight.css_first(".c-listing-fight__class--desktop .c-listing-fight__class-text"))
                            or _text(fight.css_first(".c-listing-fight__class-text")),
            "red": _text(fight.css_first(".c-listing-fight__corner-name--red")),
            "blue": _text(fight.css_first(".c-listing-fight__corner-name--blue")),
            "red_outcome": _outcome(fight.css_first(".c-listing-fight__corner-body--red")),
            "blue_outcome": _outcome(fight.css_first(".c-listing-fight__corner-body--blue")),
            "round": results.get("round", ""),
            "time": results.get("time", ""),
            "method": results.get("method", ""),
        })
    return bouts


def live_feed_url(html):
    """The live stats feed URL named in the page's Drupal settings, or None when the page has none."""
    node = LexborHTMLParser(html).css_first("script[data-drupal-selector='drupal-settings-json']")
    try:
        settings = json.loads(node.text()) if node is not None else {}
    except ValueError:
        return None
    base = (settings.get("ufcLiveStatsApi") or {}).get("baseUrl")
    event_fmid = (settings.get("eventLiveStats") or {}).get("event_fmid")
    if not base or not str(event_fmid or "").isdigit():
        return None
    return f"{base.rstrip('/')}/event/live/{event_fmid}.json"


def _outcome_label(fighter):
    outcome = (fighter.get("Outcome") or {}).get("Outcome") or ""
    return "NC" if outcome.lower() in ("nc", "no contest") else outcome


def parse_live_feed(text):
    """Bouts from the live stats feed, in parse_card's shape plus final (the feed marks the bout over)."""
    detail = json.loads(text).get("LiveEventDetail") or {}
    bouts = []
    for fight in sorted(detail.get("FightCard") or [], key=lambda f: f.get("FightOrder") or 0):
        corners = {(f.get("Corner") or "").lower(): f for f in fight.get("Fighters") or []}
        red, blue = corners.get("red", {}), corners.get("blue", {})
        result = fight.get("Result") or {}
        weight = (fight.get("WeightClass") or {}).get("Description") or ""
        bouts.append({
            "fight_id": str(fight.get("FightId") or ""),
            "weight_class": f"{weight} Bout" if weight else "",
            "red": _feed_name(red),
            "blue": _feed_name(blue),
            "red_outcome": _outcome_label(red),
            "blue_outcome": _outcome_label(blue),
            "round": str(result.get("EndingRound") or ""),
            "time": result.get("EndingTime") or "",
            "method": result.get("Method") or "",
            "final": fight.get("Status") == "Final",
        })
    return bouts


def _feed_name(fighter):
    name = fighter.get("Name") or {}
    return " ".join(part for part in (name.get("FirstName"), name.get("LastName")) if part)


def bout_line(bout):
    def corner(name, outcome):
        return f"{name} [{outcome}]" if outcome else name

    line = f"{bout['weight_class']}: {corner(bout['red'], bout['red_outcome'])} vs {corner(bout['blue'], bout['blue_outcome'])}"
    if bout["method"]:
        line += f" | {bout['method']} | round {bout['round']} | {bout['time']}"
    return line


def has_result(bout):
    return bool(bout["method"] and (bout["red_outcome"] or bout["blue_outcome"]))


def bout_over(bout):
    """Finished with a result, or marked final by the feed (a cancelled bout never gets one)."""
    return has_result(bout) or bool(bout.get("final"))


def card_fingerprint(bouts):
    """Hash of every bout's names and result; changes when a result is posted, not on odds or timers."""
    lines = sorted(f"{b['fight_id']}|{bout_line(b)}" for b in bouts)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def event_start(html):
    """Earliest card-section start time on a ufc.com event page, as a UTC datetime, or None.

    Each section ("Early Prelims", "Prelims", "Main Card") carries a Unix timestamp in
    .c-event-fight-card-broadcaster__time[data-timestamp].
    """
    tree = LexborHTMLParser(html)
    stamps = [int(node.attributes["data-timestamp"])
              for node in tree.css(".c-event-fight-card-broadcaster__time[data-timestamp]")
              if (node.attributes.get("data-timestamp") or "").isdigit()]
    return datetime.datetime.fromtimestamp(min(stamps), datetime.timezone.utc) if stamps else None
