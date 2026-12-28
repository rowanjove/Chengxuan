"use strict";
const $=id=>document.getElementById(id);
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e}
function btn(label,fn,cls){const b=el('button',label,cls);b.onclick=fn;return b}
function number(n,k=2){return n==null?'—':Number(n).toFixed(k)}
function fmt(n){return n==null?'—':n>=1e8?number(n/1e8)+' 亿':n>=1e4?number(n/1e4,1)+' 万':number(n,0)}
function signed(n,k=2){return n==null?'—':(n>0?'+':'')+number(n,k)}
const pct=n=>n==null?'—':signed(n)+'%',color=n=>n>0?'up':n<0?'down':'';
const fund=u=>u?.startsWith('of');
const digits=u=>fund(u)?4:u?.startsWith('sh5')?3:2;
const px=(v,u=focus)=>number(v,digits(u));
const etf=u=>u.startsWith('sh5');
let state,focus='',editing=false,timer,toastTimer,jobTimer,searchTimer,jobAt='',seq=0,searchId=0,chartId=0;
let loadingChart='',hist,period=60,mode='line',adjustment='raw',pending=false,refreshing=false;
const owned=u=>state?.cards.some(c=>c.uid===u);
function current(){return [...(state?.cards||[]),...(state?.examples||[]),state?.focus].find(x=>x?.uid===focus)}
async function api(path,data={}){
 let r;
 try{r=await fetch(path,{method:'POST',headers:{'X-Home':TOKEN,'Content-Type':'application/json'},body:JSON.stringify(data),signal:AbortSignal.timeout(25000)})}
 catch{throw Error('本机连接中断。请重新双击「澄选.exe」打开行情页。')}
 const body=await r.json();
 if(!r.ok)throw Error(body.error||'页面已过期，请重新打开程序。');
 return body
}
function notice(message){$('alert').textContent=message;$('alert').hidden=!message}
function toast(message,undo){
 clearTimeout(toastTimer);$('toast').hidden=false;$('toast').replaceChildren(el('span',message));
 if(undo)$('toast').append(btn('撤销',()=>{$('toast').hidden=true;undo()}));
 toastTimer=setTimeout(()=>$('toast').hidden=true,undo?6500:3000)
}
function modal(title,lines,action,fn){
 $('dialogTitle').textContent=title;$('instructions').replaceChildren(...lines.map(t=>el('p',t)));
 $('actions').replaceChildren();
 if(fn)$('actions').append(btn('取消',()=>$('dialog').close(),'outline'));
 $('actions').append(btn(action,()=>{$('dialog').close();if(fn)fn()},'primary'));$('dialog').showModal()
}
$('close').onclick=()=>$('dialog').close();
$('help').onclick=()=>modal('第一次使用',[
 '首页按上次收盘数据列出少量观察对象。点任意一行看理由、开盘条件、退出规则和风险。条件不满足时宁可空缺。',
 '1. 在选股选基页输入名称、代码或指数，例如“广发纳指100”。也可以直接选技术形态、涨跌、成交额。快速筛选是研究线索，不能作为买入依据。',
 '2. 点名称看走势，点「依据」看筛选条件和风险。选 2 至 4 只点「对比」。点「＋ 自选」保存在本机。',
 '3. 我的自选页盘中自动刷新股票和 ETF。场外基金按净值日期更新。申购状态和限额请在购买渠道复核。',
 '4. 收盘后点「更新盘后数据」生成简报和公告。无需账户，软件不能下单。'
],'开始筛选',()=>{showTab('pickTab');$('find').focus()});

