// Synthetic exact-anchor diagnostic only. No prices or network. Run: node diagnostic.mjs
function validateQuote(q) {
  return q && Number.isSafeInteger(q.t) && Number.isSafeInteger(q.ready) &&
    q.ready >= q.t && Number.isFinite(q.mid) && q.mid > 0;
}

function bps(a,b) { return 10000*Math.log(b/a); }

function features(event,quotes) {
  const {release,newsReady,decision,preStart,preEnd}=event;
  if (![release,newsReady,decision,preStart,preEnd].every(Number.isSafeInteger) ||
      !(preStart < preEnd && preEnd < release && release <= newsReady && newsReady <= decision)) return null;
  // Only observations already ready at decision; exact anchors deliberately required.
  const available=quotes.filter(q=>validateQuote(q)&&q.ready<=decision&&q.t<=decision);
  const pick=t=>{const a=available.filter(q=>q.t===t);return a.length===1?a[0]:null;};
  // Pre-event features must have been available before release as well.
  const a=pick(preStart),b=pick(preEnd),c=pick(decision);
  if (!a||!b||!c||a.ready>=release||b.ready>=release) return null;
  return {pre:bps(a.mid,b.mid),observed:bps(b.mid,c.mid)};
}

function label(event,quotes,entry,exit,side,cost) {
  if (![event.decision,event.newsReady,event.release,entry,exit].every(Number.isSafeInteger) ||
    !(event.release<=event.newsReady&&event.newsReady<=event.decision&&event.decision<entry&&entry<exit)||
    ![-1,1].includes(side)||!Number.isFinite(cost)||cost<0) return null;
  const pick=t=>{const a=quotes.filter(q=>validateQuote(q)&&q.t===t&&q.ready===t);return a.length===1?a[0]:null;};
  const a=pick(entry),b=pick(exit);
  if (!a||!b) return null;
  const gross=side*bps(a.mid,b.mid);
  return {gross,net:gross-cost};
}

function remaining(A,half,delay) {
  if (![A,half,delay].every(Number.isFinite)||A<0||half<=0||delay<0) return null;
  return A*2**(-delay/half);
}

function run(){
  const event={release:0,newsReady:20,decision:60,preStart:-1800,preEnd:-1};
  const q=(t,mid,ready=t)=>({t,mid,ready});
  const common=[q(-1800,99.5),q(-1,100),q(60,100.9),q(61,101)];
  const paths=[101.6,101,100.4].map(end=>[...common,q(361,end)]);
  let n=0;const check=(name,ok)=>{if(!ok)throw Error(name);n++;};
  const fs=paths.map(p=>features(event,p));
  check("same features three outcomes",fs.every(f=>JSON.stringify(f)===JSON.stringify(fs[0])));
  const ys=paths.map(p=>label(event,p,61,361,1,16));
  check("continuation positive",ys[0].net>0);
  check("flat loses costs",ys[1].net===-16);
  check("reversal negative despite positive event window",ys[2].net<0&&bps(100,100.4)>0);
  check("higher cost subtracts 16",Math.abs(label(event,paths[0],61,361,1,32).net-ys[0].net+16)<1e-10);
  check("late news",features({...event,newsReady:61},paths[0])===null);
  check("unknown receipt",features({...event,newsReady:null},paths[0])===null);
  check("post release pre anchor",features({...event,preEnd:0},paths[0])===null);
  check("late pre quote",features(event,paths[0].map(x=>x.t===-1?{...x,ready:1}:x))===null);
  check("late decision quote",features(event,paths[0].map(x=>x.t===60?{...x,ready:61}:x))===null);
  check("no anchor forward fill",features(event,paths[0].filter(x=>x.t!==60))===null);
  check("duplicate decision quote",features(event,[...paths[0],q(60,100.9)])===null);
  check("invalid quote",features(event,paths[0].map(x=>x.t===60?{...x,mid:0}:x))===null);
  check("entry at decision rejected",label(event,paths[0],60,361,1,16)===null);
  check("missing entry not backfilled",label(event,paths[0].filter(x=>x.t!==61),61,361,1,16)===null);
  check("late entry quote",label(event,paths[0].map(x=>x.t===61?{...x,ready:62}:x),61,361,1,16)===null);
  check("negative cost rejected",label(event,paths[0],61,361,1,-1)===null);
  check("short gross antisymmetry",Math.abs(label(event,paths[0],61,361,-1,16).gross+ys[0].gross)<1e-10);
  check("half-life",remaining(120,30,30)===60);
  check("invalid decay",remaining(120,0,30)===null);
  return {tests:n,features:fs[0],paths:paths.map((p,i)=>({exit:p[p.length-1].mid,eventGross:bps(100,p[p.length-1].mid),...ys[i],netStress:label(event,p,61,361,1,32).net})),decay:[0,15,30,60,120].map(t=>({delay:t,gross:remaining(120,30,t),net16:remaining(120,30,t)-16,net32:remaining(120,30,t)-32})),breakEven:[16,32].map(c=>({cost:c,seconds:30*Math.log2(120/c)}))};
}
console.log(JSON.stringify(run(), null, 2));
