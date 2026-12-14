// Isolated synthetic microstructure diagnostic. Reproduce: node diagnostic.mjs
function available(x,t){return x && Number.isSafeInteger(x.event) && Number.isSafeInteger(x.ready) && Number.isSafeInteger(t) && x.event<=x.ready && x.ready<=t;}

function positive(x){return typeof x==="number"&&Number.isFinite(x)&&x>0;}

function nonnegative(x){return typeof x==="number"&&Number.isFinite(x)&&x>=0;}

function barFlow(b,t){
 if(!available(b,t)||b.complete!==true||b.unit!=="BTC"||!positive(b.total)||!nonnegative(b.buy)||b.buy>b.total)return null;
 return (2*b.buy-b.total)/b.total;
}

function tradeFlow(rows,t,start,end,venue,market,coverage){
 if(coverage!==true||!Number.isSafeInteger(start)||!Number.isSafeInteger(end)||start>=end||end>t||!Array.isArray(rows)||!rows.length)return null;
 let buy=0,sell=0;const seen=new Set();
 for(const x of rows){
  if(!available(x,t)||x.event<start||x.event>=end||x.venue!==venue||x.market!==market||x.unit!=="BTC"||typeof x.id!=="string"||!x.id||seen.has(x.id)||!positive(x.qty))return null;
  seen.add(x.id);
  let side;
  if(venue==="binance"&&typeof x.buyerMaker==="boolean")side=x.buyerMaker?"Sell":"Buy";
  else if(venue==="bybit"&&["Buy","Sell"].includes(x.takerSide))side=x.takerSide;
  else return null;
  if(side==="Buy")buy+=x.qty;else sell+=x.qty;
 }
 if(!positive(buy+sell))return null;
 return (buy-sell)/(buy+sell);
}

function bookOK(b,t){
 return available(b,t)&&b.synced===true&&typeof b.venue==="string"&&typeof b.market==="string"&&b.unit==="BTC"&&positive(b.bid)&&positive(b.ask)&&b.ask>b.bid&&positive(b.bq)&&positive(b.aq);
}

function bookFeatures(b,t){
 if(!bookOK(b,t))return null;
 const mid=(b.bid+b.ask)/2;
 return {mid,spreadBps:10000*(b.ask-b.bid)/mid,queue:(b.bq-b.aq)/(b.bq+b.aq),micro:(b.ask*b.bq+b.bid*b.aq)/(b.bq+b.aq)};
}

function ofi(a,b,t,adjacentVerified){
 if(adjacentVerified!==true||!bookOK(a,t)||!bookOK(b,t)||a.venue!==b.venue||a.market!==b.market||a.event>=b.event)return null;
 return (b.bid>=a.bid?b.bq:0)-(b.bid<=a.bid?a.bq:0)-(b.ask<=a.ask?b.aq:0)+(b.ask>=a.ask?a.aq:0);
}

function oiChange(a,b,t){
 if(!available(a,t)||!available(b,t)||a.event>=b.event||a.venue!==b.venue||a.market!==b.market||a.unit!=="BTC"||b.unit!=="BTC"||a.basis!=="single"||b.basis!=="single"||!positive(a.qty)||!nonnegative(b.qty)||!positive(a.mark)||!positive(b.mark))return null;
 return {quantityPct:100*(b.qty/a.qty-1),notionalPct:100*(b.qty*b.mark/(a.qty*a.mark)-1)};
}

function liquidation(x){
 if(x.venue==="bybit"&&["Buy","Sell"].includes(x.positionSide)&&positive(x.qty))return {closed:x.positionSide==="Buy"?"long":"short",qty:x.qty,executionValue:null};
 return null;
}

function walkAsk(levels,qty,mid,feeBps){
 if(!positive(qty)||!positive(mid)||!nonnegative(feeBps)||!Array.isArray(levels)||!levels.length)return null;
 let last=mid;
 for(const l of levels){if(!positive(l.price)||l.price<=last||!positive(l.qty))return null;last=l.price;}
 let remaining=qty,cost=0;
 for(const l of levels){const take=Math.min(remaining,l.qty);cost+=take*l.price;remaining-=take;if(remaining<=1e-12)break;}
 if(remaining>1e-12)return null;
 return {vwap:cost/qty,entryCostBps:10000*(cost/qty/mid*(1+feeBps/10000)-1)};
}

