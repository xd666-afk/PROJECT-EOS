/* Observer navigation is local. No deck or camera operation takes over a ruler. */
let stageRealm=null,realmOverview=false;
const stageWords={...BUILD_NAMES,...POLICY_LABELS,agriculture:'农业',writing:'文字',bronze_metallurgy:'青铜冶炼',
  BUILD:'建设',SET_POLICY:'调整政策',SET_RESEARCH:'调整研究',TRADE:'贸易',NO_OP:'等待',BALANCED:'均衡发展',
  military:'军事',industry:'工业',research:'研究',trade:'贸易',food:'粮食',housing:'住宅'};
function stageText(raw){
  return String(raw||'').replace(/\b[A-Za-z][A-Za-z0-9_]*\b/g,k=>Object.hasOwn(stageWords,k)?stageWords[k]:k);
}
function responseText(row){
  const info=row.evidence;
  if(info?.city_id&&info.city_tiles!=null){
    const city=STATE.countries[row.country_id]?.cities?.find(c=>c.city_id===info.city_id);
    return (city?.name||'城市')+'的辖区扩展至 '+info.city_tiles+' 格';
  }
  if(info?.city_id&&info.changed?.length){
    const city=STATE.countries[row.country_id]?.cities?.find(c=>c.city_id===info.city_id);
    const changes=info.changed.map(t=>STATE.city_plan_tools?.[t.kind]?.label||'城区规划');
    return (city?.name||'城市')+'调整了'+[...new Set(changes)].join('、');
  }
  const text=stageText(row.text);
  if(row.kind!=='statement')return text;
  return text.replace(/^关注中的事态[：:].*?。\s*/,'')
    .replace(/^([A-Z])\s*·/,(_,id)=>(STATE.countries[id]?.name||id)+' · ');
}
function situationUpdate(item){
  const r=item.latest_response;
  if(!r)return '';
  const who=r.country_id?situationName(r.country_id):'';
  return `<span class="responseLine">${esc(who)} · ${r.kind==='statement'?'表态':r.kind==='action'?'行动':'进展'}　${esc(responseText(r))}</span>`;
}
function stageDeck(name){
  document.body.dataset.deck=name;
  const index=({nation:'civil',tech:'civil',city:'civil',diplo:'foreign',military:'foreign',ai:'options',system:'options'})[name];
  for(const b of document.querySelectorAll('[data-index]'))b.classList.toggle('on',b.dataset.index===index);
  if(index==='civil'||index==='foreign')stageRealm=selectedCountry;
}
function stageStart(){
  livingMovers=[];livingMoverKey='';livingPhase=0;livingLastTs=0;mapMotion.reset();
  closeStageMenu();
  stageRealm=null;
  stageDeck('world');
  realmOverview=false;
  if(!STATE.player_country)fitRealms();
  refreshStrategyUI();
  refreshDispatch();
}
function fitRealms(){
  const points=Object.values(STATE.countries).flatMap(c=>c.tiles||[]);
  if(!points.length)return showWholeMap();
  let l=Infinity,t=Infinity,r=-Infinity,b=-Infinity;
  for(const p of points){
    const x=cx(p),y=cy(p);
    l=Math.min(l,x);r=Math.max(r,x);t=Math.min(t,y);b=Math.max(b,y);
  }
  const w=mapPanel.clientWidth,h=mapPanel.clientHeight;
  realmOverview=true;
  zoom=Math.min(8*fitScale,(w-124)/(r-l+4),(h-135)/(b-t+4))/fitScale;
  zoom=Math.max(.05,zoom);
  panX=w/2-baseOffX-(l+r)*fitScale*zoom/2;
  panY=h/2-baseOffY-(t+b)*fitScale*zoom/2;
  render(true);
}
async function returnToWorld(){
  await openDeck('world');
  if(!STATE.player_country){
    stageRealm=null;selectedTile=null;selectedArmy=null;
    setSidePanel('left',false);setSidePanel('right',false);
  }
  fitRealms();refreshStrategyUI();
}
$('fitRealms').onclick=returnToWorld;
document.querySelector('#primaryRail [data-deck="world"]').onclick=returnToWorld;
function stageHeader(){
  if(!STATE)return;
  const world=!STATE.player_country&&(!STATE.countries[stageRealm]||activeDeck==='situations');
  document.body.classList.toggle('overview',world);
  if(!world)return;
  $('realmName').textContent='世界观战';
  $('realmHome').title='浏览所有文明';
  $('eraLine').textContent=STATE.era?.name||'文明纪元';
  const realms=Object.values(STATE.countries);
  const wars=new Set();
  for(const [id,c] of Object.entries(STATE.countries))
    for(const other of c.at_war_with||[])wars.add([id,other].sort().join('/'));
  const stats=[['civil','存续文明',realms.length],['situations','事态',situationItems().filter(i=>i.status==='active').length],
    ['foreign','交战国对',wars.size],['ranking','世界人口',fmtInt(realms.reduce((n,c)=>n+c.population,0))]];
  $('powerBar').innerHTML=stats.map(([key,label,value])=>`<button class="hud-stat" data-overview="${key}"><small>${label}</small><strong>${value}</strong></button>`).join('');
}
function nationalBrief(){
  const c=STATE.countries[selectedCountry];if(!c)return;
  const intent=c.strategic_intent;
  const node=c.research?.nodes?.find(n=>n.id===c.research.selected);
  const recent=[...STATE.recent_events].reverse().find(e=>e.type==='agent_decision'&&e.country_id===selectedCountry&&e.reason);
  const key=JSON.stringify([selectedCountry,c.personality,c.policy,node?.name,intent,recent?.sequence]);
  if($('nationalBrief').dataset.key===key)return;
  $('nationalBrief').dataset.key=key;
  $('nationalBrief').innerHTML=`<b>${esc(PERSONALITY_LABELS[c.personality]||'自主')} · ${esc(POLICY_LABELS[c.policy]||stageText(c.policy))}</b>
    <span>研究 · ${esc(node?.name||stageText(c.research_field)||'待定')}</span>
    <p>${esc(intent?INTENT_LABELS[intent.intent]||'战略调整中':PERSONALITY_DESC[c.personality]||'尚无战略记录')}</p>
    ${recent?`<details><summary>最近决策依据</summary>${esc(stageText(recent.reason))}</details>`:''}`;
}
function closeStageMenu(){
  $('stageMenu').hidden=true;
  for(const btn of document.querySelectorAll('[data-index]'))btn.setAttribute('aria-expanded','false');
}
function showIndex(key){
  const anchor=document.querySelector('[data-index="'+key+'"]');
  const open=anchor.getAttribute('aria-expanded')==='true';
  closeStageMenu();if(open)return;
  anchor.setAttribute('aria-expanded','true');
  const menu=$('stageMenu');
  for(const s of menu.children)s.hidden=s.id!==key;
  if(key==='civil'){
    $('realmChoices').innerHTML=livePolities().map(p=>`<button data-watch="${esc(p.id)}" class="${selectedCountry===p.id?'on':''}">${renderFlagSVG(countryFlag(p.id),24,16)} ${esc(p.name)} <small>${fmtInt(STATE.countries[p.id].population)} 人</small></button>`).join('');
  }
  menu.hidden=false;
  menu.style.left=Math.max(6,Math.min(innerWidth-menu.offsetWidth-6,anchor.getBoundingClientRect().left))+'px';
}
for(const btn of document.querySelectorAll('[data-index]'))btn.onclick=()=>showIndex(btn.dataset.index);
document.addEventListener('pointerdown',e=>{
  if(!e.target.closest('#stageMenu,[data-index]'))closeStageMenu();
});
$('realmHome').onclick=()=>document.body.classList.contains('overview')?showIndex('civil'):strategyOpenRealm();
$('powerBar').addEventListener('click',e=>{
  const k=e.target.closest('[data-overview]')?.dataset.overview;
  if(k==='civil')showIndex(k);
  if(k==='situations')openDeck(k,true);
  if(k==='foreign')relationAtlas();
  if(k==='ranking')strategyOpenRealm(k);
});
async function watchRealm(id){
  if(!STATE.countries[id])return;
  await openDeck('world');
  realmOverview=false;
  selectCountry(id);
  const center=STATE.countries[id].cities?.[0]?.center;
  if(center){
    zoom=Math.min(8,Math.max(zoom,10/fitScale));
    panX=mapPanel.clientWidth/2-baseOffX-cx(center)*fitScale*zoom;
    panY=mapPanel.clientHeight/2-baseOffY-cy(center)*fitScale*zoom;
  }
  await openDeck('nation',true);
}
$('stageMenu').onclick=async e=>{
  const btn=e.target.closest('button');if(!btn)return;
  closeStageMenu();
  const {deck,watch,jump}=btn.dataset;
  if(deck)await openDeck(deck,true);
  if(watch)await watchRealm(watch);
  if(jump==='diary'){await closeAllDecks();diaryCountry=selectedCountry;await openDiary();}
  else if(jump)await strategyOpenRealm(jump);
  if(btn.id==='relationsAtlas')relationAtlas();
};
function setStageSize(size){
  const safe=['90','100','115'].includes(size)?size:'100';
  $('stageScale').value=safe;
  document.documentElement.style.setProperty('--ui',Number(safe)/100);
  try{localStorage.setItem('eos-ui-scale',safe);}catch{}
}
try{setStageSize(localStorage.getItem('eos-ui-scale'));}catch{setStageSize('100');}
$('stageScale').onchange=e=>setStageSize(e.target.value);
$('sheetSizes').onclick=e=>{
  if(!e.target.dataset.size)return;
  $('situationDetail').dataset.size=e.target.dataset.size;
  $('situationDetailBody').scrollTop=0;
  if(!situationUI.preset)locateSituation();
};
function refreshDispatch(){
  const bar=$('dispatch'),events=STATE.recent_events||[];
  const key=JSON.stringify([STATE.current_save_id,STATE.day,events.at(-1)?.sequence]);
  if(bar.dataset.key===key)return;
  bar.dataset.key=key;
  const major=['country_seceded','war_declared','war_ended','peace_signed','city_captured','country_annexed','hazard_impact','era_advanced','city_founded','research_completed','outpost_founded'];
  const latest=[...events].reverse();
  const news=latest.find(e=>major.includes(e.type)&&formatEvent(e))||
    latest.find(e=>['construction_completed','trade_completed','construction_started'].includes(e.type));
  const row=news&&formatEvent(news);
  bar.hidden=!row;if(!row)return;
  const plain=document.createElement('template');plain.innerHTML=row[1];
  const line=stageText(plain.content.textContent.replace(' · 地图设施点已出现','')).replace(/\b[A-Z]\b/g,id=>STATE.countries[id]?.name||id);
  bar.textContent='世讯   ·   第 '+row[0]+' 月　'+line;
  bar.title=line+' · 查看动态';
}
$('dispatch').onclick=openNotifications;
$('mobileNews').onclick=openNotifications;

