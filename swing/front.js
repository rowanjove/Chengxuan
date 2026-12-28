let bulletin={},selectedUid='',taskOn=false,bulletinKey='';
let approach='all';
const currentIdeas=()=>approach==='all'?(bulletin.picks||[]):(bulletin.groups?.[approach]||[]);
const chosenItem=()=>currentIdeas().find(x=>x.uid===selectedUid);
function channelGraph(item){
 const wrap=$('boxChart'),b=item.box;
 wrap.hidden=!b?.path?.length;wrap.replaceChildren();
 if(wrap.hidden)return;
 const v=b.path,min=Math.min(...v,b.stop),max=Math.max(...v,b.high);
 const y=z=>9+124*(max-z)/(max-min),x=i=>6+393*i/(v.length-1);
 function draw(parent,tag,attrs,txt){
  const e=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [k,val] of Object.entries(attrs))e.setAttribute(k,val);
  if(txt)e.textContent=txt;
  parent.append(e);return e
 }
 const svg=draw(wrap,'svg',{viewBox:'0 0 475 147',role:'img','aria-label':'最近 520 根复权收盘价，蓝色为低位区，橙色为卖区，虚线为保护价'});
 for(const [lo,hi,fill,ink,txt] of [[b.low,b.buy,'#d5e7ff','#174895','低位'],[b.sell,b.high,'#ffe9ce','#90490c','卖区']]){
  draw(svg,'rect',{x:4,y:y(hi),width:399,height:y(lo)-y(hi),fill});
  draw(svg,'text',{x:410,y:y((lo+hi)/2)+4,fill:ink,'font-size':13},txt);
 }
 draw(svg,'line',{x1:4,x2:403,y1:y(b.stop),y2:y(b.stop),stroke:'#ad6234','stroke-dasharray':'5 4'});
 draw(svg,'polyline',{points:v.map((p,i)=>[x(i),y(p)].join(',')).join(' '),fill:'none',stroke:'#27599e','stroke-width':1.35,'stroke-linejoin':'round'});
 draw(svg,'circle',{cx:399,cy:y(v[v.length-1]),r:3.6,fill:'#0f3894',stroke:'#fff'});
 const key=el('div');key.append(el('span','520 个交易日前'),el('span','虚线为保护价 · 最新收盘 ●'));wrap.append(key)
}
function sparkline(data){
 const wrap=el('span',null,'trend');
 if(!data||data.length<2){wrap.textContent='—';return wrap}
 const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
 svg.setAttribute('viewBox','0 0 108 37');svg.setAttribute('aria-hidden','true');
 const min=Math.min(...data),max=Math.max(...data);
 const path=document.createElementNS(ns,'polyline');
 path.setAttribute('points',data.map((v,i)=>[2+104*i/(data.length-1),33-29*(v-min)/(max-min||1)].join(',')).join(' '));
 path.setAttribute('fill','none');path.setAttribute('stroke','#3166c5');path.setAttribute('stroke-width','1.8');path.setAttribute('stroke-linejoin','round');
 svg.append(path);wrap.append(svg);return wrap
}
function syncMemo(){
 const item=chosenItem();
 if(!item)return;
 $('memoStar').disabled=!state;
 $('memoStar').textContent=owned(item.uid)?'★ 已自选':'＋ 自选';
 const line=$('liveCheck'),card=state?.ideas?.find(x=>x.uid===item.uid),q=card?.quote;
 line.hidden=true;
 if(!item.bounds||!q||!bulletin.expired||q.time.slice(0,10)!==bulletin.next||q.time.slice(11,16)<'09:30'||!(q.open>0))return;
 const [lo,hi]=item.bounds||item.zone.split(' – ').map(Number);
 const result=q.open>=lo&&q.open<=hi?'落在区间内':'超出区间，跳过';
 line.textContent=bulletin.next.slice(5)+' 开盘 '+px(q.open,item.uid)+'，'+result+'。'+q.time.slice(11,16)+' 报价 '+px(q.price,item.uid)+' · '+card.tag+' · '+q.source;
 line.hidden=false;
}
function displayIdea(item,scroll=false){
 selectedUid=item.uid;
 for(const row of $('shortlist').children)row.setAttribute('aria-pressed',String(row.dataset.uid===selectedUid));
 const nav=fund(item.uid);
 $('memoCode').textContent=item.kind+'　'+item.uid.slice(2)+'　'+item.date;
 $('memoName').textContent=item.name;
 $('reasonText').textContent=item.why;
 channelGraph(item);
 $('upperZone').hidden=!item.box;
 $('sellZone').textContent=item.box?px(item.box.sell,item.uid)+' – '+px(item.box.high,item.uid):'';
 $('upperZone').parentElement.classList.toggle('threeZones',!!item.box);
 $('entryTitle').textContent=nav?'申购复核条件':!item.bounds?(item.box?'低位区 · 未触发':'数据待核'):bulletin.expired?'历史观察区间':'次日开盘观察区间';
 $('stopTitle').textContent=nav?'净值复核线':item.box?'保护线':'初始保护参考';
 $('zone').textContent=item.zone;$('protect').textContent=item.stop;
 $('entryText').textContent=item.bounds&&bulletin.expired?'仅复盘开盘条件，不代表成交。请等待下一期，不追价。':item.rule;
 $('exitText').textContent=item.exit;$('riskText').textContent=item.risk;
 $('distance').textContent=item.distance||'';
 $('mathText').textContent=item.detail;$('moreReason').open=false;
 $('memoChart').textContent=nav?'查看净值走势  →':'查看走势与公告  →';
 syncMemo();
 if(scroll&&innerWidth<980)$('memo').scrollIntoView({block:'start',behavior:'smooth'})
}
$('memoChart').onclick=()=>preview(selectedUid);
$('memoStar').onclick=()=>edit(owned(selectedUid)?'remove':'add',chosenItem());
$('firstRun').onclick=update;$('goPick').onclick=()=>showTab('pickTab');
function review(data){
 const r=data.review||{days:0,latest:[],stats:{}};
 $('reviewTitle').textContent='清单复盘与策略检验　'+(r.days?'已记录 '+r.days+' 个交易日':'等待首份盘后记录');
 $('reviewHelp').textContent=(r.days?'其中 '+r.empty+' 天没有候选。'+Object.entries(r.stats).map(([k,n])=>k+' '+n+' 次').join('，')+(Object.keys(r.stats).length?'。':''):'')+
 '每天只记录截止前第一份有效清单，补算不计入。下一交易日核对开盘区间或净值，第 5、20 个交易日比较复权收盘价或单位净值。未扣费用，不代表买卖收益。'+(r.legacy?' 旧版有 '+r.legacy+' 条场内记录未区分核验资格，单独保留。':'')+(r.damaged?'有 '+r.damaged+' 份存档待核。':'');
 const rows=$('reviews');rows.replaceChildren();
 for(const x of r.latest){
  const row=el('div',null,'reviewRow');
  row.append(el('span',x.origin.slice(5)+' 入选 · 第 '+x.age+' 天'),el('b',x.name),el('span',x.status+(x.opening?' '+px(x.opening,x.uid):x.change!=null?' '+pct(100*x.change):'')));
  rows.append(row)
 }
}
async function loadToday(){
 try{
  const data=await api('/overview'),key=[data.run,data.created,data.expired].join('|');
  if(key===bulletinKey)return;
  bulletinKey=key;bulletin=data;
  renderApproach();
 }catch(e){$('coverage').textContent=e.message}
}
function renderApproach(){
  const data=bulletin,list=currentIdeas(),bar=$('approaches');
  bar.hidden=!data.session;bar.replaceChildren();
  const titles={all:'每日精选',box:'长期箱体',swing:'震荡回升',trend:'趋势回调',nav:'场外基金'};
  for(const [id,title] of Object.entries(titles)){
   const b=btn(title,()=>{approach=id;selectedUid='';renderApproach()});
   b.dataset.strategy=id;b.setAttribute('aria-pressed',String(approach===id));
   b.append(el('small',String(id==='all'?data.picks?.length||0:data.groups?.[id]?.length||0)));bar.append(b)
  }
  $('asof').textContent=data.session?data.session+' 收盘  /  '+(data.expired?'场内开盘窗口已过':'下次复核 '+data.next):'';
  $('asof').className=data.expired?'expired':'';
  review(data);
  const count=data.box_count||0,hits=data.box_hits||0;
  $('coverage').textContent=!data.session?'':({
   all:'扫描 '+data.scanned.toLocaleString()+' 只场内标的。长期箱体 '+count+' 只，符合次日开盘观察条件 '+hits+' 只。精选优先看箱体，再看震荡、趋势和场外基金。',
   box:'用 500 个交易日定区间，最近 20 日单独检验。'+count+' 只通过初筛，'+hits+' 只符合开盘条件。优先显示靠近下沿的 5 只，等待中的不计入精选。',
   swing:'近 120 日处于低位，最近一个交易日回升。按成交额显示前 5 只，待核项不计入精选。',
   trend:'均线向上排列，回调后重新走高。按成交额显示前 5 只，待核项不计入精选。',
   nav:'近 3 月上涨、近 1 月回调，从开放申赎的指数基金中选出 1 只观察。'
  })[approach];
  $('focusEmpty').hidden=!!list.length;$('briefing').hidden=!list.length;
  if(!list.length){
   $('emptyTitle').textContent=data.session?'本期没有符合条件的观察对象':'准备第一份清单';
   $('emptyText').textContent=data.session?(approach==='box'?'长期箱体至少需要 520 根有效复权日线。区间不稳定、近期急涨或风险未通过时跳过。':'可以切换上方策略查看其他候选。'+(data.notes||[]).join('，')):'首次使用请更新数据。长期箱体需要 520 根有效日线，其他场内策略需要 251 根。历史不足时可先看基金或导入日线。';
   return
  }
  $('shortlist').replaceChildren();
  for(const item of list){
   const row=btn('',()=>displayIdea(item,true),'idea');
   row.dataset.uid=item.uid;
   const id=el('span',null,'security'),price=el('span',null,'latest'),action=el('span',null,'condition');
   id.append(el('b',item.name),el('small',item.uid.slice(2)+'　'+item.kind));
   price.append(el('b',item.price),el('small',item.date.slice(5)));
   action.append(el('b',item.box&&!item.bounds?item.phase:item.zone),el('small',item.box&&approach==='box'?(item.bounds?'低位回升 · 看开盘':'低位 '+item.zone):item.label));
   row.append(id,sparkline(item.spark),price,action);
   $('shortlist').append(row)
  }
  $('missed').textContent=approach==='box'?'低位区是等待范围。回升得到确认后，开盘上限还会受信号日收盘价约束。跌破保护线需重新评估。':(data.notes.length?data.notes.join('，')+'。':'')+'申购状态和限额请在购买渠道复核。';
  displayIdea(chosenItem()||list[0]);
}
async function autoMode(action){
 $('auto').disabled=true;
 try{
  const reply=await api('/schedule',{action});taskOn=reply.enabled;
  $('auto').textContent=taskOn?'每日 19:30 自动更新  ·  管理':'开启每日自动更新';
  if(action!=='check')toast(taskOn?'已设置每日 19:30 自动更新':'已移除定时任务')
 }catch(e){$('auto').textContent='检查自动更新';notice(e.message)}
 finally{$('auto').disabled=false}
}
$('auto').onclick=()=>modal('每日自动更新',['Windows 任务计划于本机时间 19:30 启动，非交易日跳过。电脑须开机且当前用户已登录。关闭浏览器后仍可运行，不自动交易。'],taskOn?'关闭定时更新':'开启定时更新',()=>autoMode(taskOn?'disable':'enable'));
loadToday();autoMode('check');
document.addEventListener('visibilitychange',()=>{if(!document.hidden)loadToday()});
setInterval(()=>{if(!document.hidden&&view==='todayTab')loadToday()},30000);