function cross(a,b,t,maxAge,maxSkew){
 if(!bookOK(a,t)||!bookOK(b,t)||a.venue===b.venue||a.market!==b.market||!nonnegative(maxAge)||!nonnegative(maxSkew)||t-a.event>maxAge||t-b.event>maxAge||Math.abs(a.event-b.event)>maxSkew)return null;
 return 10000*(b.bid/a.ask-1);
}

function run(){
 let n=0; const check=(name,ok)=>{if(!ok)throw Error(name);n++;};
 const b={event:60,ready:61,complete:true,unit:"BTC",total:100,buy:70};
 check("bar flow",barFlow(b,61)===.4);
 check("late bar",barFlow(b,60)===null);
 check("incomplete bar",barFlow({...b,complete:false},61)===null);
 check("zero volume",barFlow({...b,total:0,buy:0},61)===null);
 check("invalid volume",barFlow({...b,buy:101},61)===null);
 const tr=[{event:1,ready:2,venue:"binance",market:"BTC-USDT-perp",unit:"BTC",id:"a",qty:7,buyerMaker:false},{event:2,ready:3,venue:"binance",market:"BTC-USDT-perp",unit:"BTC",id:"b",qty:3,buyerMaker:true}];
 const tf=(rows=tr,coverage=true,t=5)=>tradeFlow(rows,t,0,4,"binance","BTC-USDT-perp",coverage);
 check("maker side inversion",tf()===.4);
 check("duplicate",tf([...tr,tr[0]])===null);
 check("coverage unknown",tf(tr,false)===null);
 check("late trade",tf(tr,true,3)===null);
 check("unknown side",tf([{...tr[0],buyerMaker:"false"},tr[1]])===null);
 check("mixed instruments",tf([{...tr[0],market:"BTC-USDT-spot"},tr[1]])===null);
 const by=tr.map(x=>({...x,venue:"bybit",takerSide:x.buyerMaker?"Sell":"Buy"}));
 check("Bybit taker side",tradeFlow(by,5,0,4,"bybit","BTC-USDT-perp",true)===.4);
 const a={event:10,ready:11,venue:"binance",market:"BTC-USDT-perp",unit:"BTC",synced:true,bid:99.9,ask:100.1,bq:6,aq:4};
 const c={...a,event:12,ready:13,bq:8,aq:3};
 check("book queue",bookFeatures(a,11).queue===.2);
 check("crossed book",bookFeatures({...a,bid:101},11)===null);
 check("unsynced",bookFeatures({...a,synced:false},11)===null);
 check("OFI stationary quotes",ofi(a,c,13,true)===3);
 check("OFI gap",ofi(a,c,13,false)===null);
 check("OFI quote move",ofi(a,{...c,bid:100,ask:100.2},13,true)===12);
 const o1={...a,qty:1000,mark:100,basis:"single"},o2={...c,qty:1000,mark:110,basis:"single"};
 const oi=oiChange(o1,o2,13);
 check("notional illusion",oi.quantityPct===0&&Math.abs(oi.notionalPct-10)<1e-10);
 check("mixed OI basis",oiChange(o1,{...o2,basis:"double"},13)===null);
 check("mixed OI units",oiChange(o1,{...o2,unit:"USD"},13)===null);
 check("long liquidation",liquidation({venue:"bybit",positionSide:"Buy",qty:2}).closed==="long");
 check("short liquidation",liquidation({venue:"bybit",positionSide:"Sell",qty:2}).closed==="short");
 check("not execution value",liquidation({venue:"bybit",positionSide:"Buy",qty:2}).executionValue===null);
 const levels=[{price:100.1,qty:1},{price:100.3,qty:2},{price:101,qty:3}];
 const small=walkAsk(levels,1,100,5),large=walkAsk(levels,4,100,5);
 check("depth cost rises",large.entryCostBps>small.entryCostBps);
 check("insufficient depth",walkAsk(levels,7,100,5)===null);
 check("unsorted depth",walkAsk([...levels].reverse(),1,100,5)===null);
 const other={...c,venue:"bybit",bid:100.2,ask:100.4};
 check("cross available",cross(a,other,13,5,2)>0);
 check("cross stale",cross(a,other,20,5,2)===null);
 check("cross skew",cross(a,other,13,5,1)===null);
 check("cross mismatched market",cross(a,{...other,market:"BTC-USDT-spot"},13,5,2)===null);
 return {tests:n,barFlow:barFlow(b,61),tradeFlow:tf(),book:bookFeatures(a,11),ofi:ofi(a,c,13,true),oi,small,large,crossGrossBps:cross(a,other,13,5,2),scope:"synthetic inputs, no market prices or endpoints"};
}
console.log(JSON.stringify(run(),null,2));