function schedule(){
 clearTimeout(timer);
 const sec=Number($('frequency').value);
 timer=setTimeout(()=>refresh(),document.hidden||!sec?45000:state?.active?sec*1000:30000)
}
async function refresh(force=false,local=false){
 if(pending||refreshing){schedule();return}
 const id=++seq;refreshing=true;$('refresh').disabled=true;
 try{
  const d=await api('/data',{uid:focus||null,force,paused:local||!force&&(document.hidden||$('frequency').value==='0')});
  if(id!==seq)return;
  const old=current();
  state=d;
  if(!current())focus=(d.cards[0]||d.examples[0])?.uid||'';
  render();
  if(loadingChart!==focus&&(!hist||hist.uid!==focus||force&&!hist.rows.length||
      (old?.quote&&old.quote.time.slice(0,10)!==current()?.quote?.time?.slice(0,10))))drawHistory(focus);
  if(force)toast(fund(focus)?'基金按净值日披露，更新请点「更新基金净值」':['缓存','暂无报价','旧行情','延迟'].includes(current()?.tag)?'暂时没有更新的报价，请稍后再试':'已检查最新报价')
 }catch(e){if(id===seq)notice(e.message)}
 finally{refreshing=false;$('refresh').disabled=false;schedule()}
}
function ident(c){
 const n=el('span',null,'ident');n.append(el('strong',c.name),el('small',c.uid.slice(2)+'  '+(fund(c.uid)?'场外基金':etf(c.uid)?'ETF':'沪市主板')));n.title=c.name+' '+c.uid;return n
}
function renderList(){
 const list=$('list'),mine=state.cards.length>0;
 if(!mine)editing=false;
 $('manage').hidden=!mine;$('manage').textContent=editing?'完成':'管理';$('count').textContent=mine?state.cards.length+' 只':'';
 $('empty').hidden=mine;$('examples').hidden=mine;$('more').hidden=!mine;
 list.replaceChildren();
 for(const c of mine?state.cards:state.examples){
  const q=c.quote||c.nav,row=el('div',null,'row'+(c.uid===focus?' selected':''));row.dataset.uid=c.uid;
  const b=btn('',()=>select(c.uid),'select line');b.append(ident(c));
  const value=q?q.price:c.daily?.price;
  const stale=['缓存','旧行情','延迟'].includes(c.tag);
  b.append(el('span',px(value,c.uid),'val'),el('span',stale?c.tag:!q&&c.daily?.price?'盘后':pct(q?.pct),'diff '+(stale?'warn':color(q?.pct))));
  row.append(b);
  if(editing){
   b.lastChild.remove();b.style.gridTemplateColumns='minmax(0,1fr) 68px';
   row.append(btn('置顶',()=>edit('pin',c),'pin'),btn('移除',()=>edit('remove',c),'remove'))
  }else{
   const icon=btn(mine?'★':'＋',()=>edit(mine?'remove':'add',c),'add'+(mine?' saved':''));
   icon.title=(mine?'移出自选 · ':'加入自选 · ')+c.name;icon.setAttribute('aria-label',icon.title);row.append(icon)
  }
  list.append(row)
 }
}
function render(){
 const d=state;
 $('market').replaceChildren();
 for(const c of d.indices){
  const q=c.quote,v=el('span',c.name);
  v.append(el('b',number(q?.price)),el('em',['旧行情','缓存','延迟'].includes(c.tag)?c.tag:pct(q?.pct),color(q?.pct)));$('market').append(v)
 }
 $('phase').textContent=d.phase;$('phase').previousElementSibling.className=d.active?'open':'';
 const latest=d.indices[0].quote?.time||current()?.quote?.time;
 $('day').textContent=latest?'行情 '+latest.slice(0,10):'';
 const stale=[...d.indices,...d.cards,...d.examples].some(c=>['缓存','旧行情','延迟','暂无报价'].includes(c.tag));
 notice(stale?'部分报价未更新，请留意每只证券的时间。可点“刷新报价”重试。':'');
 renderList();renderDetail();job(d.job);showReports();watchStrip();syncMemo();
 if(pool.length&&$('entries').querySelectorAll('button:disabled').length)paint()
}
function renderDetail(){
 const c=current();if(!c)return;
 $('skeleton').hidden=true;$('detail').hidden=false;
 $('name').textContent=c.name;$('code').textContent=c.uid.slice(2)+' · '+(fund(c.uid)?'场外指数基金':etf(c.uid)?'沪市 ETF':'沪市主板');
 const saved=owned(c.uid);
 $('star').textContent=saved?'★ 已加入自选':'＋ 加入自选';$('star').className=saved?'saved':'primary';$('star').title=saved?'点击可移出自选':'保存在本机';
 const q=c.quote,d=c.daily;
 const isNav=fund(c.uid);
 $('adjustments').hidden=isNav;
 $('eventBox').hidden=isNav;
 document.querySelector('[data-mode=candles]').hidden=isNav;
 document.querySelector('[data-mode=line]').textContent=isNav?'单位净值':'走势';
 if(isNav){
  mode='line';adjustment='raw';for(const b of document.querySelectorAll('[data-mode]'))b.classList.toggle('active',b.dataset.mode===mode);paintAdjustment();
  const m=c.nav||{};
  $('price').textContent=px(m.price,c.uid);$('price').parentElement.className='movement '+color(m.pct);
  $('pct').textContent=pct(m.pct);$('change').textContent='日增长率';
  $('source').textContent='单位净值　'+(m.date||'待更新')+' · 天天基金';$('source').className='';
  $('facts').replaceChildren();$('analysis').hidden=true;
  for(const [key,value] of [['近 1 月',pct(m.month)],['近 3 月',pct(m.quarter)],['近 1 年',pct(m.year)],['申购',m.buy||'待核'],['赎回',m.sell||'待核'],['限额参考',quota(m)]]){
   const item=el('div');item.append(el('small',key),el('b',value));$('facts').append(item)
  }
  return
 }
 if(hist?.uid===focus)paintAdjustment();
 $('price').textContent=px(q?q.price:d?.price);$('price').parentElement.className='movement '+color(q?.pct);
 $('pct').textContent=pct(q?.pct);$('change').textContent=q?.price?signed(q.price-q.prev,digits(focus)):'';
 $('source').textContent=q?c.tag+'　'+q.time.replace('T',' ')+' · '+q.source:d?.price?'盘后收盘价 · '+d.date:'暂时没有报价';
 $('source').className=['缓存','旧行情','延迟','暂无报价'].includes(c.tag)?'warn':'';
 $('facts').replaceChildren();
 for(const [key,val] of [['今开',px(q?.open)],['最高',px(q?.high)],['成交额',fmt(q?.amount)],['昨收',px(q?.prev)],['最低',px(q?.low)],['振幅',q?.high&&q.low?number(100*(q.high-q.low)/q.prev)+'%':'—']]){
  const item=el('div');item.append(el('small',key),el('b',val));$('facts').append(item)
 }
 $('analysis').hidden=!d?.why;
 const box=d?.box;
 const levels=box?'长期箱体形态 '+box.state+'，低位区 '+px(box.low)+'–'+px(box.buy)+'，卖区 '+px(box.sell)+'–'+px(box.high)+'，保护线 '+px(box.stop)+'。开盘条件见「每日关注」。':'';
 $('technical').textContent=d?.why?[d.date,levels,d.track,d.state,d.why,d.reason,'仅供研究，策略尚未通过验证。'].filter(Boolean).join(' · '):'';
}
function showDetail(){if(innerWidth<=760)$('desk').scrollIntoView({behavior:'smooth',block:'start'})}
async function select(u){
 if(pending)return;
 const before=focus;const id=++seq;focus=u;
 if(!current()){
  try{
   const d=await api('/data',{uid:u,paused:true});
   if(id!==seq)return;
   state=d
  }catch(e){if(id===seq){focus=before;toast(e.message)}return}
 }
 if(id!==seq)return;
 resetSearch();$('analysis').open=false;renderList();renderDetail();showDetail();drawHistory(u);
 if(!fund(focus)&&!current()?.quote){
  try{const d=await api('/data',{uid:u});if(id===seq){state=d;render()}}catch(e){if(id===seq)notice(e.message)}
 }
}
async function edit(action,c){
 if(pending||!c)return;
 const id=++seq;pending=true;$('star').disabled=true;
 try{
  const d=await api('/watch',{action,uid:c.uid,paused:true});if(id!==seq)return;
  state=d;
  if(action!=='remove'){focus=c.uid;resetSearch()}
  else if(focus===c.uid)focus=(d.cards[0]||d.examples[0])?.uid;
  if(!current())focus=(d.cards[0]||d.examples[0])?.uid;
  render();paint();
  if(hist?.uid!==focus)drawHistory(focus);
  if(action==='remove')toast('已移除 '+c.name,()=>edit('add',c));
  else if(action==='add')toast('已加入自选 · '+current().name);
  else toast('已置顶 '+c.name);
  if(action!=='remove')$('list').scrollTop=0
 }catch(e){toast(e.message)}
 finally{pending=false;$('star').disabled=false;if(!fund(focus)&&!current()?.quote)refresh(true);else schedule()}
}
$('star').onclick=()=>edit(owned(focus)?'remove':'add',current());
$('manage').onclick=()=>{editing=!editing;renderList()};
function resetSearch(){
 ++searchId;clearTimeout(searchTimer);$('query').value='';$('clear').hidden=true;$('shortcut').hidden=false;$('matches').hidden=true;$('normal').hidden=false;
}
async function search(online=false){
 const term=$('query').value.trim();if(!term){resetSearch();return}
 const id=++searchId;
 $('matches').hidden=false;$('normal').hidden=true;$('clear').hidden=false;$('shortcut').hidden=true;$('found').textContent=online?'正在联网查找…':'搜索结果';
 const box=$('results');box.replaceChildren();
 try{
  const r=await api('/search',{q:term,online});
  if(id!==searchId)return;
  $('found').textContent='搜索结果'+(r.total?' · '+r.total:'');
  for(const c of r.items){
   const row=el('div',null,'hit'),b=btn('',()=>select(c.uid),'ident');
   b.append(ident(c));const saved=owned(c.uid);
   row.append(b,btn(saved?'查看':'＋ 自选',()=>saved?select(c.uid):edit('add',c),'link'));box.append(row)
  }
  if(!r.total)box.append(el('p',r.excluded?'已排除科创板及科创、双创主题产品。':'没有找到，请试试完整代码或简称。'));
  if(!r.excluded&&!online&&r.total<2&&!/^(sh)?\d{6}$/i.test(term))box.append(btn('联网查找“'+term+'”',()=>search(true),'link'));
  if(r.total>r.items.length)box.append(el('p','只显示前 40 条，请继续输入。'))
 }catch(e){if(id===searchId)box.replaceChildren(el('p',e.message))}
}
$('query').oninput=()=>{++searchId;clearTimeout(searchTimer);$('results').replaceChildren();searchTimer=setTimeout(()=>search(),110)};
$('query').onkeydown=e=>{
 if(e.key==='Escape'){resetSearch();$('query').blur()}
 if(e.key==='Enter'){e.preventDefault();const b=$('results').querySelector('.hit button');if(b)b.click();else{clearTimeout(searchTimer);search().then(()=>$('results').querySelector('.hit button')?.click())}}
};
$('back').onclick=resetSearch;$('clear').onclick=()=>{resetSearch();$('query').focus()};
function beginSearch(){resetSearch();$('query').focus();$('query').scrollIntoView({block:'nearest'})}
$('more').onclick=beginSearch;
document.addEventListener('keydown',e=>{if(e.key==='/'&&document.activeElement.tagName!=='INPUT'&&!$('dialog').open){e.preventDefault();if(view==='quotesTab')beginSearch();else{showTab('pickTab');$('find').focus()}}});
function job(data){
 if(!data)return;
 clearTimeout(jobTimer);
 const running=data.state==='running';
 $('update').disabled=running;$('update').textContent=running?'更新中…':'更新盘后数据';
 if(data.state==='idle')return;
 $('job').hidden=false;$('job').textContent=data.message;
 if(running){jobAt=data.at;jobTimer=setTimeout(pollJob,4000)}
 else if(jobAt){jobAt='';hist=null;loadToday();for(const id of ['reportView','riskView'])$(id).removeAttribute('src');loadPool();setTimeout(()=>refresh(true),100)}
}
async function pollJob(){try{job(await api('/status'))}catch(e){notice(e.message);jobTimer=setTimeout(pollJob,6000)}}
function update(){modal('更新盘后数据',['将联网获取场外基金净值、沪市主板和 ETF 的日线、公告，重新生成简报。通常需要几分钟，更新期间可以继续看行情。','只想看最新价格，点“刷新报价”就可以。'],'开始更新',async()=>{try{job(await api('/update'))}catch(e){notice(e.message)}})}
$('update').onclick=update;

