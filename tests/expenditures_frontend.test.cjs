'use strict';
// The Contributions and Expenditures tiles have to match their own help text,
// on the homepage and on a committee page. Until December 2026 the homepage
// said "cash expenditures only" while adding up every expenditure record,
// $193.8M too much, and committee pages said in-kind was never counted in
// figures that include it.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const read=file=>fs.readFileSync(path.join(__dirname,'../docs',file),'utf8');
const source=read('app.js'),html=read('index.html');
function between(from,to){
 const a=source.indexOf(from),b=source.indexOf(to,a);
 assert.ok(a>=0&&b>a,`app.js no longer has "${from}" before "${to}"`);
 return source.slice(a,b);
}
const code=between('function filterMonthRows(','// Merge per-year {name, total}')
 +between('function timelineLegacyCashNet(','// ── Account summary tile definitions')
 +between('const CALC_TILE_META = {','const CALC_GROUPS')+'function accountTiles(){return CALC_TILE_META}'
 +between('function fmt$(','/** Compact dollar format')
 +between('function cycleRange(','/** The three most recent')
 +between('function setStatewideCashNote(','// ── Discrepancy severity thresholds')
 +between('function renderOverviewSingleFiler(','function renderOverviewMultiFiler(')
 +`function comparisonCards(profiles){${between('document.getElementById("filer-comparison-grid").innerHTML = profiles.map(','renderAcctSummary(null);  // Hide in multi-filer mode')}}`;

/** Just enough of a browser to open index.html and read it as a visitor would. */
function open(markup){
 const stack=[{kids:[]}],byId={},help=[];let tile;
 const tags=/<!--[\s\S]*?-->|<(\/?)([a-z][a-z0-9]*)((?:"[^"]*"|[^">])*)>|([^<]+)/gi;
 for(const [,close,tag,attrs='',text] of markup.matchAll(tags)){
  if(text!=null){stack.at(-1).kids.push(text);continue}
  if(!tag||/^(br|hr|img|input|link|meta)$/i.test(tag)){stack.at(-1).kids.push(' ');continue}
  if(close){stack.pop();continue}
  const at=name=>(attrs.match(new RegExp(`\\s${name}="([^"]*)"`))||[])[1];
  const el={kids:[],hidden:/\shidden\b/.test(attrs.replace(/"[^"]*"/g,'')),dataset:{help:at('data-help')},
   set textContent(value){this.kids=[String(value)]},get textContent(){return visible(this)},
   set innerHTML(value){this.kids=[String(value)]}};
  stack.at(-1).kids.push(el);stack.push(el);
  if(at('id'))byId[at('id')]=el;
  if(at('class')==='card-value')tile=at('id');
  if(el.dataset.help)help.push(Object.assign(el,{tile}));
 }
 return {byId,help};
}
const visible=node=>typeof node==='string'?node:node.hidden?'':node.kids.map(visible).join('');

function site(summary,months){
 const {byId,help}=open(html);
 const c=vm.createContext({summaryData:summary,timelineData:months,byTypeDataGlobal:null,
  state:{selectedFilers:[],dateStart:'',dateEnd:''},esc:String,fmtNum:String,
  document:{getElementById:id=>byId[id]||null,querySelectorAll(selector){
   assert.equal(selector,'#stat-cards [data-help]');return help;
  }},
  updateCohIndicator(){},resetChartBox(){},renderAcctSummary(){},fitStatCards(){},loadCampaignPulse(){},
  loadPartyFundraising(){},setOverviewTiles(){},balanceUnpublished:()=>false,cohIndicatorHTML:()=>''});
 vm.runInContext(code,c);
 const tile=id=>byId[id].textContent;
 return {c,byId,
  /** The homepage for a range of dates, or for all time. */
  home(start='',end=''){
   Object.assign(c.state,{dateStart:start,dateEnd:end});c.renderOverviewGlobal();
   return [tile('stat-contributions'),tile('stat-expenditures'),tile('stat-cash-on-hand')];
  },
  committee(profile){
   Object.assign(c.state,{dateStart:'',dateEnd:''});c.renderOverviewSingleFiler(profile);
   return [tile('stat-contributions'),tile('stat-expenditures'),tile('stat-cash-on-hand')];
  },
  /** What the "?" on a tile says right now. */
  help(id){
   const shown=help.filter(el=>el.tile===id&&!el.hidden);
   assert.equal(shown.length,1,`${id} shows one help text at a time`);
   return visible(shown[0]).replace(/\s+/g,' ').trim();
  }};
}

