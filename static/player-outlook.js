/* Read-only charts: deliberately independent of ScoutCompare and recommendation state. */
(() => {
  'use strict';
  let root, players=[], chosen=[], results=[], request=0, ready=false;
  const colors=['#35c4f5','#ffcc66','#da9cff'];
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const norm=s=>String(s).normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();
  const value=n=>n==null?'Unavailable':Number(n).toFixed(1);
  const fixtures=r=>r.fixtures?.length?r.fixtures.map(f=>`${f.opponent} (${f.venue})${f.fdr!=null?' · FDR '+f.fdr:''}`).join(' + '):'No fixture recorded';
  async function get(url){const r=await fetch(url);if(!r.ok)throw Error('Unable to load data. Please retry.');return r.json();}
  function badge(p){return p.club_code?`<img alt="" width="24" height="24" src="https://resources.premierleague.com/premierleague/badges/t${Number(p.club_code)}.png">`:'';}
  function search(){
    const query=norm(root.querySelector('input').value.trim());
    const found=players.filter(p=>!chosen.includes(p.id)&&norm(`${p.name} ${p.full_name} ${p.club}`).includes(query)).slice(0,24);
    root.querySelector('.outlook-results').innerHTML=found.map(p=>`<button type="button" data-add="${p.id}" ${chosen.length>=3?'disabled':''}>${badge(p)}<span><strong>${esc(p.name)}</strong><br>${esc(p.club)}</span><span>${p.price==null?'': '£'+(p.price/10).toFixed(1)+'m'}</span></button>`).join('')||'<p>No matching players.</p>';
  }
  function selection(){
    root.querySelector('.outlook-selected').innerHTML=chosen.map((id,i)=>{const p=players.find(p=>p.id===id);return `<button type="button" data-remove="${id}" style="border-color:${colors[i]}">${esc(p.name)} ×<span class="outlook-sr"> Remove</span></button>`;}).join('');search();
  }
  function chart(){
    const series=results.filter(r=>!r.error), weeks=[...new Set(series.flatMap(r=>[...r.history,...r.forecast].map(x=>x.gw)))].sort((a,b)=>a-b);
    if(!weeks.length)return '';
    const nums=series.flatMap(r=>[...r.history.flatMap(x=>[x.points,x.trend]),...r.forecast.map(x=>x.points)]).filter(n=>n!=null);
    const lo=Math.min(0,...nums),hi=Math.max(5,...nums)+1,W=960,H=340,left=70,right=940,top=20,bottom=265;
    const x=gw=>left+(weeks.indexOf(gw)+.5)*(right-left)/weeks.length,y=n=>bottom-(n-lo)/(hi-lo)*(bottom-top);
    let svg=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Horizontal axis: Gameweek. Vertical axis: FPL points. Actual points, rolling three-gameweek trend and experimental future points. Full values are in the tables below.">`;
    for(let i=0;i<=4;i++){const n=lo+(hi-lo)*i/4;svg+=`<line x1="${left}" y1="${y(n)}" x2="${right}" y2="${y(n)}" stroke="#374151"/><text x="58" text-anchor="end" y="${y(n)+4}" fill="currentColor">${n.toFixed(1)}</text>`;}
    svg+=`<text x="${(left+right)/2}" y="325" text-anchor="middle" fill="currentColor" font-size="14">Gameweek</text><text transform="translate(18 ${(top+bottom)/2}) rotate(-90)" text-anchor="middle" fill="currentColor" font-size="14">FPL points</text>`;
    const first=series.flatMap(r=>r.forecast.map(v=>v.gw)).sort((a,b)=>a-b)[0];
    if(first!=null)svg+=`<line x1="${x(first)-(right-left)/weeks.length/2}" x2="${x(first)-(right-left)/weeks.length/2}" y1="10" y2="${bottom}" stroke="#aaa" stroke-dasharray="4 4"/>`;
    weeks.forEach(gw=>svg+=`<text x="${x(gw)}" y="290" text-anchor="middle" fill="currentColor" font-size="12">GW${gw}</text>`);
    series.forEach(r=>{
      const i=chosen.indexOf(r.id),color=colors[i],name=players.find(p=>p.id===r.id)?.name;
      r.history.forEach(v=>{if(v.points!=null)svg+=`<rect x="${x(v.gw)+(i-1)*10-4}" y="${Math.min(y(v.points),y(0))}" width="8" height="${Math.max(1,Math.abs(y(0)-y(v.points)))}" fill="${color}" opacity=".45"><title>${esc(name)} GW${v.gw}: ${v.points} points</title></rect>`;});
      for(const [rows,key,dash] of [[r.history,'trend',''],[r.forecast,'points','5 4']]){
        let path='';let connect=false;
        rows.forEach(v=>{if(v[key]==null){connect=false;return;}path+=`${connect?'L':'M'}${x(v.gw)},${y(v[key])} `;connect=true;});
        svg+=`<path d="${path}" fill="none" stroke="${color}" stroke-width="2.5" stroke-dasharray="${dash}"/>`;
        rows.forEach(v=>{if(v[key]!=null)svg+=`<circle cx="${x(v.gw)}" cy="${y(v[key])}" r="3" fill="${color}"><title>${esc(name)} GW${v.gw}: ${value(v[key])}</title></circle>`;});
      }
    });return `<div class="outlook-scroll">${svg}</svg></div>`;
  }
  function render(){
    root.querySelector('.outlook-chart').innerHTML=chart()+results.map(r=>{
      const p=players.find(p=>p.id===r.id),i=chosen.indexOf(r.id);
      if(r.error)return `<p>${esc(p.name)}: ${esc(r.error)}</p>`;
      return `<details class="outlook-data"><summary style="color:${colors[i]}">${esc(p.name)} · ${esc(p.club)} · Current FPL form: ${value(p.form)}</summary><p>${esc(r.availability)} ${r.limited_data?'Insufficient recent playing history for a forecast.':''}</p><div class="outlook-scroll"><table><caption>${esc(p.name)}: points and fixtures</caption><thead><tr><th>GW</th><th>Fixtures</th><th>Actual points</th><th>Minutes</th><th>3-GW average</th><th>Forecast points</th></tr></thead><tbody>${r.history.map(v=>`<tr><td>${v.gw}</td><td>${esc(fixtures(v))}</td><td>${value(v.points)}</td><td>${v.minutes??'Unavailable'}</td><td>${value(v.trend)}</td><td>—</td></tr>`).join('')}${r.forecast.map(v=>`<tr><td>${v.gw}</td><td>${esc(fixtures(v))}</td><td>—</td><td>—</td><td>—</td><td>${value(v.points)}</td></tr>`).join('')}</tbody></table></div></details>`;
    }).join('');
  }
  async function refresh(){
    const token=++request;results=[];render();
    const status=root.querySelector('.outlook-status');
    if(!chosen.length){status.textContent='Choose up to three players to compare.';return;}
    status.innerHTML=typeof loadingSpinner==='function'?loadingSpinner('Loading player outlook…'):'Loading player outlook…';
    try{const data=await get('/api/form/outlook?ids='+chosen.join(','));if(token!==request)return;results=data.players;render();status.textContent=results.some(r=>r.error)?'Some data could not load. Use Refresh to retry.':'';}
    catch(e){if(token===request)status.textContent=e.message;}
  }
  async function load(){
    const status=root.querySelector('.outlook-status');
    status.innerHTML=typeof loadingSpinner==='function'?loadingSpinner('Loading player search…'):'Loading player search…';
    try{players=(await get('/api/form/players')).players;ready=true;search();status.textContent='Choose up to three players to compare.';}catch(e){status.textContent=e.message;}
  }
  function mount(){
    if(root)return;
    root=document.getElementById('scoutFormView');
    root.innerHTML=`<h3>Form &amp; outlook</h3><p>Compare any players without changing your team or recommendations.</p><label for="outlookSearch">Find a player or club</label><input id="outlookSearch" type="search" placeholder="e.g. Gabriel, Hill or Elvedi" autocomplete="off"><div class="outlook-selected"></div><div class="outlook-results"></div><p class="outlook-status" role="status" aria-live="polite"></p><button type="button" data-refresh>Refresh</button><p class="scout-note">Bars: actual points · Solid lines: rolling 3-gameweek average · Dashed lines: experimental forecast for the next five gameweeks. Colours match the player names below.</p><p class="scout-note">The forecast blends season performance, recent returns, playing time and fixture difficulty. Current availability is assumed to continue; later weeks are provisional. It is separate from Scout IQ scoring. Official FPL form is shown separately; it is not the solid trend line.</p><div class="outlook-chart"></div>`;
    root.querySelector('input').addEventListener('input',search);
    root.addEventListener('click',e=>{
      const b=e.target.closest('button');if(!b)return;
      if(b.hasAttribute('data-add')){const id=Number(b.dataset.add);if(chosen.length<3&&!chosen.includes(id)){chosen.push(id);selection();refresh();}}
      if(b.hasAttribute('data-remove')){chosen=chosen.filter(id=>id!==Number(b.dataset.remove));selection();refresh();}
      if(b.hasAttribute('data-refresh'))ready?refresh():load();
    });load();
  }
  window.PlayerOutlook={mount};
})();
