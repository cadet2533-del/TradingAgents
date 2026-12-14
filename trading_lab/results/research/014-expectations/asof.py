from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal

@dataclass(frozen=True)
class Forecast:
    key: str
    period: str
    unit: str
    basis: str
    value: Decimal
    observation: datetime
    public_by: datetime | None
    ready_by: datetime | None
    evidence: str


def surprise(f: Forecast, *, key, period, unit, basis, release, actual, actual_ready, decision):
    if f.evidence != 'verified' or f.public_by is None or f.ready_by is None or actual_ready is None:
        return None
    times = (f.observation, f.public_by, f.ready_by, release, actual_ready, decision)
    if any(t.tzinfo is None or t.utcoffset() is None for t in times):
        return None
    if not (f.observation <= f.public_by <= f.ready_by < release <= actual_ready <= decision):
        return None
    if (f.key, f.period, f.unit, f.basis) != (key, period, unit, basis):
        return None
    if not f.value.is_finite() or not actual.is_finite():
        return None
    return actual - f.value

if __name__ == '__main__':
    def d(day, hour=0): return datetime(2024, 1, day, hour, tzinfo=timezone.utc)
    # Synthetic timestamps and verification state; not evidence of historical receipt.
    f = Forecast('IPCA','2023-12','percent','monthly',Decimal('0.41'),d(5),d(8,12),d(8,13),'verified')
    args = dict(key='IPCA',period='2023-12',unit='percent',basis='monthly',release=d(11,12),actual=Decimal('0.56'),actual_ready=d(11,13),decision=d(11,14))
    cases = [
        ('valid', f, {}, Decimal('0.15')),
        ('public unknown',replace(f,public_by=None),{},None),
        ('receipt unknown',replace(f,ready_by=None),{},None),
        ('late publication',replace(f,public_by=d(12),ready_by=d(12)),{},None),
        ('late receipt',replace(f,ready_by=d(12)),{},None),
        ('at release',replace(f,ready_by=d(11,12)),{},None),
        ('unverified',replace(f,evidence='documentary'),{},None),
        ('wrong period',f,{'period':'2023'},None),
        ('wrong basis',f,{'basis':'annual'},None),
        ('wrong unit',f,{'unit':'fraction'},None),
        ('future fact',f,{'decision':d(11,12)},None),
        ('fact receipt unknown',f,{'actual_ready':None},None),
        ('naive datetime',replace(f,ready_by=d(8,13).replace(tzinfo=None)),{},None),
        ('nan',replace(f,value=Decimal('NaN')),{},None),
        ('impossible chronology',replace(f,public_by=d(4)),{},None),
    ]
    for name,row,overrides,expected in cases:
        got=surprise(row,**(args|overrides)); assert got==expected,(name,got,expected)
        print('PASS',name)
    print(f'{len(cases)}/{len(cases)} synthetic tests; no prices')
    print('monthly full vs recent:',Decimal('0.56')-Decimal('0.41'),Decimal('0.56')-Decimal('0.48'))
    print('relative difference in surprise magnitude:',(Decimal('0.15')-Decimal('0.08'))/Decimal('0.15'))
