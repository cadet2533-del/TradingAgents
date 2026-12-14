// Synthetic normalized contract diagnostic only. Not a venue adapter. Reproduce: node diagnostic.mjs
function uint(s,allowZero=true){if(typeof s!=="string"||! /^(0|[1-9][0-9]{0,29})$/.test(s))return null;const n=BigInt(s);return !allowZero&&n===0n?null:n;}

function timeGate(e,decision,maxAge){if(!e||!Number.isSafeInteger(decision)||!Number.isSafeInteger(maxAge)||maxAge<0)return false;const {eventLo,eventHi,receiveLo,receiveHi,readyHi}=e;if(![eventLo,eventHi,receiveLo,receiveHi,readyHi].every(Number.isSafeInteger))return false;return eventLo>=0&&eventLo<=eventHi&&eventHi<=receiveLo&&receiveLo<=receiveHi&&receiveHi<=readyHi&&readyHi<=decision&&decision-eventLo<=maxAge;}

function liveEligible(e,decision,maxAge){return e?.mode==="prospective"&&e?.rights==="approved"&&e?.coverage==="verified"&&e?.evidence==="verified"&&timeGate(e,decision,maxAge);}

function identity(e){return [e?.venue,e?.instrument,e?.schema,e?.stream,e?.unitsVersion,e?.depthMode].every(x=>typeof x==="string"&&x.length>0&&x.length<200)?JSON.stringify([e.venue,e.instrument,e.schema,e.stream,e.unitsVersion,e.depthMode]):null;}

function parseLevels(levels,snapshot){if(!Array.isArray(levels)||levels.length>10000)return null;const m=new Map();for(const x of levels){if(!Array.isArray(x)||x.length!==2)return null;const p=uint(x[0],false),q=uint(x[1]);if(p===null||q===null||(snapshot&&q===0n)||m.has(p))return null;m.set(p,q);}return m;}

function sorted(m,bid){return [...m].sort((a,b)=>a[0]===b[0]?0:(a[0]>b[0]?(bid?-1:1):(bid?1:-1)));}

function bookStep(state,e,decision,maxAge){const fail=reason=>({valid:false,reason,book:null});if(!liveEligible(e,decision,maxAge))return fail("ineligible");const id=identity(e),seq=uint(e.seq);if(!id||seq===null||!["snapshot","delta","heartbeat"].includes(e.kind))return fail("schema");const snapshot=e.kind==="snapshot";const b=parseLevels(e.bids,snapshot),a=parseLevels(e.asks,snapshot);if(!b||!a)return fail("levels");let bids,asks,depthEvent=e;
if(snapshot){if(!["full","bounded-snapshot"].includes(e.depthMode))return fail("unknown_depth");if(e.prev!==null)return fail("snapshot_prev");if(state?.valid&&state.book.id===id&&seq<=state.book.seq)return fail("snapshot_regression");bids=b;asks=a;}
else{if(!state?.valid||state.book.id!==id)return fail("need_snapshot");const old=state.book;const prev=uint(e.prev);if(prev===null||prev!==old.seq||e.receiveLo<old.lastReceiveHi)return fail("gap_or_reorder");if(e.kind==="heartbeat"){if(seq!==old.seq||a.size||b.size)return fail("invalid_heartbeat");return {valid:true,reason:"heartbeat",book:{...old,lastReceiveHi:e.receiveHi}};}
if(seq<=old.seq)return fail("reset_or_duplicate");if(e.depthMode!=="full")return fail("bounded_delta_unsupported");bids=new Map(old.bids);asks=new Map(old.asks);for(const [p,q] of b)q===0n?bids.delete(p):bids.set(p,q);for(const [p,q] of a)q===0n?asks.delete(p):asks.set(p,q);}
if(!bids.size||!asks.size||bids.size>10000||asks.size>10000||sorted(bids,true)[0][0]>=sorted(asks,false)[0][0])return fail("empty_crossed_or_oversize");
return {valid:true,reason:"ok",book:{id,seq,bids,asks,depthEvent,lastReceiveHi:e.receiveHi}};}

function bookAt(state,decision,maxAge){return state?.valid&&liveEligible(state.book.depthEvent,decision,maxAge)?state.book:null;}

function sweepBuy(state,qty,decision,maxAge){const b=bookAt(state,decision,maxAge),wanted=uint(qty,false);if(!b||wanted===null)return null;let left=wanted,notional=0n;for(const [p,q] of sorted(b.asks,false)){const take=q<left?q:left;notional+=take*p;left-=take;if(left===0n)break;}return {status:left===0n?"visible_full":"insufficient_visible_depth",filledLots:(wanted-left).toString(),unfilledLots:left.toString(),vwapTickNumerator:left===0n?notional.toString():null,vwapTickDenominator:left===0n?wanted.toString():null};}

function liquidationAt(e,decision,maxAge){if(!liveEligible(e,decision,maxAge)||!identity(e)||e.venue!=="bybit"||!["Buy","Sell"].includes(e.side)||uint(e.qty,false)===null)return null;return {closed:e.side==="Buy"?"long":"short",lots:e.qty,executionValue:null};}

