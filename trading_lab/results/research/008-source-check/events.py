"""008. Narrow, offline, byte-to-claim adapters. No URL fetch or action interface."""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
from zoneinfo import ZoneInfo

UTC = timezone.utc
ZONES = {"Asia/Shanghai", "Asia/Tokyo", "Europe/Berlin", "UTC"}
LOCAL = r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}"
SCALE = {"元": 1, "万元": 10_000, "亿元": 100_000_000, "亿 CNY": 100_000_000}
LABEL = {"事实": "fact", "更正": "correction", "预期": "expectation", "预测": "forecast",
         "解读": "interpretation", "否认": "refutation"}
SOURCES = {"bank", "wire", "desk", "poll", "editor", "model", "other"}
FIELDS = {"source", "version", "origin", "parent", "copy_of", "zone", "seen", "ready", "sha256"}
DOC = re.compile(
    r"合成公告 (?P<issue>[0-9]{4}-[0-9]{3})\n"
    r"操作时间：(?P<event>[^\n]{1,24})\n发布时间：(?P<printed>[^\n]{1,24})\n"
    r"(?P<label>事实|更正|预期|预测|解读|否认) 隔夜逆回购成交量：(?P<quantity>[^\n]{1,32})\n?"
)
TRANSCRIPT = "f5efd94c16ebe6c3f5f934abee6186a7cfa27a35469406fc0814c5b1e33c8bbd"
REF = "1cb516f738e58366b72ac3616353627bf3af50da"
URL = ("https://www.pbc.gov.cn/zhengcehuobisi/125207/125213/125431/125475/"
       "2026121108493130809/index.html")


class Invalid(ValueError):
    """Only fixed reason codes may cross the rejection boundary."""


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def utc_second(s):
    if not isinstance(s, str) or not re.fullmatch(LOCAL.replace(" ", "T") + "Z", s):
        raise Invalid("utc_seconds_required")
    try:
        datetime.fromisoformat(s)
    except ValueError:
        raise Invalid("invalid_utc_date") from None
    return s


def to_utc(local, zone):
    """Require a unique local instant. Both nonexistent times and folds fail closed."""
    if not isinstance(local, str) or not re.fullmatch(LOCAL, local):
        raise Invalid("local_seconds_required")
    try:
        dt = datetime.fromisoformat(local)
    except ValueError:
        raise Invalid("invalid_local_date") from None
    if not isinstance(zone, str) or zone not in ZONES:
        raise Invalid("zone_unknown")
    z = ZoneInfo(zone)
    instants = set()
    for fold in (0, 1):
        try:
            u = dt.replace(tzinfo=z, fold=fold).astimezone(UTC)
            if u.astimezone(z).replace(tzinfo=None) == dt:
                instants.add(u)
        except OverflowError:
            raise Invalid("utc_out_of_range") from None
    if not instants:
        raise Invalid("nonexistent_local_time")
    if len(instants) != 1:
        raise Invalid("ambiguous_local_time")
    return instants.pop().isoformat().replace("+00:00", "Z")


def amount(text):
    m = re.fullmatch(r"((?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,8})?)(亿元|万元|元|亿 CNY)", text)
    if not m:
        raise Invalid("amount_or_unit")
    n, unit = m.groups()
    yuan = Decimal(n) * SCALE[unit]
    if yuan != yuan.to_integral_value():
        raise Invalid("fractional_yuan")
    return {"text_number": n, "unit": unit, "gross_cny": int(yuan)}


def base(raw):
    return dict(schema="008.1", document_sha256=sha(raw), event_type="overnight_reverse_repo",
                authentication="UNKNOWN", independence="UNKNOWN", consensus=None,
                surprise=None, market_eligible=False)


