// 选品表只使用盘后截面，不把实时价格混进区间比较。
let view='todayTab',pool=[],poolInfo={},type='stock',poolTimer,poolSeq=0,page=0,sort='',asc=false,expanded='',compareOpen=false;
const chosen=new Map(),pageSize=25;
function showTab(k){
 view=k;$('front').hidden=k!=='todayTab';$('pinbar').hidden=!state?.cards.length||!['todayTab','pickTab'].includes(k);if(k==='todayTab')loadToday();
 for(const id of ['todayTab','pickTab','quotesTab','report','risk'])$(id).classList.toggle('here',k===id);
 $('picker').hidden=k!=='pickTab';$('watchView').hidden=k!=='quotesTab';
 $('subview').hidden=!['report','risk'].includes(k);
 if(k==='quotesTab'){resetSearch();requestAnimationFrame(plot)}
 showReports();window.scrollTo({top:0})
}
function showReports(){
 $('missing').hidden=true;
 for(const id of ['report','risk']){
  const frame=$(id+'View');
  frame.hidden=id!==view||!state?.[id];
  if(view===id){
   if(!frame.hidden && !frame.getAttribute('src'))frame.src='/'+id;
   $('missing').hidden=!!state?.[id]
  }
 }
}
for(const id of ['todayTab','pickTab','quotesTab','report','risk'])$(id).onclick=()=>showTab(id);
$('firstUpdate').onclick=update;
function preview(u){showTab('quotesTab');select(u)}
function watchStrip(){
 const bar=$('pinbar');bar.hidden=!state?.cards.length||!['todayTab','pickTab'].includes(view);bar.replaceChildren();
 if(bar.hidden)return;
 bar.append(btn('我的自选  '+state.cards.length,()=>showTab('quotesTab'),'link'));
 for(const r of state.cards){
  const tag=btn(r.name,()=>preview(r.uid)),d=r.quote||r.nav;
  if(d)tag.append(el('span',px(d.price,r.uid),color(d.pct)));
  tag.title=r.uid.slice(2)+' '+(d?.time||d?.date||'')+' '+r.tag;bar.append(tag)
 }
}
const clean=s=>s.toLowerCase().replace(/[\s（）()·-]/g,'').replace(/纳斯达克|nasdaq/g,'纳指').replaceAll('标普指数','标普').replaceAll('纳指etf','纳指100etf');
const kind=u=>fund(u)?'fund':etf(u)?'etf':'stock';
const displayType=r=>fund(r.uid)?'场外 '+(r.share||''):(etf(r.uid)?r.board:'沪市主板');
const amount=v=>v?fmt(v):'—';
const quota=r=>r.buy==='限大额'&&r.quota>0?r.quota+' 元/日':'—';
function condition(r){
 if(fund(r.uid))return r.buy||'待更新';
 if(r.box&&$('shape').value==='R')return r.box.state;
 if(!r.state)return '数据不足';
 if(r.state==='已确认')return r.track.startsWith('A')?'震荡低位回升':'上升趋势回调';
 return r.state
}
function explanation(r){
 if(fund(r.uid))return [r.overseas?'跨境指数基金，净值披露可能滞后。':'场外指数基金。',r.share?r.share+' 类份额。':'',
   '申购'+(r.buy||'待核')+'，'+(r.sell||'赎回待核')+'。',r.minimum?'起购 '+r.minimum+' 元。':'',
   r.buy==='限大额'?'日限额参考 '+quota(r)+'。':'',r.fee!=null?'申购费率参考 '+number(r.fee)+'%，未含赎回费和持续费用。':'','以购买渠道的费率、限额和确认日为准。'].join('');
 if(r.box&&$('shape').value==='R'){
  const b=r.box,format=v=>px(v,r.uid);
  return '长期箱体 · '+b.state+'。低位区 '+format(b.low)+'–'+format(b.buy)+'，卖区 '+format(b.sell)+'–'+format(b.high)+'，保护线 '+format(b.stop)+'。过去 500 个交易日上下穿越 '+b.crosses+' 次，最近 20 天有 '+b.inside+' 天在箱内。仅为价格形态，风险筛选与次日开盘条件见每日关注。'+(r.reason||'')
 }
 if(!r.state)return '本地缺少可用历史或不在当前策略范围。点名称可看行情，更新盘后数据可补充资料。';
 const why=r.state!=='已确认'?'':r.track.startsWith('A')?'价格处在近 120 日相对低位，最近一个交易日止跌回升。':'20 日均价高于 60 日均价，60 日均价高于 120 日均价，价格从近期高点回落后回升。';
 return [why,(r.track||'')+' · '+condition(r),r.why,r.reason].filter(Boolean).join('　')
}
let firstPool=true;
async function loadPool(force=false){
 const id=++poolSeq;clearTimeout(poolTimer);
 try{
  const d=await api(force?'/funds':'/pool');
  if(id!==poolSeq)return;
  poolInfo=d;pool=d.items;
  for(const r of pool)if(chosen.has(r.uid))chosen.set(r.uid,r);
  if(firstPool&&!$('find').value&&type==='stock'&&!pool.some(r=>r.state==='已确认'))$('shape').value='';
  firstPool=false;
  const running=d.status==='running';
  $('fundRefresh').textContent=running?'正在更新净值…':'更新基金净值';$('fundRefresh').disabled=running;
  paint();
  if(running)poolTimer=setTimeout(()=>loadPool(),4500);
  else if(force||d.status==='done'){if(fund(focus))hist=null;refresh(false,true)}
 }catch(e){$('poolHint').textContent=e.message;$('fundRefresh').disabled=false}
}
function clearCriteria(){
 for(const k of ['shape','perf','share','access'])$(k).value='';
 $('amount').value='0';$('cross').checked=false;$('omit').checked=true;sort='';asc=false;expanded='';page=0;
}
function changeType(k){
 type=k;clearCriteria();paint()
}
function shortcut(key){
 $('find').value=key;changeType('all')
}
for(const b of $('types').children)b.onclick=()=>changeType(b.dataset.type);
for(const b of document.querySelectorAll('[data-key]'))b.onclick=()=>shortcut(b.dataset.key);
for(const b of document.querySelectorAll('[data-preset]'))b.onclick=()=>{
 clearCriteria();$('find').value='';
 if(['R','hit'].includes(b.dataset.preset)){if(!['stock','etf'].includes(type))type='stock';$('shape').value=b.dataset.preset}
 else $('perf').value=b.dataset.preset;
 paint()
};
$('clearFilters').onclick=()=>{$('find').value='';clearCriteria();paint()};
$('find').oninput=()=>{clearCriteria();type='all';paint()};
for(const field of ['shape','perf','amount','access','share','cross','omit'])$(field).onchange=()=>{page=0;paint()};
$('fundRefresh').onclick=()=>loadPool(true);
$('prevPage').onclick=()=>{page--;paint();$('picker').scrollIntoView()};
$('nextPage').onclick=()=>{page++;paint();$('picker').scrollIntoView()};
function matches(r){
 const k=kind(r.uid);
 if(type!=='all'&&type!==k)return false;
 if(k==='stock'&&$('omit').checked&&/^(?:S?\*?ST|退市)|退市|退$/i.test(r.name))return false;
 if($('cross').checked&&!(r.overseas||r.board==='跨境ETF'))return false;
 if($('share').value&&r.share!==$('share').value||$('access').value&&r.buy!==$('access').value)return false;
 const shape=$('shape').value,p=$('perf').value,min=Number($('amount').value);
 if(min&&!(r.liq>=min))return false;
 if(shape==='R'&&!r.box)return false;
 if(shape==='观察'&&r.state!=='观察')return false;
 if(shape&&!['R','观察'].includes(shape)&&(r.state!=='已确认'||(shape!=='hit'&&!r.track.startsWith(shape))))return false;
 return !p||(p==='pull'?r.quarter>0&&r.month<0:p==='trend'?r.month>0&&r.quarter>0:r.month<0)
}
function compareButton(r){
 const b=btn(chosen.has(r.uid)?'已选':'对比',()=>{
  if(chosen.has(r.uid))chosen.delete(r.uid);
  else if(chosen.size<4)chosen.set(r.uid,r);
  else {toast('最多同时对比 4 只，请先移除一只');return}
  if(chosen.size<2)compareOpen=false;
  paint()
 },chosen.has(r.uid)?'link marked':'mutedBtn');
 b.setAttribute('aria-pressed',String(chosen.has(r.uid)));return b
}
function saveButton(r){
 const saved=owned(r.uid);
 const b=btn(saved?'★ 自选':'＋ 自选',()=>edit(saved?'remove':'add',r),saved?'link marked':'link');
 b.title=(saved?'移出自选 · ':'加入自选 · ')+r.name;b.disabled=!state;return b
}
$('compare').onclick=()=>{compareOpen=!compareOpen;paintCompare();if(compareOpen)$('comparePanel').scrollIntoView({block:'nearest'})};
function paintCompare(){
 const box=$('comparePanel'),rows=[...chosen.values()];box.hidden=!rows.length;box.replaceChildren();
 $('compare').disabled=rows.length<2;$('compare').textContent=(compareOpen?'收起对比':'对比')+' ('+rows.length+'/4)';
 if(!rows.length)return;
 const bar=el('div',null,'basket');bar.append(el('b','已选'));
 for(const r of rows)bar.append(btn(r.name+'  ×',()=>{chosen.delete(r.uid);if(chosen.size<2)compareOpen=false;paint()},'link'));
 bar.append(btn('清空',()=>{chosen.clear();compareOpen=false;paint()}));box.append(bar);
 if(!compareOpen)return;
 const port=el('div',null,'tableport'),table=el('table');
 for(const [title,value] of [['名称',r=>r.name],['代码 / 类型',r=>r.uid.slice(2)+' · '+displayType(r)],['数据日期',r=>r.date],
  ['收盘价 / 单位净值',r=>px(r.price,r.uid)],['近 1 月',r=>pct(r.month)],['近 3 月',r=>pct(r.quarter)],...(rows.every(r=>fund(r.uid))?[]:[['日成交额中位数',r=>amount(r.liq)]]),['形态 / 申购',condition],
  ...(rows.some(r=>fund(r.uid))?[['近 1 年（场外）',r=>pct(r.year)],['日限额参考',quota],['申购费率参考',r=>r.fee==null?'—':number(r.fee)+'%']]:[]),['筛选依据与限制',explanation]]){
  const tr=table.insertRow();tr.append(el('th',title));
  for(const r of rows)tr.append(el('td',value(r)||'—'))
 }
 port.append(table);box.append(port)
}
function paint(){
 const isFund=type==='fund',all=type==='all',term=clean($('find').value);
 for(const b of $('types').children)b.classList.toggle('on',type===b.dataset.type);
 $('riskBox').hidden=!all&&type!=='stock';$('crossBox').hidden=!['fund','etf'].includes(type);
 $('share').hidden=$('access').hidden=!isFund;$('shape').hidden=$('amount').hidden=isFund||all;
 for(const b of document.querySelectorAll('[data-preset]'))b.classList.toggle('on',b.dataset.preset===($('shape').value||$('perf').value));
 const rows=pool.filter(r=>matches(r)&&term!=='科创'&&(!term||clean(r.uid+r.name).includes(term)));
 if(sort)rows.sort((a,b)=>a[sort]==null?b[sort]==null?0:1:b[sort]==null?-1:(asc?1:-1)*(a[sort]-b[sort]));
 else if($('shape').value==='R')rows.sort((a,b)=>Number(b.box.ready)-Number(a.box.ready)||a.box.position-b.box.position);
 else rows.sort((a,b)=>Number(!!b.price)-Number(!!a.price)||Number(b.state==='已确认')-Number(a.state==='已确认')||(b.liq||0)-(a.liq||0)||a.uid.localeCompare(b.uid));
 const pages=Math.max(1,Math.ceil(rows.length/pageSize));page=Math.min(Math.max(0,page),pages-1);
 $('resultTotal').textContent=rows.length.toLocaleString()+' 个结果';
 $('poolHint').textContent=[poolInfo.status==='error'?'基金更新失败，请核对净值日期并稍后重试。':'',
  !isFund?(poolInfo.session?'场内收盘 '+poolInfo.session+' · 月涨跌按复权价估算，日成交额取近 20 日中位数。':'场内指标需先点右上角「更新盘后数据」。'):'',
  isFund||all?'天天基金采集于 '+(poolInfo.at?.slice(0,10)||'待更新')+' · 净值归属日见各行，申购限制以销售渠道为准。':'',
  '点名称看走势，点「依据」了解风险。仅供研究。'].filter(Boolean).join(' ');
 const head=document.createElement('tr');$('cols').replaceChildren(head);
 for(const [label,k] of [['名称 / 代码',''],['数据日期',''],[isFund?'单位净值':all?'收盘 / 净值':'收盘价','price'],['近 1 月','month'],['近 3 月','quarter'],[isFund?'限额参考':all?'成交额 / 限额':'日成交额',isFund?'quota':all?'':'liq'],[isFund?'申购状态':all?'形态 / 申购':'技术形态',''],['操作','']]){
  const h=el('th');if(k)h.append(btn(label+(sort===k?(asc?' ↑':' ↓'):' ↕'),()=>{asc=sort===k?!asc:false;sort=k;page=0;paint()}));else h.textContent=label;head.append(h)
 }
 const body=$('entries');body.replaceChildren();
 for(const r of rows.slice(page*pageSize,(page+1)*pageSize)){
  const tr=body.insertRow();tr.dataset.uid=r.uid;const name=btn('',()=>preview(r.uid),'ident');
  name.append(el('strong',r.name),el('small',r.uid.slice(2)+'　'+displayType(r)));name.title=r.name;
  tr.insertCell().append(name);
  for(const [v,c] of [[r.date||'—',''],[px(r.price,r.uid),''],[pct(r.month),color(r.month)],[pct(r.quarter),color(r.quarter)],[fund(r.uid)?quota(r):amount(r.liq),''],[condition(r),r.state==='已确认'?'marked':'']])tr.append(el('td',v,c));
  const actions=el('div',null,'rowActions');actions.append(btn(expanded===r.uid?'收起':'依据',()=>{expanded=expanded===r.uid?'':r.uid;paint()}),compareButton(r),saveButton(r));
  tr.insertCell().append(actions);
  if(expanded===r.uid){const cell=body.insertRow().insertCell();cell.colSpan=8;cell.className='whyRow';cell.textContent=explanation(r)}
 }
 $('noMatch').hidden=!!rows.length;$('noMatch').textContent=poolInfo.status==='running'?'正在补充基金与证券名册…':'没有匹配项。可以清空搜索或重置筛选。';
 $('pageNo').textContent=(page+1)+' / '+pages;$('prevPage').disabled=!page;$('nextPage').disabled=page+1>=pages;
 $('sourceNote').textContent='技术触发仅供研究，策略未通过样本外验证。场外涨跌按公开数据列示。';
 paintCompare()
}
$('shape').value='hit';
loadPool();
refresh(false,true).then(()=>refresh());