$('refresh').onclick=()=>refresh(true);$('frequency').value=sessionStorage.getItem('frequency')||'10';
$('frequency').onchange=()=>{sessionStorage.setItem('frequency',$('frequency').value);refresh()};
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});


async function drawHistory(u){
 if(!u)return;
 const id=++chartId;hist=null;adjustment='raw';loadingChart=u;paintAdjustment();
 $('plot').setAttribute('hidden','');$('tooltip').hidden=true;$('waiting').hidden=false;$('waiting').textContent='正在读取日线…';
 for(const key of ['chartdates','basis','summary','brief','lastclose','events','adjustmentNote'])$(key).replaceChildren();
 try{
  const data=await api('/chart',{uid:u,online:true});
  if(id===chartId)loadingChart='';
  if(id!==chartId||focus!==u)return;
  hist={uid:u,...data};paintAdjustment();const rows=hist.rows,last=rows.at(-1);
  if(!fund(u)){
   $('adjustmentNote').textContent=adjustmentNote();
   $('adjustmentNote').className=adjustmentAvailable()?'adjustmentNote':'adjustmentNote warn';
  }
  if(rows.length>=2){
   $('waiting').hidden=true;$('plot').removeAttribute('hidden');plot();
   $('lastclose').textContent=last[0];
   if(fund(u)){$('brief').textContent=explanation({uid:u,...current().nav})+' 图中为单位净值，分红会影响图示涨跌。';return}
  }else{
   $('waiting').textContent=fund(u)?'暂时没有足够的净值记录。':'暂时没有足够的日线数据。';$('waiting').append(btn('重新获取',()=>drawHistory(focus),'link'));$('brief').textContent=fund(u)?explanation({uid:u,...current().nav}):'日线不足，暂时无法生成小结。'
  }
  for(const ev of data.events){
   const row=el('div');row.append(el('small',ev.day));
   if(ev.url){const a=el('a',ev.title+' ↗');a.href=ev.url;a.target='_blank';a.rel='noopener noreferrer';row.append(a)}
   else row.append(el('span',ev.title));
   $('events').append(row)
  }
  if(!data.events.length)$('events').textContent='本机暂无相关公告。请以交易所和公司披露为准。'
 }catch(e){if(id===chartId)loadingChart='';if(id===chartId){$('waiting').textContent='日线加载失败。';$('waiting').append(btn('重试',()=>drawHistory(focus),'link'));$('brief').textContent=e.message}}
}
function closeBrief(rows){
 const last=rows.at(-1);
 const sentence=[];
 if(rows.length>5){
  const diff=(last[2]/rows.at(-6)[2]-1)*100;
  sentence.push('近 5 个交易日'+(diff===0?'收盘价持平':(diff>0?'上涨 ':'下跌 ')+number(Math.abs(diff))+'%')+'。')
 }
 if(rows.length>=20){
  const part=rows.slice(-20),avg=part.reduce((n,x)=>n+x[2],0)/20;
  const vol=part.reduce((n,x)=>n+x[5],0)/20;
  sentence.push('收盘价 '+px(last[2])+' 元，'+(last[2]>avg?'高于':last[2]===avg?'等于':'低于')+'近 20 日均价 '+px(avg)+' 元。');
  if(vol>0)sentence.push('当天成交量为近 20 日平均的 '+number(last[5]/vol)+' 倍。')
 }
 $('brief').textContent=sentence.join('')||'已收到 '+rows.length+' 个交易日的数据，暂时无法比较。'
}
function adjustmentNote(){
 if(hist?.adjustment?.available&&!adjustmentAvailable())return '前复权日线不完整，已保持不复权。';
 return hist?.adjustment?.reason||'前复权依据未提供，已保持不复权。';
}
function adjustmentAvailable(){
 return Boolean(hist?.uid===focus&&!fund(focus)&&hist.adjustment?.available&&hist.rows.length>=2&&hist.adjusted_rows?.length===hist.rows.length);
}
function plot(){
 if(!hist||hist.uid!==focus||hist.rows.length<2)return;
 paintAdjustment();
 const source=adjustment==='qfq'?hist.adjusted_rows:hist.rows;
 if(!fund(focus))closeBrief(source);
 const svg=$('plot'),box=$('graph'),tip=$('tooltip'),w=box.clientWidth,h=box.clientHeight;
 if(!w||!h)return;
 const rows=source.slice(-period),n=rows.length,first=rows[0],last=rows[n-1];
 const nav=fund(focus),candles=!nav&&mode==='candles',high=Math.max(...rows.map(r=>r[3])),low=Math.min(...rows.map(r=>r[4])),maxV=Math.max(1,...rows.map(r=>r[5]));
 const spread=(high-low)||high*.01||1,top=high+spread*.04,bot=low-spread*.04;
 const left=6,right=w-(w<450?54:69),y0=11,y1=nav?h-30:h*.69,v0=y1+24,v1=h-25;
 const step=(right-left)/n,bw=Math.min(16,Math.max(.8,step*.63));
 const xx=i=>left+step*(i+.5),yy=p=>y0+(top-p)/(top-bot)*(y1-y0);
 const ret=(last[2]/first[2]-1)*100;
 $('summary').replaceChildren();
 for(const [k,v,c] of [[nav?'净值变化':'区间涨跌',pct(ret),color(ret)],['最高',px(high)],['最低',px(low)]]){
  const e=el('span',k);e.append(el('b',v,c));$('summary').append(e)
 }
 $('chartdates').textContent=first[0]+' 至 '+last[0]+'　'+n+(nav?' 个净值日':' 个交易日');
 $('basis').textContent=hist.origin+(nav?' · 单位净值':adjustment==='qfq'?' · 前复权 · '+(hist.adjustment.source||'本地复权因子'):' · 不复权');
 const ns='http://www.w3.org/2000/svg';
 const make=(tag,attrs={},parent=svg)=>{const e=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);parent.append(e);return e};
 const line=(x1,y1,x2,y2,stroke,extra={})=>make('line',{x1,y1,x2,y2,stroke,...extra});
 const text=(x,y,label,anchor='start')=>{const t=make('text',{x,y,fill:'#74839a','font-size':11.5,'text-anchor':anchor});t.textContent=label;return t};
 svg.replaceChildren();svg.setAttribute('viewBox','0 0 '+w+' '+h);
 for(let i=0;i<5;i++){
  const v=top-(top-bot)*i/4,y=yy(v);line(left,y,right,y,'#e4e9f0',{'stroke-dasharray':'3 3'});text(w-2,y+4,px(v),'end')
 }
 const ticks=w<440?4:w<700?5:7;
 for(let j=0;j<Math.min(ticks,n);j++){
  const i=Math.round(j*(n-1)/(Math.min(n,ticks)-1));
  text(xx(i),h-4,rows[i][0].slice(5).replace('-','/'),i===0?'start':i===n-1?'end':'middle')
 }
 if(!nav){line(left,v1,right,v1,'#e3e8f2');text(w-1,v0+8,'成交量','end');
 for(let i=0;i<n;i++){
  const [,o,c,hi,lo,v]=rows[i],x=xx(i),ink=c>=o?'#d84443':'#235ed2';
  const vh=Math.max(1,(v1-v0)*v/maxV);
  make('rect',{x:x-bw/2,y:v1-vh,width:bw,height:vh,fill:candles?ink:'#97b8f6',opacity:candles?.65:.85});
  if(candles){
   line(x,yy(hi),x,yy(lo),ink);
   make('rect',{x:x-bw/2,y:yy(Math.max(o,c)),width:bw,height:Math.max(1,Math.abs(yy(o)-yy(c))),fill:ink})
  }
 }
 }
 if(!candles){
  const defs=make('defs'),g=make('linearGradient',{id:'fill',x1:0,y1:0,x2:0,y2:1},defs);
  make('stop',{offset:'0%','stop-color':'#367afb','stop-opacity':.21},g);
  make('stop',{offset:'100%','stop-color':'#367afb','stop-opacity':.015},g);
  const path=rows.map((r,i)=>(i?'L':'M')+xx(i)+','+yy(r[2])).join('');
  make('path',{d:path+'L'+xx(n-1)+','+y1+'L'+xx(0)+','+y1+'Z',fill:'url(#fill)'});
  make('path',{d:path,fill:'none',stroke:'#185ddd','stroke-width':2.1,'stroke-linejoin':'round','stroke-linecap':'round'});
  make('circle',{cx:xx(n-1),cy:yy(last[2]),r:4,fill:'#185ddd',stroke:'white','stroke-width':1.8})
 }
 const cross=line(0,y0,0,v1,'#8ba1c3',{'stroke-dasharray':'4 3',visibility:'hidden'});
 const point=make('circle',{r:4,fill:'#185ddd',stroke:'white','stroke-width':2,visibility:'hidden'});
 tip.hidden=true;
 svg.onpointermove=e=>{
  const i=Math.max(0,Math.min(n-1,Math.floor((e.clientX-svg.getBoundingClientRect().left-left)/step))),x=xx(i);
  const [day,o,c,hi,lo,v]=rows[i];
  cross.setAttribute('x1',x);cross.setAttribute('x2',x);point.setAttribute('cx',x);point.setAttribute('cy',yy(c));
  for(const item of [cross,point])item.setAttribute('visibility','visible');
  tip.replaceChildren(el('b',day));tip.hidden=false;tip.style.left=(x>right*.5?9:Math.max(w-180,0))+'px';
  for(const [label,val] of nav?[['单位净值',px(c)]]:[['开盘',px(o)],['收盘',px(c)],['最高',px(hi)],['最低',px(lo)],['成交量',fmt(v)+(etf(focus)?'份':'股')]]){
   const row=el('div');row.append(el('span',label),el('b',val));tip.append(row)
  }
 };
 svg.onpointerleave=()=>{tip.hidden=true;for(const item of [cross,point])item.setAttribute('visibility','hidden')}
}
function paintAdjustment(){
 const box=$('adjustments');if(!box)return;
 const available=adjustmentAvailable();
 const q=box.querySelector('[data-adjustment=qfq]');
 q.disabled=!available;q.title=available?'使用本地复权因子，口径与箱体一致。':adjustmentNote();
 if(!available)adjustment='raw';
 $('briefTitle').textContent=fund(focus)?'净值说明':'收盘小结 · '+(adjustment==='qfq'?'前复权':'不复权');
 for(const b of box.querySelectorAll('[data-adjustment]'))b.classList.toggle('active',b.dataset.adjustment===adjustment);
}
for(const key of ['period','mode','adjustment']){
 const buttons=document.querySelectorAll('[data-'+key+']');
 for(const b of buttons)b.onclick=()=>{
  for(const other of buttons)other.classList.toggle('active',other===b);
  if(key==='period')period=Number(b.dataset.period);else if(key==='mode')mode=b.dataset.mode;else if(!b.disabled)adjustment=b.dataset.adjustment;plot()
 }
}
new ResizeObserver(()=>plot()).observe($('graph'));