// A small atlas of original woodcut-like landscape vignettes.
function sceneArt(category,title){
  const theme=category+' '+title;
  const storm=/旱|灾|危机|crisis|瘟疫|洪|风暴/.test(theme);
  const war=/campaign|战|独立|冲突/.test(theme);
  const sea=/贸易|商|港|外交|海/.test(theme);
  const sky=storm?'#984833':war?'#683d46':sea?'#246777':'#3c6268';
  const palace='<path d="M208 82V50h14V34l9-10 9 10v23h8V41l12-13 12 13v15h9V37h8V24h4v13h7v45Z"/>';
  const boat='<path d="M205 60h100l-16 14h-66zM245 55V8l-32 47zm5-42 38 42h-38z"/>';
  const tree='<path d="M254 80l-5-36-28-18 26 11-6-28 12 24 21-16-17 24 34-6-33 14 6 31z"/>';
  const flags=[180,221,259,305].map((x,i)=>`<path transform="translate(${x} ${i%2*12})" d="M0 80V10h3l32 7-13 5 12 8-31-4v54Z"/>`).join('');
  return `<svg class="vignette" viewBox="0 0 420 88" aria-hidden="true" preserveAspectRatio="xMidYMid slice">
    <path fill="${sky}" d="M0 0h420v88H0z"/><circle cx="133" cy="47" r="32" fill="#efc480"/>
    <path fill="#c0a475" opacity=".72" d="M0 47l79-11-37 10h122l64 5-126 8L0 55zM186 20l74-5 87 5z"/>
    <path fill="#25404a" d="M0 33l37 19 32-17 72 31 52-24 79 22 62-39 44 19 42-25v69H0Z"/>
    <g fill="#122b35">${storm?tree:war?flags:sea?boat:palace}
    <path d="M0 55q110 0 145 17t168-5l107-18v39H0Z"/></g>
    <path fill="none" stroke="#d5af70" opacity=".62" d="M0 69l104 5 63 11M420 65l-89 8-45 12M128 19l6 2 6-4m15 11 7 2 7-4"/></svg>`;
}
function displayAtlas(html){
  $('atlasContent').innerHTML=html;
  if(!$('atlasDialog').open)$('atlasDialog').showModal();
  $('atlasDialog').scrollTop=0;
}
function relationAtlas(focus=selectedCountry){
  const realms=livePolities(),n=realms.length;
  const pos=realms.map((p,i)=>{
    const angle=2*Math.PI*i/n-Math.PI/2+(n>8?Math.PI/n:0);
    return [360+270*Math.cos(angle),215+166*Math.sin(angle)];
  });
  const edges=[],nodes=[],links=[];
  realms.forEach(({id,name},i)=>{
    const [x,y]=pos[i],c=STATE.countries[id];
    for(let j=i+1;j<n;j++){
      const other=realms[j].id,relation=c.diplomacy.relations[other]||0;
      const atWar=c.at_war_with.includes(other);
      const trade=c.diplomacy.active_pacts?.some(p=>p.status==='ACTIVE'&&p.pact==='TRADE'&&[p.sender,p.target].includes(other));
      const color=atWar?'#ef8768':trade?'#78d6b6':relation>0?'#82b4dd':relation<0?'#c99464':'#82929b';
      const active=id===focus||other===focus;
      edges.push(`<line x1="${x}" y1="${y}" x2="${pos[j][0]}" y2="${pos[j][1]}" stroke="${color}" stroke-width="${active?3:1}" opacity="${active?1:.26}" />`);
      if(active){
        const p=realms[id===focus?j:i];
        links.push(`<button data-node="${esc(p.id)}" style="border-left:4px solid ${color}">${esc(p.name)} · ${atWar?'交战':trade?'通商':'关系'} ${fmtNum(relation,0)}</button>`);
      }
    }
    nodes.push(`<g data-node="${esc(id)}" transform="translate(${x} ${y})"><rect x="-72" y="-18" width="144" height="36" rx="3" fill="#132632" stroke="${id===focus?'#ffe3a5':'#60747b'}"/><text fill="#eee7ce" text-anchor="middle" y="6" font-size="16">${esc(name.slice(0,8))}</text></g>`);
  });
  displayAtlas(`<h2>国际关系图</h2><p>${esc(STATE.date)} · ${esc(situationName(focus))}　红线交战，绿线通商。选择国家切换视角。</p>
    <svg viewBox="0 0 720 430">${edges.join('')+nodes.join('')}</svg>
    <div class="atlasLinks">${links.join('')}<button class="primary" data-realm="${esc(focus)}">观察该国 →</button></div>`);
}
$('atlasContent').onclick=e=>{
  const node=e.target.closest('[data-node]');
  if(node)relationAtlas(node.dataset.node);
  const btn=e.target.closest('[data-realm]');
  if(btn){$('atlasDialog').close();watchRealm(btn.dataset.realm);}
  if(e.target.dataset.page)frontHistory(+e.target.dataset.page);
};
async function getVolume(page){
  const r=await fetch('/api/chronicle?page='+page,{cache:'no-store'});
  const data=await r.json();
  if(!r.ok||!data.ok)throw Error('史册暂不可用');
  return data;
}
async function frontHistory(page=1){
  try{
    const data=await getVolume(page);
    if($('menuScreen').hidden)return;
    const records=data.records.map(({entry,fact})=>`<details><summary>${esc(entry.date_label)}　${esc(entry.title)}</summary>${sceneArt(fact.category,entry.title)}<p>${esc(stageText(entry.body))}</p></details>`).join('');
    displayAtlas(`<h2>当前世界 · 历史档案</h2>${records||'还没有事件入册。'}
      ${page>1?`<button data-page="${page-1}">上一页</button>`:''}
      ${page<data.pages?`<button data-page="${page+1}">下一页</button>`:''}`);
  }catch{displayAtlas('<p>史册暂不可用，请稍后重试。</p>');}
}
$('archiveStart').onclick=()=>frontHistory();
async function frontPage(){
  $('frontStory').hidden=true;
  try{
    const [world,volume]=await Promise.all([fetch('/api/world').then(r=>r.json()),getVolume(1)]);
    if($('menuScreen').hidden)return;
    const map=$('frontAtlas'),g=map.getContext('2d');
    map.width=1500;map.height=Math.round(1500*world.metadata.grid_height*.866/world.metadata.grid_width);
    const scale=map.width/(Math.sqrt(3)*world.metadata.grid_width);
    g.scale(scale,scale);
    for(const tile of world.tiles){
      if(!tile[2])continue;
      hexPath(cx(tile),cy(tile),1,g);
      g.fillStyle=tile[5]?'#438c96':satelliteLandColor(tile);g.fill();
    }
    for(const p of world.polities){
      const point=[p.capital.col,p.capital.row];
      g.beginPath();g.arc(cx(point),cy(point),2,0,Math.PI*2);
      g.fillStyle='#ffdb8a';g.fill();g.strokeStyle='#182d35';g.lineWidth=.5;g.stroke();
    }
    const record=volume.records[Math.floor(Math.random()*volume.records.length)];
    if(!record)return;
    const {entry,fact}=record;
    $('frontStory').innerHTML=`<small>世界编年史　 /　${esc(entry.date_label)}</small><h2>${esc(entry.title)}</h2>${sceneArt(fact.category,entry.title)}<p>${esc(stageText(entry.body))}</p><button>翻阅档案　→</button>`;
    $('frontStory').querySelector('button').onclick=()=>frontHistory();
    $('frontStory').hidden=false;
  }catch{/* The load and new-world buttons stay usable without a preview. */}
}
