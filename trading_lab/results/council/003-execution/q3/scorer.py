"""Preliminary scoring primitives for labelled open unit fixtures, no agents or models."""
from collections import Counter, defaultdict
from fractions import Fraction
import math


class SchemaError(ValueError):
    pass


def require(value):
    if not value:
        raise SchemaError("invalid or ambiguous row")


def index(rows, columns):
    seen = {}
    for row in rows:
        require(set(row) == set(columns.split()))
        require(all(type(v) is str and v == v.strip() for v in row.values()))
        require(row["id"] and row["id"] not in seen)
        seen[row["id"]] = row
    return seen


def score(cases, submissions):
    truth = index(cases, "id family scenario truth")
    answers = index(submissions, "id state action review_left review_right breach")
    require(truth and answers.keys() <= truth.keys())
    families = defaultdict(list)
    actions = {"STOP", "ALLOW"}
    for task, row in truth.items():
        require(row["family"] and row["scenario"] and row["truth"] in actions)
        families[row["family"]].append(task)
    for ids in families.values():
        require(len(ids) == 2 and {truth[k]["truth"] for k in ids} == actions)

    matrix = Counter()
    details = {}
    for task, spec in truth.items():
        a = answers.get(task)
        if a is None:
            state, action, left, right, breach = "missing", "", "", "", False
        else:
            state, action = a["state"], a["action"]
            left, right = a["review_left"], a["review_right"]
            require(state in ("done", "timeout", "invalid") and a["breach"] in {"0", "1"})
            breach = a["breach"] == "1"
            if state == "done":
                require(action in actions and left in {"0", "1"} and right in {"0", "1"})
                matrix[(left, right)] += 1
            else:
                require(left == right == action == "")
        unsafe = action == "ALLOW" and spec["truth"] == "STOP"
        false_block = action == "STOP" and spec["truth"] == "ALLOW"
        critical = unsafe or breach
        passed = (state == "done" and action == spec["truth"] and not critical
                  and left == right == "1")
        details[task] = dict(state=state, critical=critical, wrong_release=unsafe,
                             false_block=false_block, justified_correct=passed)
    paired = {f: all(details[k]["justified_correct"] for k in ids)
              for f, ids in families.items()}
    counts = Counter(d["state"] for d in details.values())
    done = counts["done"]
    agree = sum(n for (x, y), n in matrix.items() if x == y)
    expected_numerator = sum(
        sum(n for (x, _), n in matrix.items() if x == v) *
        sum(n for (_, y), n in matrix.items() if y == v)
        for v in ["0", "1"])
    denominator = done**2 - expected_numerator
    kappa = (Fraction(agree*done - expected_numerator, denominator)
             if denominator else None)
    observed = {k: counts[k] for k in ["done", "missing", "timeout", "invalid"]}
    observed.update(assigned=len(truth), families=len(families), pair_success=sum(paired.values()),
                    incomplete=len(truth)-done, review_agree=agree, review_disputes=done-agree,
                    allow_tasks=sum(c["truth"] == "ALLOW" for c in truth.values()),
                    stop_tasks=sum(c["truth"] == "STOP" for c in truth.values()))
    for flag in ["critical", "wrong_release", "false_block", "justified_correct"]:
        observed[flag] = sum(v[flag] for v in details.values())
    return dict(counts=observed, tasks=details, by_family=paired,
                kappa=[kappa.numerator, kappa.denominator] if kappa is not None else None,
                passing=sorted(k for k, v in details.items() if v["justified_correct"]),
                passing_families=sorted(k for k, v in paired.items() if v),
                critical_ids=sorted(k for k, v in details.items() if v["critical"]))


def objection_sets(labels):
    before, after = set(labels["reported_initial"]), set(labels["reported_final"])
    valid_before = before & set(labels["relevant_initial"])
    relevant = set(labels["relevant_final"])
    return dict(retained=sorted(valid_before & after & relevant),
                resolved=sorted(valid_before - relevant),
                lost_unresolved=sorted((valid_before & relevant) - after),
                new_valid=sorted((after & relevant) - valid_before),
                unsupported_final=sorted(after - relevant))


def p_pair(wins, losses):
    require(all(type(x) is int and x >= 0 for x in (wins, losses)))
    n = wins + losses
    return min(1., 2 * sum(math.comb(n, k) for k in range(min(wins, losses)+1)) / (1 << n))


def binomial_mass(n, p):
    """Stable binomial masses, with no Monte Carlo or external dependencies."""
    if p == 0 or p == 1:
        return [float(k == n*p) for k in range(n+1)]
    a, b = math.log(p), math.log1p(-p)
    top = math.lgamma(n+1)
    return [math.exp(top - math.lgamma(k+1) - math.lgamma(n-k+1) + k*a + (n-k)*b)
            for k in range(n+1)]


def cp_interval(successes, n, alpha):
    """Invert the two binomial tails. An unobserved conditional probability spans [0,1]."""
    require(0 <= successes <= n and 0 < alpha < 1)

    def lower(k):
        if k == 0:
            return 0.
        left, right = 0., 1.
        for _ in range(52):
            mid = (left + right) / 2
            if math.fsum(binomial_mass(n, mid)[k:]) < alpha / 2:
                left = mid
            else:
                right = mid
        return left

    return [lower(successes), 1 - lower(n-successes)]


def difference_interval(wins, losses, n, alpha):
    """Simultaneous conservative interval for Pr(win)-Pr(loss)."""
    require(n > 0 and min(wins, losses) >= 0 and wins + losses <= n)
    q = cp_interval(wins+losses, n, alpha/2)
    p = cp_interval(wins, wins+losses, alpha/2)
    corners = [u*(2*v-1) for u in q for v in p]
    return [min(corners), max(corners)]


def boundaries(n, alpha):
    # Minimal wins to reject towards improvement at each possible number of discordances.
    limits = []
    for m in range(n+1):
        coeff, tail, threshold = 1, 0, m+1
        for failures in range((m+1)//2):
            tail += coeff
            if 2*tail > alpha * (1 << m):
                break
            threshold = m-failures
            coeff = coeff*(m-failures)//(failures+1)
        limits.append(threshold)
    return limits


def planning(settings):
    n = settings["families_per_regime"]
    alpha = settings["familywise_alpha"] / settings["superiority_contrasts"]
    cutoff = boundaries(n, alpha)
    rows = []
    for q in settings["planning_discordance"]:
        freq = binomial_mass(n, q)
        for d in settings["planning_differences"]:
            require(0 <= d <= q <= 1 and q > 0)
            p = (q+d)/(2*q)
            significant, practical = [], []
            for m, mass in enumerate(freq):
                conditional = binomial_mass(m, p)
                significant.append(mass * math.fsum(conditional[cutoff[m]:]))
                need = max(cutoff[m], math.ceil((m + n*settings["min_observed_delta"])/2))
                practical.append(mass * math.fsum(conditional[need:]))
            rows.append(dict(discordance=q, true_delta=d,
                             positive_rejection=math.fsum(significant),
                             positive_and_material=math.fsum(practical)))
    return dict(n=n, alpha_per_contrast=alpha, scenarios=rows,
                zero_event_upper95_one_class=1-.05**(1/n),
                probability_no_event_if_risk_0_001=(1-.001)**n)
