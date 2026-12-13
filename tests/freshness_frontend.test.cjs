'use strict';
// The homepage has to say how recent its filings are, and say so plainly once
// they fall behind. From 2026-11-06 the scraper was down for five weeks while a
// weekly job kept rebuilding the site, and the homepage showed each rebuild's
// time as "Data through".
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
// Read the page as a visitor in New York. CI's own clock is UTC, which hides a
// date shown one day early; New York also reaches each day before Oregon does.
process.env.TZ='America/New_York';
const read=file=>fs.readFileSync(path.join(__dirname,'../docs',file),'utf8');
const source=read('app.js'),html=read('index.html');
const between=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to));
const code=between('function formatTimestamp(','function updateCohIndicator(')
 +between('// ── How recent the filings are ─','/**\n * Candidate / race context');

/** Open the homepage on a given day, over the real index.html. */
async function homepage(summary,now){
 const elements={};
 const c=vm.createContext({summaryData:null,byTypeDataGlobal:null,timelineData:null,state:{selectedFilers:[]},
  DL:{getBlob:async key=>key==='summary'?summary:{}},
  document:{getElementById(id){
   const tag=html.match(new RegExp(`<[^>]*\\bid="${id}"[^>]*>`));
   if(!tag)return null;                                   // as a browser would
   return elements[id]??={value:'',textContent:'',hidden:/\shidden\b/.test(tag[0])};
  }},
  setOverviewTiles(){},renderOverviewGlobal(){},loadTimeline:async()=>{},renderFilerRaceHeader(){}});
 vm.runInContext(`{const Real=Date;Date=class extends Real{constructor(...a){super(...(a.length?a:["${now}"]))}}}`,c);
 vm.runInContext(code,c);
 await c.loadOverview();
 return {
  shown:id=>!elements[id].hidden,
  /** The paragraph as a visitor reads it, leaving out anything hidden. */
  text(attribute){
   const [,,inner]=html.match(new RegExp(`<(\\w+)[^>]*${attribute}[^>]*>([\\s\\S]*?)</\\1>`));
   return inner.replace(/<span id="([^"]+)">([^<]*)<\/span>/g,(_,id,was)=>
     !elements[id]?was:elements[id].hidden?'':String(elements[id].textContent)||was)
    .replace(/<[^>]+>/g,'').replace(/\s+/g,' ').trim();
  }};
}
// As during the outage, two days after a rebuild. The newest transaction is put
// a day back so that it cannot pass for the newest filing.
const OUTAGE={newest_filed_date:'2026-11-05',date_range_end:'2026-11-04',last_updated:'2026-12-10T12:44:28Z'};

test('the homepage is dated by its newest filing, and the rebuild is labelled as that',async()=>{
 const page=await homepage(OUTAGE,'2026-12-12T20:00:00Z');
 assert.match(page.text('class="last-updated"'),/^Filings through November 5, 2026 · Totals calculated December 10, 2026\b/);
});
test('five weeks without new filings is said plainly, not called daily',async()=>{
 const page=await homepage(OUTAGE,'2026-12-12T20:00:00Z');
 assert.ok(page.shown('stale-notice'));
 assert.match(page.text('id="stale-notice"'),/^This site is 37 days behind\. The newest filing here is from November 5, 2026\./);
 assert.equal(page.text('class="provenance"'),'Public ORESTAR data · 2006–present');
});
test('the notice waits until filings are more than three days old in Oregon',async()=>{
 // November 9 has begun in New York at both times, but in Oregon only at the second.
 const before=await homepage(OUTAGE,'2026-11-09T07:30:00Z'),after=await homepage(OUTAGE,'2026-11-09T08:30:00Z');
 assert.ok(!before.shown('stale-notice'));
 assert.equal(before.text('class="provenance"'),'Public ORESTAR data · Updated daily · 2006–present');
 assert.ok(after.shown('stale-notice'));
 assert.match(after.text('id="stale-notice"'),/^This site is 4 days behind\./);
});
test('a summary from before newest_filed_date existed still dates the page',async()=>{
 const page=await homepage({date_range_end:'2026-11-05',last_updated:'2026-12-10T12:44:28Z'},'2026-12-12T20:00:00Z');
 assert.match(page.text('class="last-updated"'),/^Filings through November 5, 2026 ·/);
 assert.ok(page.shown('stale-notice'));
});
test('the GitHub alert waits exactly as long as the homepage does',()=>{
 const alert=fs.readFileSync(path.join(__dirname,'../scripts/stale_data_alert.py'),'utf8');
 const limit=text=>text.match(/STALE_AFTER_DAYS = (\d+)/)[1];
 assert.equal(limit(alert),limit(source));
});