function run(){let tests=[];function check(n,v){if(!v)throw Error(n);tests.push(n)}const env={mode:"prospective",rights:"approved",coverage:"verified",evidence:"verified",venue:"fixture",instrument:"BTC-USDT-SWAP",schema:"synthetic-v1",stream:"epoch-1",unitsVersion:"ticks-lots-v1",depthMode:"full",eventLo:100,eventHi:101,receiveLo:102,receiveHi:103,readyHi:104,kind:"snapshot",seq:"10",prev:null,bids:[["999","6"],["998","3"]],asks:[["1001","1"],["1003","2"],["1010","3"]]};
const init=bookStep(null,env,110,20);check("valid snapshot",init.valid);
check("unknown rights",!bookStep(null,{...env,rights:"unknown"},110,20).valid);
check("archive not live",!bookStep(null,{...env,mode:"historical"},110,20).valid);
check("unknown coverage",!bookStep(null,{...env,coverage:"unknown"},110,20).valid);
check("missing receipt",!bookStep(null,{...env,receiveHi:null},110,20).valid);
check("clock uncertainty overlap",!bookStep(null,{...env,eventHi:103},110,20).valid);
check("future-ready",!bookStep(null,{...env,readyHi:111},110,20).valid);
check("stale snapshot",!bookStep(null,env,121,20).valid);
check("stale book read",bookAt(init,121,20)===null);
check("crossed",!bookStep(null,{...env,bids:[["1001","1"]]},110,20).valid);
check("zero snapshot level",!bookStep(null,{...env,bids:[["999","0"]]},110,20).valid);
check("duplicate level",!bookStep(null,{...env,bids:[["999","1"],["999","2"]]},110,20).valid);
check("off-grid decimal",!bookStep(null,{...env,bids:[["999.1","1"]]},110,20).valid);
const delta={...env,kind:"delta",prev:"10",seq:"11",eventLo:105,eventHi:106,receiveLo:107,receiveHi:108,readyHi:109,bids:[["999","0"],["997","2"]],asks:[["1001","2"]]};
const after=bookStep(init,delta,110,20);check("absolute size not additive",after.valid&&after.book.asks.get(1001n)===2n);check("zero deletes",!after.book.bids.has(999n));check("original immutable",init.book.bids.has(999n)&&init.book.asks.get(1001n)===1n);
const gap=bookStep(init,{...delta,prev:"9"},110,20);check("gap quarantined",!gap.valid&&gap.book===null);
check("delta after gap refused",!bookStep(gap,delta,110,20).valid);
check("new snapshot resync",bookStep(gap,{...env,stream:"epoch-2"},110,20).valid);
check("wrong epoch",!bookStep(init,{...delta,stream:"epoch-2"},110,20).valid);
check("sequence reset conservative refusal",!bookStep(init,{...delta,seq:"2"},110,20).valid);
check("duplicate mutation",!bookStep(init,{...delta,seq:"10"},110,20).valid);
const bounded=bookStep(null,{...env,depthMode:"bounded-snapshot"},110,20);check("bounded snapshot ok",bounded.valid);check("bounded delta not guessed",!bookStep(bounded,{...delta,depthMode:"bounded-snapshot"},110,20).valid);
const hb={...delta,kind:"heartbeat",seq:"10",bids:[],asks:[]};const beat=bookStep(init,hb,110,20);check("heartbeat valid",beat.valid&&beat.reason==="heartbeat");check("heartbeat does not renew depth",bookAt(beat,121,20)===null);
check("heartbeat with mutation refused",!bookStep(init,{...hb,bids:[["999","1"]]},110,20).valid);
check("overlapping receive intervals rejected",!bookStep(init,{...delta,receiveLo:102,eventLo:100,eventHi:101},110,20).valid);
const fill=sweepBuy(init,"3",110,20);check("exact fill rational",fill.status==="visible_full"&&fill.vwapTickNumerator==="3007"&&fill.vwapTickDenominator==="3");
const dust=sweepBuy(init,"6000000000000000000000000",110,20);check("insufficient exact lots",dust.status==="insufficient_visible_depth"&&dust.vwapTickNumerator===null&&dust.filledLots==="6");
check("fractional lots refused",sweepBuy(init,"0.000000000001",110,20)===null);
check("stale fill refused",sweepBuy(init,"1",121,20)===null);
const l={...env,venue:"bybit",side:"Buy",qty:"2"};check("liquidation long",liquidationAt(l,110,20).closed==="long");check("bankruptcy not execution",liquidationAt(l,110,20).executionValue===null);check("liquidation without timestamp",liquidationAt({...l,eventLo:null},110,20)===null);check("liquidation with unknown rights",liquidationAt({...l,rights:"unknown"},110,20)===null);
const start=Date.UTC(2023,0,18),end=Date.UTC(2026,11,13),change=Date.UTC(2025,7,21);return {passed:tests.length,tests,fill,dust,bybitCalendar:{inclusiveDays:(end-start)/86400000+1,daysBeforeChange:(change-start)/86400000,daysAfterChange:(end-change)/86400000+1},scope:"synthetic normalized input only; no prices, market endpoints, execution or real evidence"};}
console.log(JSON.stringify(run(), null, 2));
