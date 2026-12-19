function evaluate(inputs){
const rows=[],exclusions=[],inventory=[];
const isNum=x=>typeof x==="number"&&Number.isFinite(x);
const goodOdds=x=>isNum(x)&&x>0;
const normalize=a=>{const s=a.reduce((x,y)=>x+y,0);return a.map(x=>x/s)};
const average=a=>a.length?a.reduce((x,y)=>x+y,0)/a.length:null;
const probabilityRank=(p,i,k)=>{let above=p.filter(x=>x>p[i]).length,equal=p.filter(x=>x===p[i]).length;return Math.min(1,Math.max(0,(k-above)/equal))};
const brier=(p,i)=>average(p.map((x,j)=>(x-(i===j?1:0))**2));
const logloss=(p,i)=>p[i]>0?-Math.log(p[i]):null;
const quant=a=>{if(!a.length)return null;let s=[...a].sort((x,y)=>x-y);return {min:s[0],median:(s[Math.floor((s.length-1)/2)]+s[Math.ceil((s.length-1)/2)])/2,max:s.at(-1)}};
for(const {date,early,result} of inputs){
 const resultMap=new Map();for(const r of result){if(!resultMap.has(r.raceID))resultMap.set(r.raceID,[]);resultMap.get(r.raceID).push(r);}
 for(const [stage,s] of Object.entries(early.snapshots)){
  inventory.push({date,stage,capturedAt:s.capturedAtJST,count:s.races.length,resultRaceCount:result.length});
  const ids=s.races.map(r=>r.raceID);
  for(const r of s.races){
   let reason=null;const excl=x=>exclusions.push({date,stage,raceID:r.raceID,reason:x});
   const matches=resultMap.get(r.raceID)||[];if(ids.filter(x=>x===r.raceID).length!==1||matches.length!==1){excl("race_id_missing_or_duplicate");continue}
   const q=matches[0];
   if(r.raceDate!==early.raceDate||q.raceDate!==r.raceDate||q.venue!==r.venue||q.raceNumber!==r.raceNumber){excl("race_identity_mismatch");continue}
   const times=[r.startTime,q.startTime].map(t=>Date.parse(`${r.raceDate}T${t}:00+09:00`));
   const cap=Date.parse(s.capturedAtJST),post=Math.min(...times);
   if(!Number.isFinite(cap)||!Number.isFinite(post)||cap>=post){excl("capture_not_strictly_before_scheduled_post");continue}
   const a=r.horses, h=q.horses;
   if(!Array.isArray(a)||!Array.isArray(h)||a.length<2||h.length!==a.length||q.fieldSize!==h.length||new Set(a.map(x=>x.number)).size!==a.length||new Set(h.map(x=>x.number)).size!==h.length||a.some(x=>!h.some(y=>y.number===x.number&&y.name===x.name))){excl("runner_identity_or_field_mismatch");continue}
   const ordered=a.map(x=>h.find(y=>y.number===x.number));
   if(ordered.some(x=>!(Number.isInteger(x.finishPosition)&&x.finishPosition>=1)&&x.resultStatus!=="中止"&&x.resultStatus!=="失格")){excl("unsettled_or_nonstarter");continue}
   const wins=ordered.map((x,i)=>x.finishPosition===1?i:-1).filter(x=>x>=0);
   if(wins.length!==1){excl("nonunique_winner");continue}
   if(a.some(x=>!goodOdds(x.odds)||!isNum(x.aiProbability)||x.aiProbability<0)){excl("invalid_odds_or_ai");continue}
   const sumAI=a.reduce((v,x)=>v+x.aiProbability,0);if(Math.abs(sumAI-100)>0.2){excl("ai_probability_mass_out_of_tolerance");continue}
   const freshness=r.winOddsFreshness;let cohort="missing_source_provenance",sourceLead=null,sourceAge=null;
   if(freshness){
    const src=Date.parse(freshness.sourceUpdatedAtJST),received=Date.parse(freshness.receivedAtJST);
    sourceAge=(received-src)/1000;
    if(!freshness.sourceProvider||!freshness.sourceField||!Number.isFinite(src)||!Number.isFinite(received)||src>received||received>cap||src>=post||!isNum(freshness.sourceAgeSecondsAtReceipt)||Math.abs(sourceAge-freshness.sourceAgeSecondsAtReceipt)>1||freshness.freshnessStatus!=="verified_within_30m"||sourceAge>1800){excl("source_timestamp_invalid_or_stale");continue}
    cohort="timestamp_validated";sourceLead=(post-src)/60000;
   }
   const winner=wins[0],m=normalize(a.map(x=>1/x.odds)),ai=normalize(a.map(x=>x.aiProbability));
   const metric=p=>({top1:probabilityRank(p,winner,1),top3:probabilityRank(p,winner,3),brier:brier(p,winner),logloss:logloss(p,winner)});
   const f=ordered.every(x=>goodOdds(x.finalOdds))?normalize(ordered.map(x=>1/x.finalOdds)):null;
   let rank=null,concordance=null;
   if(f){
    const rankVector=p=>p.map(x=>1+p.filter(y=>y>x).length+(p.filter(y=>y===x).length-1)/2);
    let mr=rankVector(m),fr=rankVector(f);const ma=average(mr),fa=average(fr);const den=Math.sqrt(mr.reduce((a,x,i)=>a+(x-ma)**2,0)*fr.reduce((a,x,i)=>a+(x-fa)**2,0));
    rank=den?mr.reduce((a,x,i)=>a+(x-ma)*(fr[i]-fa),0)/den:null;
    concordance=m.reduce((a,x,i)=>a+probabilityRank(m,i,1)*probabilityRank(f,i,1),0);
   }
   rows.push({date,stage,cohort,raceID:r.raceID,leadMin:(post-cap)/60000,sourceLeadMin:sourceLead,sourceAgeSec:sourceAge,market:metric(m),ai:metric(ai),final:f?metric(f):null,earlyFinalFavoriteConcordance:concordance,rankSpearman:rank});
  }
 }
}
function summarize(rs){
 const metrics=(key)=>{const a=rs.map(r=>r[key]).filter(Boolean);return {n:a.length,top1:average(a.map(x=>x.top1)),top3:average(a.map(x=>x.top3)),brier:average(a.map(x=>x.brier)),logloss:a.some(x=>x.logloss===null)?null:average(a.map(x=>x.logloss)),zeroWinnerProbability:a.filter(x=>x.logloss===null).length}};
 const paired=rs.filter(r=>r.final);
 return {n:rs.length,dates:[...new Set(rs.map(r=>r.date))],uniqueRaces:new Set(rs.map(r=>r.raceID)).size,leadMinutes:quant(rs.map(r=>r.leadMin)),sourceLeadMinutes:quant(rs.map(r=>r.sourceLeadMin).filter(x=>x!==null)),sourceAgeSeconds:quant(rs.map(r=>r.sourceAgeSec).filter(x=>x!==null)),market:metrics("market"),ai:metrics("ai"),final:metrics("final"),aiMinusMarketBrier:average(rs.map(r=>r.ai.brier-r.market.brier)),earlyMinusFinalBrier:average(paired.map(r=>r.market.brier-r.final.brier)),earlyFinalFavoriteConcordance:average(paired.map(r=>r.earlyFinalFavoriteConcordance)),meanRankSpearman:average(paired.map(r=>r.rankSpearman).filter(x=>x!==null)),pairedFinalN:paired.length};
}
const byGroup={};for(const r of rows){let key=r.cohort+" / "+r.stage; if(!byGroup[key])byGroup[key]=[];byGroup[key].push(r)}
const byDateStage={};for(const r of rows){let key=r.date+" / "+r.stage; if(!byDateStage[key])byDateStage[key]=[];byDateStage[key].push(r)}
const reasons={};for(const r of exclusions)reasons[r.reason]=(reasons[r.reason]||0)+1;
return {inventory,observations:inventory.reduce((x,y)=>x+y.count,0),exclusionCounts:reasons,excluded:exclusions.length,included:rows.length,groups:Object.fromEntries(Object.entries(byGroup).map(([k,v])=>[k,summarize(v)])),dateStages:Object.fromEntries(Object.entries(byDateStage).map(([k,v])=>[k,summarize(v)])),rows,exclusions};
}
const date="20261212", raceDate="2026-12-12";
const horses=[{number:1,name:"A",odds:2,aiProbability:60},{number:2,name:"B",odds:3,aiProbability:40}];
const race={raceID:"r1",raceDate,venue:"X",raceNumber:1,startTime:"12:00",horses,winOddsFreshness:{sourceProvider:"test",sourceField:"test",sourceUpdatedAtJST:"2026-12-11T20:00:00+09:00",receivedAtJST:"2026-12-11T20:05:00+09:00",sourceAgeSecondsAtReceipt:300,freshnessStatus:"verified_within_30m"}};
const result=[{raceID:"r1",raceDate,venue:"X",raceNumber:1,startTime:"12:00",fieldSize:2,horses:[{number:1,name:"A",finishPosition:1,finalOdds:2},{number:2,name:"B",finishPosition:2,finalOdds:3}]}];
const make=(r,cap)=>[{date,early:{raceDate,snapshots:{previous_evening:{capturedAtJST:cap,races:[r]}}},result}];
function assert(x,m){if(!x)throw Error(m)}
let v=evaluate(make(race,"2026-12-11T20:10:00+09:00"));assert(v.included===1,"valid row");assert(Math.abs(v.rows[0].market.brier-.16)<1e-10,"Brier");assert(v.rows[0].cohort==="timestamp_validated","source");
assert(evaluate(make(race,"2026-12-12T12:00:00+09:00")).exclusionCounts.capture_not_strictly_before_scheduled_post===1,"post guard");
let missing={...race};delete missing.winOddsFreshness;assert(evaluate(make(missing,"2026-12-11T20:10:00+09:00")).rows[0].cohort==="missing_source_provenance","missing source separate");
assert(evaluate(make({...race,winOddsFreshness:{...race.winOddsFreshness,sourceAgeSecondsAtReceipt:999}},"2026-12-11T20:10:00+09:00")).exclusionCounts.source_timestamp_invalid_or_stale===1,"timestamp guard");
let mismatch={...race,horses:[horses[0],{...horses[1],name:"C"}]};assert(evaluate(make(mismatch,"2026-12-11T20:10:00+09:00")).exclusionCounts.runner_identity_or_field_mismatch===1,"identity guard");
let tie={...race,horses:horses.map(x=>({...x,odds:2}))};assert(evaluate(make(tie,"2026-12-11T20:10:00+09:00")).rows[0].market.top1===0.5,"tie guard");
console.log("7 assertions passed");
