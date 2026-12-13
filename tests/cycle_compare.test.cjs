'use strict';
// "Fundraising vs. past cycles" sets this cycle against an older one at the same
// calendar day. That day is the last one the data covers: from 2026-11-06 the
// scraper was down for five weeks, and cutting at the visitor's own date read
// "$0 · through Dec 12, 2024: $874,135 (−100%)".
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../docs/cyclecompare.js'),'utf8');

/** Open the section on a given day. `daily` null means the daily totals failed to load. */
async function open({now,summary,daily,timeline=[],against=2026}){
 const elements={},charts=[];
 elements['cc-cash-chart']={id:'cc-cash-chart',hidden:false,parentNode:{insertBefore(box){elements[box.id]=box}}};
 const rpc=async(name,{p_start,p_end})=>daily
  ?{data:Object.entries(daily).filter(([d])=>d>=p_start&&d<=p_end).map(([d,total])=>({d,total}))}
  :{error:new Error('statement timeout')};
 const c=vm.createContext({console:{warn(){}},summaryData:summary,timelineData:timeline,esc:String,getSupabase:async()=>({rpc}),
  document:{getElementById:id=>elements[id]||null,createElement:()=>({})},
  echarts:{getInstanceByDom:()=>null,init:()=>({setOption:option=>charts.push(option),resize(){}})}});
 vm.runInContext(`{const Real=Date;Date=class extends Real{constructor(...a){super(...(a.length?a:["${now}T12:00:00Z"]))}}}`,c);
 vm.runInContext(source,c);
 await c.ccDrawCash(c.ccCurrentCycle(),against);
 const [option]=charts,points=Array.from(option.series,s=>Array.from(s.data));
 return {
  headline:elements['cc-cash-chart-caption'].innerHTML.match(/<p class="cc-headline">(.*?)<\/p>/)[1].replace(/\s+/g,' '),
  lines:Array.from(option.series,s=>s.name),legend:Array.from(option.legend.data),
  /** How many days (or months) each line runs for. */
  lengths:points.map(line=>line.filter(v=>v!==null).length),
 };
}
const DAILY={'2024-12-01':150000,'2025-06-10':100000,'2025-06-15':500000,'2026-12-01':100000,'2027-06-10':100000};

test('both cycles are cut at the newest filing, not at today',async()=>{
 const page=await open({now:'2027-06-20',summary:{newest_filed_date:'2027-06-10',date_range_end:'2027-06-09'},daily:DAILY});
 assert.equal(page.headline,'Through Jun 10, 2027: $200,000 · through Jun 10, 2025: $250,000 (−20%)');
 assert.deepEqual(page.lines,['2026 full cycle','2026 same day','2028 so far']);
 assert.deepEqual(page.lengths,[731,192,192]);              // June 10 is the cycle's 192nd day
});
test('a summary from before newest_filed_date existed is cut at its newest transaction',async()=>{
 const page=await open({now:'2027-06-20',summary:{date_range_end:'2027-06-10'},daily:DAILY});
 assert.match(page.headline,/^Through Jun 10, 2027: \$200,000 · through Jun 10, 2025: \$250,000 /);
});
test('a new cycle with no filings says so, over the past cycle alone',async()=>{
 const outage=await open({now:'2026-12-12',summary:{newest_filed_date:'2026-11-05'},daily:{'2024-12-12':874135}});
 assert.equal(outage.headline,'No contributions reported for the 2028 cycle yet · filings through Nov 5, 2026');
 assert.deepEqual(outage.lines,['2026 full cycle']);
 assert.deepEqual(outage.legend,['2026 full cycle']);
 // One committee with nothing this cycle, months into data that covers everyone.
 const committee=await open({now:'2027-06-20',summary:{newest_filed_date:'2027-06-10'},daily:{'2025-03-01':5000}});
 assert.equal(committee.headline,'No contributions reported for the 2028 cycle yet · filings through Jun 10, 2027');
 assert.deepEqual(committee.lines,['2026 full cycle']);
});
test('rows newer than the summary do not count until it covers them',async()=>{
 const page=await open({now:'2026-12-12',summary:{newest_filed_date:'2026-11-05'},daily:{'2024-12-01':4790,'2026-12-01':10789}});
 assert.equal(page.headline,'No contributions reported for the 2028 cycle yet · filings through Nov 5, 2026');
});
test('the percentage waits for February, when the first weeks are mostly reported',async()=>{
 const through=day=>open({now:'2027-06-20',summary:{newest_filed_date:day},daily:DAILY});
 assert.equal((await through('2027-01-31')).headline,'Through Jan 31, 2027: $100,000 · through Jan 31, 2025: $150,000');
 assert.equal((await through('2027-02-01')).headline,'Through Feb 1, 2027: $100,000 · through Feb 1, 2025: $150,000 (−33%)');
});
test('without daily totals only whole months are compared',async()=>{
 const timeline=[['2024-12',2000000],['2025-01',2000000],['2025-02',1000000],['2025-03',9000000],
  ['2026-12',1000000],['2027-01',1000000],['2027-02',1000000],['2027-03',20000]].map(([month,contributions])=>({month,contributions}));
 const march=await open({now:'2027-03-04',summary:{newest_filed_date:'2027-03-03'},daily:null,timeline});
 assert.equal(march.headline,'Through Feb 28, 2027: $3,000,000 · through Feb 28, 2025: $5,000,000 (−40%)');
 assert.deepEqual(march.lengths,[24,3,3]);
 const december=await open({now:'2026-12-12',summary:{newest_filed_date:'2026-12-11'},daily:null,timeline:timeline.slice(0,5)});
 assert.equal(december.headline,'No full month of contributions reported for the 2028 cycle yet · filings through Dec 11, 2026');
 assert.deepEqual(december.lines,['2026 full cycle']);
});