def transcript(raw):
    """Parse just the pinned, already published *secondary* local reference."""
    if sha(raw) != TRANSCRIPT:
        raise Invalid("transcript_changed")
    line = raw.splitlines()[57]
    text = line.decode("utf-8")
    m = re.match(r"- PBOC, ([0-9.]+), сообщение ([0-9]+): (\S+) \. Отображаемое время "
                 r"([0-9:]+), overnight reverse repo, ([0-9]+) (亿 CNY) = ([0-9]+) млрд CNY,", text)
    if not m or m[3] != URL:
        raise Invalid("transcript_shape")
    value = amount(m[5] + m[6])
    if value["gross_cny"] != int(m[7]) * 10**9:
        raise Invalid("transcript_units_disagree")
    printed = datetime.strptime(m[1], "%d.%m.%Y").date().isoformat() + " " + m[4]
    return dict(base(raw), mode="secondary_only", event_id=f"S01-{printed[:10]}-{m[2]}",
                claim_id="007-L58-" + sha(line), subject="PBOC", language="ru",
                source_id="007", cited_source="S01", cited_url=m[3], origin=None,
                version=REF, primary_version=None, primary_sha256=None, line_sha256=sha(line),
                kind="fact", value=value, event_at=None, printed_local=printed, zone=None,
                claimed_published_at=None, first_observed_at=None, available_at=None,
                parent=None, copy_of=None, audit_only=True,
                reasons=["secondary_only", "zone_unknown", "primary_version_unknown",
                         "event_time_unknown", "observation_unknown", "availability_unknown"])


def check_receipt(r):
    if not isinstance(r, dict) or set(r) != FIELDS:
        raise Invalid("receipt_fields")
    if not isinstance(r["source"], str) or r["source"] not in SOURCES:
        raise Invalid("source")
    if type(r["version"]) is not int or not 1 <= r["version"] <= 999:
        raise Invalid("version")
    if r["origin"] is not None and (not isinstance(r["origin"], str)
                                     or r["origin"] not in SOURCES):
        raise Invalid("origin")
    for k in ("parent", "copy_of"):
        if r[k] is not None and (not isinstance(r[k], str)
                                 or not re.fullmatch(r"[a-z]{3,8}-v[1-9][0-9]{0,2}", r[k])):
            raise Invalid("reference")
    if r["zone"] is not None and (not isinstance(r["zone"], str) or r["zone"] not in ZONES):
        raise Invalid("zone_unknown")


def parse(raw, r):
    check_receipt(r)
    if len(raw) > 1024:
        raise Invalid("size")
    if sha(raw) != r["sha256"]:
        raise Invalid("hash_mismatch")
    try:
        m = DOC.fullmatch(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise Invalid("encoding") from None
    if not m:
        raise Invalid("document_shape")
    kind = LABEL[m["label"]]
    change = kind in {"correction", "refutation"}
    if change != bool(r["parent"]) or (change and r["copy_of"]):
        raise Invalid("lineage")
    if (r["version"] > 1) != change:
        raise Invalid("version_chain")
    value = amount(m["quantity"])
    problems = []
    zone = r["zone"]
    if zone is None:
        problems.append("zone_unknown")

    def clock(field):
        local = m[field]
        if local == "未知":
            problems.append(field + "_unknown")
            return None
        if zone is None:
            # Validate the local spelling, never assign a default zone.
            if not re.fullmatch(LOCAL, local):
                raise Invalid("local_seconds_required")
            try:
                datetime.fromisoformat(local)
            except ValueError:
                raise Invalid("invalid_local_date") from None
            return None
        return to_utc(local, zone)

    event, pub = clock("event"), clock("printed")
    seen, ready = r["seen"], r["ready"]
    for key, stamp in (("observation", seen), ("availability", ready)):
        if stamp is None:
            problems.append(key + "_unknown")
        else:
            utc_second(stamp)
    if (pub and seen and pub > seen) or (seen and ready and seen > ready):
        raise Invalid("clock_order")
    if event and pub and kind in {"fact", "correction", "refutation"} and event > pub:
        raise Invalid("future_fact")
    if event and ready and kind in {"expectation", "forecast"} and ready >= event:
        raise Invalid("not_pre_event")
    return dict(base(raw), mode="synthetic", subject="SIM-CENTRAL-BANK", language="zh",
                event_id="SIM-" + m["issue"], claim_id=f"{r['source']}-v{r['version']}",
                source_id=r["source"], version=r["version"], origin=r["origin"],
                parent=r["parent"], copy_of=r["copy_of"], kind=kind, value=value,
                event_at=event, printed_local=m["printed"], zone=zone, claimed_published_at=pub,
                first_observed_at=seen, available_at=ready, audit_only=bool(problems),
                reasons=problems)


def normalize(raw, receipt):
    try:
        return parse(raw, receipt)
    except Invalid as exc:
        return {"mode": "rejected", "document_sha256": sha(raw), "reasons": [str(exc)],
                "market_eligible": False, "audit_only": True}