// [month, cash expenditures, every expenditure record, cash that moved]
const ROWS=[['2022-11',70,900,30],['2022-12',100,7100,400],['2024-11',25.5,684.5,-25.5],['2024-12',60,63,40],['2026-03',8,8,-8]];
const month=column=>ROWS.map(row=>({month:row[0],contributions:200,inkind:40,expenditures:row[column],cash_balance_net:row[3],count:3}));
const CASH=month(1),EVERY_RECORD=month(2);                 // stored after the fix, and before it
const SUMMARY={total_expenditures:263.5};                  // always was cash only

test('the Expenditures tile is cash only for all time, a cycle and a date range',()=>{
 const page=site(SUMMARY,CASH),{start,end}=page.c.cycleRange(2024);
 assert.equal(page.home()[1],'$264');
 assert.equal(page.home(start,end)[1],'$126','December 2022 to November 2024');
 assert.equal(page.home('2024-12-01','2026-03-31')[1],'$68');
 assert.equal(page.home('2025-01-01','2025-12-31')[1],'$0','a range with no records is zero, not missing');
 assert.match(page.help('stat-expenditures'),/^Counted: Cash expenditures only\. Excludes: In-kind, loan payments, agent expenditures, accounts payable, and personal expenditure reimbursements\./);
 assert.doesNotMatch(page.help('stat-expenditures'),/No figure/);
});
test('months stored before the fix are never passed off as cash',()=>{
 const page=site(SUMMARY,EVERY_RECORD);
 assert.equal(page.home()[1],'$264','all time comes from the stored cash total');
 assert.doesNotMatch(page.help('stat-expenditures'),/No figure/);
 assert.equal(page.home('2022-12-01','2024-11-30')[1],'—');
 assert.match(page.help('stat-expenditures'),/Date ranges: No figure until the next daily update\.$/);
 assert.equal(page.home()[1],'$264');
 assert.doesNotMatch(page.help('stat-expenditures'),/No figure/,'gone again once the range is cleared');
});
test('cash on hand and contributions do not depend on which expenditures are stored',()=>{
 const after=site(SUMMARY,CASH),before=site(SUMMARY,EVERY_RECORD);
 for(const [range,contributions,cash] of [[[],'$1,000','$437'],[['2022-12-01','2024-11-30'],'$400','$405'],[['2024-12-01','2026-03-31'],'$400','$437']]){
  for(const page of [before,after]){
   const shown=page.home(...range);
   assert.deepEqual([shown[0],shown[2]],[contributions,cash]);
  }
 }
});
test('a committee page says its figures include in-kind, and the homepage does not',()=>{
 const page=site(SUMMARY,CASH);
 const committee={name:'Committee X',beginning_balances:{},timeline:[
  {month:'2026-01',contributions:1545,inkind:40,loans_received:5,expenditures:149,loan_payments:9,cash_balance_net:1396,count:6}]};
 page.home();const home=['stat-contributions','stat-expenditures'].map(page.help);
 assert.match(home[0],/^Counted: Cash contributions, plus loans and pledges .* Excludes: In-kind gifts\./);

 assert.deepEqual(page.committee(committee),['$1,545','$149','$1,396'],'the figures themselves follow ORESTAR');
 assert.match(page.help('stat-contributions'),/^Counted: Cash contributions, non-exempt loans and in-kind gifts, .* Total Contributions line\./);
 assert.match(page.help('stat-expenditures'),/^Counted: Cash expenditures, non-exempt loan payments and in-kind gifts, .* Total Expenditures line\./);
 assert.doesNotMatch(page.help('stat-contributions')+page.help('stat-expenditures'),/only|never/);
 const details=page.c.accountTiles();    // the section below, where the help text sends people
 assert.equal(details.cash_contributions.label,'Total Contributions');
 assert.equal(details.cash_expenditures.label,'Total Expenditures');
 assert.equal(details.inkind_contributions.label,'In-Kind (included above)');
 assert.match(details.inkind_contributions.tip,/Already included in Total Contributions and mirrored in Total Expenditures\./);

 page.home();assert.deepEqual(['stat-contributions','stat-expenditures'].map(page.help),home);
 page.c.comparisonCards([committee]);
 const [card]=page.byId['filer-comparison-grid'].kids;
 assert.match(card.replace(/<[^>]+>/g,' ').replace(/\s+/g,' '),
  /Total Contributions \$1,545 In-Kind \(included above\) \$40 Total Expenditures \$149 /);
});
