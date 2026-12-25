/* Upcoming-gameweek sandbox. No changes are sent to FPL or recommendation APIs. */
(function(root){
'use strict';
const formations=[[3,4,3],[3,5,2],[4,3,3],[4,4,2],[4,5,1],[5,3,2],[5,4,1]];
const positions={1:'Goalkeeper',2:'Defender',3:'Midfielder',4:'Forward'};
const known=x=>typeof x==='number'&&Number.isFinite(x);
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const clone=x=>JSON.parse(JSON.stringify(x));
function catalogue(data){return new Map(data.players.map(p=>[p.id,p]));}
function squadError(ids,players){
 if(ids.length!==15||new Set(ids).size!==15||ids.some(id=>!players.has(id)))return 'Choose 15 different players.';
 const counts=[0,0,0,0,0],clubs={};
 for(const id of ids){const p=players.get(id);counts[p.position]++;clubs[p.team]=(clubs[p.team]||0)+1;}
 if(counts.slice(1).join(',')!=='2,5,5,3')return 'Your squad needs 2 goalkeepers, 5 defenders, 5 midfielders and 3 forwards.';
 if(Object.values(clubs).some(n=>n>3))return 'You can have no more than three players from one club.';
 return '';
}
function lineupError(ids,line,players){
 if(!line||line.xi.length!==11||new Set(line.xi).size!==11||line.xi.some(id=>!ids.includes(id)))return 'Choose 11 different starters from your squad.';
 const counts=[0,0,0,0,0];line.xi.forEach(id=>counts[players.get(id).position]++);
 if(counts[1]!==1||!formations.some(f=>f.every((n,i)=>n===counts[i+2])))return 'Choose a legal formation: one goalkeeper, at least three defenders and at least one forward.';
 if(!line.xi.includes(line.captain)||!line.xi.includes(line.vice)||line.captain===line.vice)return 'Captain and vice-captain must be different players in your starting eleven.';
 return '';
}
function availability(p){return !['i','s','u'].includes(p.status)&&p.chance!==0;}
function autoLineup(ids,players){
 // Prefer players who are not flagged out; fall back only when a legal XI is impossible.
 const select=(fitOnly)=>{
  let best=null;
  for(const formation of formations){
   const xi=[];
   for(const [pos,count] of [[1,1],[2,formation[0]],[3,formation[1]],[4,formation[2]]]){
    const options=ids.filter(id=>players.get(id)?.position===pos&&(!fitOnly||availability(players.get(id))))
      .sort((a,b)=>Number(known(players.get(b).points))-Number(known(players.get(a).points)) || (players.get(b).points??0)-(players.get(a).points??0)||a-b);
    if(options.length<count)break;
    xi.push(...options.slice(0,count));
   }
   if(xi.length!==11)continue;
   const captains=xi.filter(id=>players.get(id).position!==1).sort((a,b)=>Number(known(players.get(b).points))-Number(known(players.get(a).points)) || (players.get(b).points??0)-(players.get(a).points??0)||a-b);
   const missing=xi.filter(id=>!known(players.get(id).points)).length;
   const total=xi.reduce((sum,id)=>sum+(players.get(id).points??0),0)+(players.get(captains[0]).points??0);
   if(!best||missing<best.missing||(missing===best.missing&&total>best.total))best={xi,captain:captains[0],vice:captains[1],missing,total};
  }
  return best;
 };
 const best=select(true)||select(false);
 return best?{xi:best.xi,captain:best.captain,vice:best.vice}:null;
}
function scoutLineup(data){
 return clone(data.scout_lineup||{xi:[],captain:null,vice:null});
}
function publishedLineup(data){
 // Never silently optimise a missing published baseline.
 return clone(data.current_lineup||{xi:[],captain:null,vice:null});
}
function evaluate(data,ids,settings,line){
 const players=catalogue(data),structural=squadError(ids,players),original=new Set(data.current_ids),final=new Set(ids);
 const sold=data.current_ids.filter(id=>!final.has(id)),bought=ids.filter(id=>!original.has(id));
 const pricesKnown=known(settings.bank)&&sold.every(id=>known(settings.sales[id]))&&bought.every(id=>known(players.get(id)?.price));
 const bank=pricesKnown?settings.bank+sold.reduce((n,id)=>n+settings.sales[id],0)-bought.reduce((n,id)=>n+players.get(id).price,0):null;
 const hits=Math.max(0,bought.length-settings.fts)*4;
 const lineup=line||autoLineup(ids,players),lineError=structural?'':lineupError(ids,lineup,players);
 const missing=lineup?lineup.xi.filter(id=>!known(players.get(id)?.points)):[];
 const error=structural||lineError||(!pricesKnown?'Confirm your bank and selling prices.':bank<0?'This squad is over budget.':'');
 const xi=!structural&&!lineError&&!missing.length?lineup.xi.reduce((n,id)=>n+players.get(id).points,0):null;
 const captain=xi!==null?players.get(lineup.captain).points:null;
 const total=!error&&xi!==null?xi+captain-hits:null;
 const warnings=lineup?lineup.xi.filter(id=>!availability(players.get(id))||players.get(id).status==='d'||(known(players.get(id).chance)&&players.get(id).chance<100)).map(id=>players.get(id).name):[];
 return {ids,lineup,bank,hits,sold,bought,xi,captain,total,error,missing,warnings};
}
function transfer(data,ids,outId,inId,settings){
 const players=catalogue(data);
 if(!ids.includes(outId)||!players.has(inId))throw Error('Choose a player to sell and a replacement.');
 if(ids.includes(inId))throw Error('That player is already in this squad.');
 if(players.get(outId).position!==players.get(inId).position)throw Error('Choose a replacement in the same position.');
 if(!known(players.get(inId).price)||players.get(inId).status==='u')throw Error('That player is not available to buy.');
 const next=ids.map(id=>id===outId?inId:id),check=evaluate(data,next,settings);
 if(check.error)throw Error(check.error);
 return next;
}
function lineupAfterTransfer(line,outId,inId){
 if(!line)return line;
 const next=clone(line);
 next.xi=next.xi.map(id=>id===outId?inId:id);
 if(next.captain===outId)next.captain=inId;
 if(next.vice===outId)next.vice=inId;
 return next;
}
let state=null,host=null,deadlineTimer=null;
const money=n=>known(n)?'£'+(n/10).toFixed(1)+'m':'Unknown';
const points=n=>known(n)?n.toFixed(1):'Unavailable';
function expired(){return state&&Number.isFinite(Date.parse(state.data.deadline))&&Date.now()>=Date.parse(state.data.deadline);}
function init(data){
 state={data,ids:[...data.current_ids],base:'current',settings:{bank:data.bank,fts:data.free_transfers,sales:{...data.selling_prices}},line:publishedLineup(data),undo:[],message:'',out:data.current_ids[0],search:'',budgetOpen:false,lineupOpen:false,selected:null,incoming:null,pitchError:''};
}
function canKeepPlan(data){
 if(!state||String(state.data.entry_id)!==String(data.entry_id)||state.data.gw!==data.gw||state.data.source_gw!==data.source_gw)return false;
 const sameSquad=(a,b)=>a.length===b.length&&a.every(id=>b.includes(id));
 if(!sameSquad(state.data.current_ids,data.current_ids))return false;
 const players=catalogue(data),oldPlayers=catalogue(state.data);
 return [state.ids,...state.undo.map(item=>item.ids)].every(ids=>ids.every(id=>players.has(id)&&players.get(id).position===oldPlayers.get(id)?.position));
}
function mount(element,data){
 if(element===host&&state?.data===data&&element?.querySelector('.compare-panel'))return;
 host=element;if(!host)return;
 if(!data||!data.available){host.innerHTML=`<section class="compare-panel"><h3>Compare your options</h3><p>${esc(data?.reason||'Refresh League after updating the app to load the points comparison.')}</p></section>`;return;}
 if(!state)init(data);
 else if(state.data!==data){
  if(canKeepPlan(data)){
   state.data=data;state.selected=null;state.incoming=null;state.pitchError='';
   state.message='Data refreshed. Your trial lineup, captain choices and budget settings have been kept.';
  }else{
   init(data);state.message='A new team, gameweek or published squad was loaded. Your trial plan has been reset.';
  }
 }
 render();
 if(deadlineTimer!==null)clearInterval(deadlineTimer);
 let wasExpired=expired();
 deadlineTimer=setInterval(()=>{if(host?.isConnected&&expired()!==wasExpired){wasExpired=expired();render();}},30000);
}
function checkpoint(){state.undo.push({ids:[...state.ids],line:clone(state.line),base:state.base});if(state.undo.length>30)state.undo.shift();}
function act(action,area='form'){
 const focused=typeof document!=='undefined'?document.activeElement?.id:null;
 try{if(expired())throw Error('The deadline has passed. Refresh League for the next gameweek.');action();state.message='';state.pitchError='';}
 catch(e){if(area==='pitch'){state.pitchError=e.message;state.message='';}else{state.message=e.message;state.pitchError='';}}
 render();
 if(focused)control(focused)?.focus({preventScroll:true});
}
function summaryCard(title,result,baseline,isOwn){
 const difference=known(result.total)&&known(baseline.total)?result.total-baseline.total:null;
 const warning=result.error||(result.missing.length?`${result.missing.length} starter estimate${result.missing.length===1?' is':'s are'} missing.`:'');
 const players=catalogue(state.data);
 return `<article class="compare-result${isOwn?' compare-yours':''}"><h4>${title}</h4><p class="compare-points">${points(result.total)}${known(result.total)?'<span> estimated points</span>':''}</p>
 <p class="compare-delta">${difference===null?'Difference unavailable':Math.abs(difference)<.0001?'Same as no changes':`${difference>0?'+':''}${difference.toFixed(1)} vs no changes`}</p>
 <p>${result.bought.length} transfer${result.bought.length===1?'':'s'} · ${result.hits?`−${result.hits} points in hits`:'No points hit'}</p>
 <p class="scout-note">Starting eleven: ${points(result.xi)} · Captain extra: ${points(result.captain)}<br/>Money left: ${money(result.bank)} (estimated)</p>
 ${result.lineup?`<p class="scout-note">Captain: ${esc(players.get(result.lineup.captain)?.name)} · Vice: ${esc(players.get(result.lineup.vice)?.name)}</p>`:''}
 ${warning?`<p class="compare-warning">${esc(warning)}</p>`:''}
 ${result.warnings.length?`<p class="compare-warning">Check availability: ${result.warnings.map(esc).join(', ')}.</p>`:''}
 <details><summary>View starting eleven</summary><p class="scout-note">${(result.lineup?.xi||[]).map(id=>esc(players.get(id).name)).join(' · ')}</p></details></article>`;
}
function render(){
 if(!host||!state)return;
 const d=state.data,players=catalogue(d),baseline=evaluate(d,d.current_ids,state.settings,publishedLineup(d)),scout=evaluate(d,d.scout_ids,state.settings,scoutLineup(d)),own=evaluate(d,state.ids,state.settings,state.line);
 if(!state.line&&own.lineup)state.line=clone(own.lineup);
 const e=esc,option=(id,selected)=>`<option value="${id}" ${id===selected?'selected':''}>${e(players.get(id).name)} · ${e(players.get(id).club)} · ${positions[players.get(id).position]}</option>`;
 if(!state.ids.includes(state.out))state.out=state.ids[0];
 if(!state.ids.includes(state.selected))state.selected=null;
 const closed=expired();
 const netMoves=own.sold.map((id,index)=>{const position=players.get(id).position;const sameSold=own.sold.filter(x=>players.get(x).position===position);const sameBought=own.bought.filter(x=>players.get(x).position===position);return {out:id,in:sameBought[sameSold.indexOf(id)]};});
 host.innerHTML=`<section class="compare-panel" aria-labelledby="compareHeading"><div class="compare-heading"><h3 id="compareHeading">Compare your options · GW${d.gw}</h3><span class="scout-note">Upcoming gameweek only</span></div>
 <p class="scout-note">Based on your GW${d.source_gw} published squad. Private transfers or lineup changes in FPL are not visible here. This is a preview; it does not make transfers.</p>
 <p class="scout-note">No changes keeps your last published starting eleven, captain and vice-captain. Your plan starts with those choices when you select My published squad. Scout IQ plan uses the actual upcoming Scout IQ starting eleven, captain and vice-captain. If you have changed your lineup in FPL since the last deadline, set those choices in Your plan below.</p>
 ${!d.current_lineup?'<p class="compare-warning">Published lineup unavailable. Refresh League after deploying the backend update; the no-changes estimate is unavailable until then.</p>':''}
 ${closed?'<p class="compare-warning" role="status">The deadline has passed. These are the saved estimates; refresh League for the next gameweek.</p>':''}
 <div class="compare-results">${summaryCard('No changes',baseline,baseline,false)}${summaryCard('Scout IQ plan',scout,baseline,false)}${summaryCard('Your plan',own,baseline,true)}</div>
 <p class="scout-note">Estimates use FPL’s upcoming-gameweek points. Captain counts twice; bench points, automatic substitutions, vice-captain fallback and chips are not included. Missing estimates are shown as unavailable, never replaced by Scout ratings.</p>
 <fieldset class="compare-editor" ${closed?'disabled':''}><legend>Your plan</legend>
 <p id="compareStatus" class="compare-warning" role="status" aria-live="polite">${e(state.message)}</p>
 <div class="compare-controls"><label>Start from<select id="compareBase"><option value="current" ${state.base==='current'?'selected':''}>My published squad</option><option value="scout" ${state.base==='scout'?'selected':''}>Scout IQ plan</option></select></label>
 <button type="button" id="compareReset">Reset this plan</button><button type="button" id="compareUndo" ${state.undo.length?'':'disabled'}>Undo plan change</button></div>
 <p class="scout-note">Changing the starting point resets your trial changes. Moves inherited from Scout count towards your total transfers and any hits. Refreshing data for the same team, upcoming gameweek and published squad keeps your trial choices and budget settings. A new team, gameweek or published squad starts a fresh plan. Reloading or closing this page clears the trial.</p>
 <details id="compareBudget" ${state.budgetOpen?'open':''}><summary>Check bank, free transfers and selling prices</summary><p class="scout-note">These settings apply to all three comparisons. Bank and free transfers start from public data. Selling prices start at current market prices and may overstate what you receive. Enter the amounts shown in FPL for an accurate budget check. No chip is assumed.</p>
 <div class="compare-controls"><label>Money in bank (£m)<input id="compareBank" type="number" min="0" max="100" step="0.1" value="${known(state.settings.bank)?(state.settings.bank/10).toFixed(1):''}"></label>
 <label>Free transfers<select id="compareFts">${[0,1,2,3,4,5].map(n=>`<option value="${n}" ${n===state.settings.fts?'selected':''}>${n}</option>`).join('')}</select></label></div>
 <div class="compare-prices">${d.current_ids.map(id=>`<label>${e(players.get(id).name)} selling price (£m)<input data-sale="${id}" type="number" min="0" max="${known(players.get(id).price)?players.get(id).price/10:100}" step="0.1" value="${known(state.settings.sales[id])?(state.settings.sales[id]/10).toFixed(1):''}"></label>`).join('')}</div></details>
 <div class="compare-transfer"><label>Player to sell<select id="compareOut">${state.ids.map(id=>option(id,state.out)).join('')}</select></label>
 <label>Search replacements<input id="compareSearch" type="search" placeholder="Player or club" value="${e(state.search)}" autocomplete="off"></label>
 <div class="compare-search-results"><p id="compareMatchCount" class="scout-note" role="status" aria-live="polite"></p><div id="compareMatches" class="compare-match-list" role="group" aria-label="Replacement search results"></div></div>
 <button type="button" id="compareAdd">Try transfer</button><span id="compareChosen" class="scout-note"></span></div>
 <p id="compareReplacementHelp" class="scout-note">Choose a player to sell first. Matching replacements appear above; tap one, then Try transfer. Only the same position is shown. Prices and squad rules are checked before the move is applied.</p>
 <div class="compare-moves"><h4>Your transfers</h4>${own.bought.length?`<ul>${netMoves.map(move=>`<li>${e(players.get(move.out).name)} → ${e(players.get(move.in)?.name)}</li>`).join('')}</ul>`:'<p>No transfers selected.</p>'}</div>
 <details id="compareLineup" ${state.lineupOpen?'open':''}><summary>Choose your starters and captain</summary>
 <p class="scout-note">Tap a player on the pitch, then a substitute to swap them. You can also start with a substitute. Tap a starter to make them captain or vice-captain. Transfers keep your lineup and captain choices. A replacement takes the sold player’s starting or bench place and inherits their captain role, if any. Use Auto-pick lineup and captains only when you want all selections recalculated.</p>
 <div class="compare-controls"><button type="button" id="compareAuto">Auto-pick lineup and captains</button><strong>${own.lineup?[2,3,4].map(pos=>own.lineup.xi.filter(id=>players.get(id).position===pos).length).join('–'):''}</strong></div>
 ${pitchMarkup(own.lineup,players)}
 </details>
 </fieldset></section>`;
 bind();filterReplacements();
}
function control(id){return host.querySelector('#'+id);}
function filterReplacements(){
 if(!state||!host)return;
 const normalise=x=>String(x||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLocaleLowerCase('en').replace(/[-.'’]/g,' ');
 const players=catalogue(state.data),out=players.get(state.out),position=out?.position,tokens=normalise(state.search).trim().split(/\s+/).filter(Boolean);
 const options=state.data.players.filter(p=>p.position===position&&!state.ids.includes(p.id)&&p.status!=='u'&&known(p.price)&&tokens.every(t=>normalise(p.name+' '+(p.full_name||'')+' '+p.club+' '+(p.club_name||'')).includes(t)))
  .sort((a,b)=>a.name.localeCompare(b.name,'en',{sensitivity:'base'})||a.id-b.id);
 if(!options.some(p=>p.id===state.incoming))state.incoming=null;
 control('compareMatchCount').textContent=options.length?`${options.length} ${positions[position]?.toLowerCase()} replacement${options.length===1?'':'s'} for ${out.name}. Tap a result to select it.`:`No ${positions[position]?.toLowerCase()} replacements match. Try another name, or change the player you are selling.`;
 control('compareMatches').innerHTML=options.map(p=>`<button type="button" class="compare-match" data-replacement="${p.id}" aria-pressed="${p.id===state.incoming}"><span class="compare-player-identity">${Number.isInteger(p.club_code)&&p.club_code>0?`<img class="compare-club-badge" src="https://resources.premierleague.com/premierleague/badges/t${p.club_code}.svg" alt="" loading="lazy" width="28" height="28">`:''}<span class="compare-player-text"><strong>${esc(p.name)}</strong><small>${esc(p.club_name||p.club)}${availability(p)?'':' · Flagged out'}</small></span></span><span>${money(p.price)} · ${known(p.points)?p.points.toFixed(1)+' pts':'No estimate'}</span></button>`).join('');
 host.querySelectorAll('.compare-club-badge').forEach(img=>{img.onerror=()=>{img.hidden=true;};});
 host.querySelectorAll('[data-replacement]').forEach(button=>button.onclick=()=>{
   if(expired())return;
   state.incoming=Number(button.dataset.replacement);
   host.querySelectorAll('[data-replacement]').forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.replacement)===state.incoming)));
   control('compareChosen').textContent='Selected: '+players.get(state.incoming).name;
   control('compareAdd').disabled=false;
 });
 control('compareChosen').textContent=state.incoming?'Selected: '+players.get(state.incoming).name:'';
 control('compareAdd').disabled=!state.incoming||expired();
}
function pitchMarkup(line,players){
 if(!line)return '<p class="compare-warning">A complete lineup is unavailable. Try resetting this plan.</p>';
 const button=(id)=>{const p=players.get(id),role=line.captain===id?'C':line.vice===id?'VC':'',starter=line.xi.includes(id);
 return `<button type="button" id="comparePlayer${id}" class="compare-player ${p.position===1?'compare-keeper':''}" data-pitch-player="${id}" aria-pressed="${state.selected===id}" aria-label="${esc(p.name)}, ${positions[p.position]}, ${starter?'starter':'substitute'}${role?', '+(role==='C'?'captain':'vice-captain'):''}" title="${esc(p.name)} · ${esc(p.club_name||p.club)}">
 ${role?`<span class="compare-player-badge">${role}</span>`:''}<span class="compare-player-position">${({1:'GK',2:'DEF',3:'MID',4:'FWD'})[p.position]}</span><strong class="compare-player-name">${esc(p.name)}</strong><small>${known(p.points)?p.points.toFixed(1)+' pts':'No estimate'}</small></button>`;};
 const rows=[1,2,3,4].map(pos=>{const ids=line.xi.filter(id=>players.get(id).position===pos);return `<div class="compare-pitch-row" style="--players:${ids.length}" role="group" aria-label="${positions[pos]} row">${ids.map(button).join('')}</div>`;}).join('');
 const bench=state.ids.filter(id=>!line.xi.includes(id)).sort((a,b)=>Number(players.get(b).position===1)-Number(players.get(a).position===1));
 const chosen=players.get(state.selected),isStarter=chosen&&line.xi.includes(chosen.id);
 return `<p id="comparePitchStatus" class="compare-warning" role="status" aria-live="polite">${esc(state.pitchError)}</p>
 ${chosen?`<div class="compare-player-actions"><div class="compare-selected-heading"><strong>${esc(chosen.name)}</strong><button type="button" id="compareClearPlayer" class="h2h-close" aria-label="Close player actions">✕ Close</button></div><p class="scout-note">${isStarter?'Tap a substitute to swap, or choose a captain role below.':'Tap a starter to swap this player onto the pitch.'}</p><div class="compare-controls"><button type="button" id="compareMakeCaptain" ${!isStarter?'disabled':''}>Make captain</button><button type="button" id="compareMakeVice" ${!isStarter?'disabled':''}>Make vice-captain</button></div></div>`:'<div class="compare-player-actions"><div class="compare-selected-heading"><strong>Select a player</strong></div><p class="scout-note">Tap a player to choose their captain role or swap them between the pitch and substitutes.</p><div class="compare-controls"><button type="button" disabled>Make captain</button><button type="button" disabled>Make vice-captain</button></div></div>'}
 <div class="compare-pitch" aria-label="Your starting eleven">${rows}</div><div class="compare-bench"><h5>Substitutes · points not included</h5><div class="compare-pitch-row" style="--players:${bench.length}" role="group" aria-label="Substitutes">${bench.map(button).join('')}</div></div>`;
}
function selectPitchPlayer(id){
 act(()=>{
  if(!state.ids.includes(id)||!state.line)throw Error('Choose a player from this squad.');
  const previous=state.selected,line=state.line;
  if(previous===id){state.selected=null;return;}
  if(previous!==null&&state.ids.includes(previous)&&line.xi.includes(previous)!==line.xi.includes(id)){
   const out=line.xi.includes(previous)?previous:id,incoming=out===previous?id:previous,next=clone(line);
   next.xi=next.xi.map(pid=>pid===out?incoming:pid);
   if(next.captain===out)next.captain=incoming;if(next.vice===out)next.vice=incoming;
   const error=lineupError(state.ids,next,catalogue(state.data));if(error)throw Error(error);
   checkpoint();state.line=next;state.selected=incoming;
  }else state.selected=id;
 },'pitch');
}
function setPitchCaptain(key){
 act(()=>{
  const id=state.selected,other=key==='captain'?'vice':'captain';
  if(!state.line?.xi.includes(id))throw Error('Choose a player on the pitch first.');
  if(state.line[key]===id)return;
  checkpoint();if(state.line[other]===id)state.line[other]=state.line[key];state.line[key]=id;
 },'pitch');
}
function bind(){
 control('compareBase').onchange=e=>act(()=>{if(state.base===e.target.value)return;checkpoint();state.base=e.target.value;state.ids=[...(state.base==='scout'?state.data.scout_ids:state.data.current_ids)];state.line=state.base==='current'?publishedLineup(state.data):scoutLineup(state.data);state.search='';state.selected=null;state.incoming=null;});
 control('compareReset').onclick=()=>act(()=>{checkpoint();state.ids=[...(state.base==='scout'?state.data.scout_ids:state.data.current_ids)];state.line=state.base==='current'?publishedLineup(state.data):scoutLineup(state.data);state.search='';state.selected=null;state.incoming=null;});
 control('compareUndo').onclick=()=>act(()=>{const previous=state.undo.pop();if(previous){Object.assign(state,previous);state.selected=null;state.incoming=null;state.search='';}});
 control('compareBudget').ontoggle=e=>{state.budgetOpen=e.target.open;};
 control('compareLineup').ontoggle=e=>{state.lineupOpen=e.target.open;};
 const amount=(value,max=1000)=>{if(value.trim()==='')throw Error('Enter a money amount.');const n=Number(value)*10;if(!Number.isFinite(n)||n<0||n>max||Math.abs(n-Math.round(n))>.00001)throw Error('Enter a valid amount in £0.1m steps.');return Math.round(n);};
 control('compareBank').onchange=e=>act(()=>{state.settings.bank=amount(e.target.value);});
 control('compareFts').onchange=e=>act(()=>{const n=Number(e.target.value);if(!Number.isInteger(n)||n<0||n>5)throw Error('Choose zero to five free transfers.');state.settings.fts=n;});
 host.querySelectorAll('[data-sale]').forEach(input=>input.onchange=e=>act(()=>{const id=Number(e.target.dataset.sale),max=catalogue(state.data).get(id).price;state.settings.sales[id]=amount(e.target.value,known(max)?max:1000);}));
 control('compareOut').onchange=e=>{state.out=Number(e.target.value);state.incoming=null;filterReplacements();};
 control('compareSearch').oninput=e=>{state.search=e.target.value;filterReplacements();};
 control('compareAdd').onclick=()=>{const incoming=state.incoming;act(()=>{const next=transfer(state.data,state.ids,state.out,incoming,state.settings);const nextLine=lineupAfterTransfer(state.line,state.out,incoming);checkpoint();state.ids=next;state.line=nextLine;state.search='';state.selected=null;state.incoming=null;state.out=incoming;});};
 control('compareAuto').onclick=()=>act(()=>{const next=autoLineup(state.ids,catalogue(state.data));if(!next)throw Error('A legal lineup could not be selected. Your choices have been kept.');checkpoint();state.line=next;state.selected=null;},'pitch');
 host.querySelectorAll('[data-pitch-player]').forEach(button=>button.onclick=()=>selectPitchPlayer(Number(button.dataset.pitchPlayer)));
 if(control('compareClearPlayer'))control('compareClearPlayer').onclick=()=>act(()=>{state.selected=null;},'pitch');
 if(control('compareMakeCaptain'))control('compareMakeCaptain').onclick=()=>setPitchCaptain('captain');
 if(control('compareMakeVice'))control('compareMakeVice').onclick=()=>setPitchCaptain('vice');

}
root.ScoutCompare={mount, evaluate, transfer, autoLineup, squadError, lineupError, lineupAfterTransfer};
if(typeof module!=='undefined'&&module.exports)module.exports=root.ScoutCompare;
})(typeof window!=='undefined'?window:globalThis);
