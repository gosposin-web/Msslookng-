'use strict';
const paths={
 dashboard:`<rect x='3' y='3' width='7' height='7' rx='1.5'/><rect x='14' y='3' width='7' height='7' rx='1.5'/><rect x='3' y='14' width='7' height='7' rx='1.5'/><rect x='14' y='14' width='7' height='7' rx='1.5'/>`,
 chat:`<path d='M21 11.5a8.4 8.4 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.4 8.4 0 0 1-3.8-.9L3 21l1.9-5.7a8.4 8.4 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.4 8.4 0 0 1 3.8-.9h.5a8.5 8.5 0 0 1 8 8z'/><path d='M8 11h8'/>`,
 people:`<path d='M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8'/><circle cx='9' cy='7' r='4'/>`,
 jobs:`<rect x='5' y='5' width='14' height='16' rx='2'/><path d='M9 3h6v4H9zm0 8h6m-6 4h6m-6 3h3'/>`,
 account:`<circle cx='12' cy='8' r='4'/><path d='M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2'/>`,
 plus:`<path d='M12 5v14M5 12h14'/>`,
 cloud:`<path d='M20 16.5a4.5 4.5 0 0 0-1-8.9A7 7 0 0 0 5.1 8.8a4 4 0 0 0 .9 7.7h14z'/>`,
 eye:`<path d='M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z'/><circle cx='12' cy='12' r='3'/>`,
 story:`<path d='M8 3.8a9 9 0 0 1 8 0M20.3 8a9 9 0 0 1 0 8M16 20.3a9 9 0 0 1-8 0M3.7 16a9 9 0 0 1 0-8'/><path d='m10 8 6 4-6 4z'/>`,
 clock:`<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/>`,
 lock:`<rect x='5' y='10' width='14' height='11' rx='2'/><path d='M8 10V7a4 4 0 0 1 8 0v3m-4 5v2'/>`,
 check:`<path d='m5 12 4 4L19 6'/>`,
 info:`<circle cx='12' cy='12' r='9'/><path d='M12 11v6m0-10h.01'/>`,
 search:`<circle cx='10.5' cy='10.5' r='6.5'/><path d='m16 16 4.5 4.5'/>`,
 trash:`<path d='M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7'/>`,
 play:`<path d='m8 5 11 7-11 7z'/>`,
 pause:`<path d='M8 5v14m8-14v14'/>`,
 stop:`<rect x='6' y='6' width='12' height='12' rx='1'/>`,
 download:`<path d='M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6'/>`,
 close:`<path d='m6 6 12 12M6 18 18 6'/>`,
 logout:`<path d='M9 5H4v14h5m4-13 6 6-6 6m-5-6h11'/>`,
 refresh:`<path d='M20 7v5h-5M4 17v-5h5m10.5-4.5a8 8 0 0 0-13.2-3M4.5 16.5a8 8 0 0 0 13.2 3'/>`
};
const icon=n=>`<svg viewBox='0 0 24 24' aria-hidden='true'>${paths[n]||paths.info}</svg>`;
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll("'",'&#39;').replaceAll(String.fromCharCode(34),'&quot;');
const number=v=>new Intl.NumberFormat('ru-RU').format(v||0);
const date=v=>v?new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}).format(v*1000):'—';
const initials=n=>String(n||'?').split(' ').filter(Boolean).slice(0,2).map(x=>x[0]).join('').toUpperCase();
const labels={overview:'Дашборд',sources:'Чаты',audience:'Люди',jobs:'Задания',channels:'Каналы',account:'Аккаунты'};
const navIcons={overview:'dashboard',sources:'chat',audience:'people',jobs:'jobs',channels:'chat',account:'account'};
const statuses={queued:'В очереди',running:'Выполняется',waiting:'Ожидание',paused:'На паузе',done:'Завершено',failed:'Ошибка',cancelled:'Остановлено'};
let state={account:null,sources:[],jobs:[],events:[],stats:{people:0,active:0,views_24h:0},view_limit_24h:200,cooldown_until:0};
let server=false,authenticated=false,csrf='',page='overview',people=[],totalPeople=0,offset=0,activeOnly=true,search='',source='',selected=new Set(),polling=false,searchTimer;
const app=document.querySelector('#app');
const dialog=document.querySelector('#dialog');
let toastTimer;
let profileLoading=false,profileBusy=false,avatarPreview='',accountPane='profile';
let generationPendingId='';
let jobsShown=40,taskDetailsRequest=0;
let selectedTaskCards=new Set(),taskFilter='all',pendingBulk=null,chatReportRequest=0;
let dashboardMode='all',dashboardData=null,dashboardTasks=null,dashboardTaskKey='',dashboardTaskData=null;
let dashboardLoading=false,dashboardError='',dashboardRequest=0,dashboardUpdated=0,dashboardNextRead=0,dashboardRetryAt=0,dashboardHour=23,dashboardOffset=0,dashboardSearch='';
let dashboardObservedAt=0,dashboardMidnightTimer=null;
let proxyData={rows:[],total:0,loaded:false},proxyRequest=0;
const readCache=new Map();
let readGeneration=0;
function invalidateReads(){readCache.clear();readGeneration++;dashboardNextRead=0;}
let accountSlot=1,accountEpoch=0,accountWrites=0,peopleRequest=0;
try{const saved=window.localStorage?.getItem('zavod.active_account');if(/^(?:[1-9]|[1-6][0-9]|7[0-5])$/.test(saved||''))accountSlot=Number(saved);}catch{}
function accountLimit(){return [30,50,75].includes(state.max_accounts)?state.max_accounts:15;}
function managementOnly(slot=accountSlot){return slot>(state.queue_slots||accountLimit());}
function managementNotice(){
 return `<div class="notice">${icon('account')}<span>Слот ${accountSlot} · Управление профилем. Фоновые задания здесь не выполняются.</span></div>`;
}
function storagePanel(){
 const c=state.storage_capacity;
 if(!c||!Number.isSafeInteger(c.database_bytes)||c.database_bytes<1||!Number.isSafeInteger(c.database_limit)||c.database_limit<1)return '';
 const size=n=>(n/1048576).toLocaleString('ru-RU',{maximumFractionDigits:1});
 const room=Math.max(0,c.database_limit-c.database_bytes);
 const warning=room<2*1048576?'<p class="notice warning">Осталось мало места для сохранения. Отложите добавление новых аккаунтов.</p>':'';
 return '<section class="card">'+activityBar('База аккаунтов',c.database_bytes,c.database_limit,size(c.database_bytes)+' из '+size(c.database_limit)+' МиБ')+'<small>Свободно '+size(room)+' МиБ по последнему сохранению</small>'+warning+'</section>';
}
function connectedAccounts(){return Array.isArray(state.accounts)?state.accounts:(state.account?[{...state.account,slot:accountSlot}]:[]);}
function scopeChanged(){return Object.assign(new Error(''),{status:409,code:'ACCOUNT_CHANGED'});}
function lockAccountPicker(){document.querySelectorAll('[data-action="select-account"],[data-action="add-account"],#account-picker').forEach(el=>el.disabled=accountWrites>0||profileBusy);}
function accountPicker(){const accounts=connectedAccounts();return `<label class='account-picker'><span>Аккаунт</span><select id='account-picker' aria-label='Активный аккаунт' ${accountWrites||profileBusy?'disabled':''}>${Array.from({length:accountLimit()},(_,i)=>{const slot=i+1,a=accounts.find(a=>Number(a.slot)===slot);return `<option value='${slot}' ${slot===accountSlot?'selected':''}>${slot}. ${a?esc(a.name):managementOnly(slot)?'Добавить профиль':'Добавить аккаунт'}</option>`;}).join('')}</select></label>`;}
async function selectAccount(value){
 dialogViewer.clear();
 const next=Number(value);if(!Number.isInteger(next)||next<1||next>accountLimit())return;
 if(accountWrites||profileBusy){toast('Дождитесь завершения сохранения.');return;}
 if(next===accountSlot){await go('account');return;}
 accountSettings.clear();
 const accounts=connectedAccounts();if(managementOnly(next)||!accounts.some(a=>Number(a.slot)===next)){page='account';accountPane='profile';}
 accountSlot=next;accountEpoch++;peopleRequest++;proxyRequest++;proxyData={rows:[],total:0,loaded:false};clearTimeout(searchTimer);resetDashboard();generationPendingId='';
 invalidateReads();selectedTaskCards.clear();taskFilter='all';pendingBulk=null;chatReportRequest++;
 if(dialog.open&&dialog.dataset.login!=='true')dialog.close();
 try{window.localStorage?.setItem('zavod.active_account',String(next));}catch{}
 if(avatarPreview){URL.revokeObjectURL(avatarPreview);avatarPreview='';}
 state={...state,account:null,proxy:null,accounts,sources:[],jobs:[],events:[],channels:[],source_imports:[],masslook_tasks:[],job_counts:{},queue_pause:null,view_budget:null,reaction_policy_version:0,task_delete_version:0,max_file_chats:200,discovery_version:0,discovery:null,task_bulk_version:0,chat_report_version:0,profile_generator_version:0,anime_version:0,dialogs_version:0,chat_cleanup_version:0,chat_cleanup:null,profile_generation:null,reaction_report_version:0,reaction_reason_labels:{},reaction_pacing_version:0,reaction_pacing:null,account_settings_version:0,work_schedule_version:0,work_schedule:null,safety_version:0,account_safety:null,appeal_version:0,account_appeal:null,channel_management_version:0,stats:{people:0,active:0,views_24h:0},cooldown_until:0};
 selected.clear();people=[];totalPeople=0;offset=0;source='';search='';activeOnly=true;jobsShown=40;profileLoading=false;render();
 try{await sync();if(page==='account'){await loadProxies();if(state.account)await refreshProfile();}}
 catch(err){if(!['ACCOUNT_CHANGED','READ_SUPERSEDED'].includes(err.code))toast(err.message||'Не удалось загрузить аккаунт. Нажмите «Обновить».');}
}

function toast(message){if(!message)return;const el=document.querySelector('#toast');el.textContent=message;el.classList.add('visible');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('visible'),6500);}
function online(){if(server&&authenticated)return true;toast(server?'Войдите в панель.':'Сервер Telegram ещё не запущен. Сейчас доступен просмотр интерфейса.');return false;}
// An operation without a known denominator stays indeterminate. A step
// number means work in progress, not the percentage of time elapsed.
function progressTrack(label,done,total,mode='',position=0){
 const known=Number.isFinite(done)&&Number.isFinite(total)&&total>0;
 const value=known?Math.min(total,Math.max(0,done)):0;
 const stage=position&&known?' style="--segment:'+(100/total)+'%;--offset:'+(100*value/total)+'%"':'';
 return `<span class="work-track ${mode}${known?'':' unknown'}"${stage}><progress aria-label="${esc(label)}"${known?` max="${total}" value="${value}"`:''}></progress></span>`;
}
function activityBar(label,done,total,caption='',mode='',position=0){
 return `<span class="work-progress"><span class="work-caption"><span>${esc(label)}</span>${caption?`<strong>${esc(caption)}</strong>`:''}</span>${progressTrack(label,done,total,mode,position)}</span>`;
}
function stepBar(label,position,total){
 return activityBar(label,position-1,total,'Этап '+position+' из '+total,'stepped',position);
}
function jobProgress(label,done,total,status){
 if(!total||!Number.isFinite(done))return !jobsPaused()&&status==='running'?activityBar(label):'';
 const percent=Math.max(0,Math.min(100,Math.floor(done/total*100)));
 return activityBar(label,done,total,percent+'%');
}
function quotaMeter(label,used,limit){
 return limit>0?progressTrack(label,Number(used)||0,limit,'quota-meter'+(used>=limit?' full':used*5>=limit*4?' near':'')):'';
}
const stagedOperations={
 '/api/account/profile/generate':'Подготавливаем профиль',
 '/api/account/channels':'Проверяем параметры канала',
 '/api/account/tdata':'Загружаем архив'
};
function operationLabel(path,writing){
 if(stagedOperations[path])return stagedOperations[path];
 if(path==='/api/reports/chats.csv')return 'Готовим отчёт';
 if(path.startsWith('/api/proxies?'))return 'Загружаем прокси';
 if(path.startsWith('/api/people?')&&!polling)return 'Загружаем список пользователей';
 if(path==='/api/state'&&!booting&&!polling&&!profileBusy&&!dialog.open)return 'Обновляем данные аккаунта';
 if(!writing)return '';
 if(path==='/api/safety/jobs')return ''; // The switch shows its own pending state.
 if(path==='/api/account/username/check')return ''; // inline next to the field
 if(path.startsWith('/api/auth/'))return 'Проверяем доступ';
 if(path.startsWith('/api/account/profile/'))return 'Сохраняем профиль в Telegram';
 if(path.startsWith('/api/account/channels/'))return 'Обновляем канал';
 if(path.includes('/recovery/'))return 'Проверяем состояние аккаунта';
 if(path.includes('/proxies'))return 'Сохраняем настройки прокси';
 if(path.startsWith('/api/people'))return 'Обрабатываем список пользователей';
 if(path.startsWith('/api/sources'))return 'Проверяем список чатов';
 if(path==='/api/masslook/tasks')return 'Проверяем чаты и создаём задание';
 if(path.includes('/tasks')||path.startsWith('/api/jobs'))return 'Обновляем задания';
 if(path==='/api/account')return 'Отключаем аккаунт';
 return 'Сохраняем настройки';
}
function beginActivity(path,writing,headers){
 const label=operationLabel(path,writing);
 if(!label)return;
 const epoch=accountEpoch,slot=accountSlot,modal=dialog.open;
 const generator=path==='/api/account/profile/generate';
 const node=generator?document.getElementById('generator-progress'):document.createElement('div');
 if(!node)return;
 if(!generator){
  node.setAttribute('role','status');
  node.className=modal?'work-notice in-dialog':'work-notice';
  node.innerHTML=activityBar(label);
  const target=modal?dialog.querySelector?.('.dialog-inner'):document.body;
  if(!target?.appendChild)return;
  target.appendChild(node);
 }
 const current=()=>!ended&&epoch===accountEpoch&&slot===accountSlot&&node.isConnected&&(!modal||dialog.open);
 let timer=null,controller=null,ended=false,last='',failures=0;
 if(writing&&stagedOperations[path]&&state.progress_version===1){
  const key=crypto.randomUUID().replaceAll('-','');
  headers['X-Story-Operation']=key;
  const poll=async()=>{
   if(!current())return;
   if(document.visibilityState==='hidden'){timer=setTimeout(poll,1800);return;}
   controller=new AbortController();
   const timeout=setTimeout(()=>controller.abort(),6000);
   try{
    const reply=await api('/api/account/progress',{headers:{'X-Story-Operation':key},cache:'no-store',signal:controller.signal,authPrompt:false});
    if(!current()||reply.active_account!==slot)return;
    const p=reply.progress;
    if(p&&typeof p.label==='string'&&Number.isInteger(p.total)&&Number.isInteger(p.position)&&p.position>=1&&p.position<=p.total){
     const markup=stepBar(p.label,p.position,p.total);
     if(last!==markup){node.innerHTML=markup;last=markup;}
    }
    failures=0;
   }catch(error){
    if(!current())return;
    if([401,403,404,429].includes(error.status)||++failures>=2){
     node.innerHTML=activityBar('Ждём ответ сервера');
     return;
    }
   }finally{clearTimeout(timeout);}
   if(current())timer=setTimeout(poll,failures?3500:1400);
  };
  timer=setTimeout(poll,550);
 }
 return ()=>{ended=true;clearTimeout(timer);controller?.abort();if(!generator)node.remove();};
}



async function api(path,options={}){
 const slot=accountSlot,epoch=accountEpoch,writing=!!options.method&&!['GET','HEAD','OPTIONS'].includes(options.method);
 const cacheable=(!options.method||options.method==='GET')&&(path==='/api/state'||path==='/api/people'||path.startsWith('/api/people?')||path==='/api/dashboard'||path.startsWith('/api/dashboard?')||path.startsWith('/api/dashboard/'));
 const cacheKey=slot+':'+path,generation=readGeneration,cached=cacheable?readCache.get(cacheKey):null;
 const headers={Accept:'application/json',...options.headers,'X-Story-Account':String(slot)};
 if(cached)headers['If-None-Match']=cached.etag;
 if(writing)headers['X-CSRF-Token']=csrf;
 if(options.body&&!(options.body instanceof FormData)){headers['Content-Type']='application/json';options.body=JSON.stringify(options.body);}
 const {authPrompt=true,...requestOptions}=options;
 let finishActivity;
 if(writing){invalidateReads();accountWrites++;lockAccountPicker();}
 try{
  finishActivity=beginActivity(path,writing,headers);
  const response=await fetch(path,{...requestOptions,...(cacheable?{cache:'no-store'}:{}),headers,credentials:'same-origin'});
  if(epoch!==accountEpoch)throw scopeChanged();
  if(cacheable&&generation!==readGeneration)throw Object.assign(new Error(''),{status:409,code:'READ_SUPERSEDED'});
  if(response.status===304){
   if(!cached)throw Object.assign(new Error('Сервер вернул неполный ответ. Обновите панель.'),{status:502});
   return JSON.parse(cached.encoded);
  }
  let data;try{data=await response.json();}catch{if(epoch!==accountEpoch)throw scopeChanged();const error=new Error(response.status===429?'Сервер попросил подождать.':'Сервер не вернул ожидаемый ответ. Повторите позже.');Object.assign(error,{status:response.status,retryAfter:retryDelay(response,30000)});throw error;}
  if(epoch!==accountEpoch)throw scopeChanged();
  if(cacheable&&generation!==readGeneration)throw Object.assign(new Error(''),{status:409,code:'READ_SUPERSEDED'});
  if(!data||typeof data!=='object')throw new Error('Сервер не вернул ожидаемый ответ. Повторите позже.');
  if(!response.ok){if(response.status===401){invalidateReads();if(server&&path!=='/api/auth/login'&&authPrompt){authenticated=false;showLogin();}}const error=new Error(Array.isArray(data.detail)?'Проверьте значения полей.':data.detail||'Не удалось выполнить действие.');Object.assign(error,{status:response.status,code:data.code,hint:data.hint,appealUrl:data.appeal_url,freezeUntil:data.freeze_until,retryAfter:retryDelay(response,30000),diagnosticId:data.diagnostic_id,stageLabel:data.stage_label});throw error;}
  if(cacheable){const etag=response.headers?.get?.('ETag');readCache.delete(cacheKey);if(etag){readCache.set(cacheKey,{etag,encoded:JSON.stringify(data)});while(readCache.size>12)readCache.delete(readCache.keys().next().value);}}
  return data;
 }finally{finishActivity?.();if(writing){accountWrites--;lockAccountPicker();}}
}
function nav(mobile=false){const compact={overview:'Обзор',jobs:'Задачи',account:'Акк.'};return Object.entries(labels).filter(([key])=>!mobile||key!=='overview'||dashboardFeatures()).map(([key,label])=>`<button type='button' class='${mobile?'':'nav-btn '}${page===key?'active':''}' data-tab='${key}' aria-label='${label}' ${page===key?"aria-current='page'":''}>${icon(navIcons[key])}<span>${mobile&&dashboardFeatures()?(compact[key]||label):label}</span>${!mobile&&key==='audience'&&state.stats.people?`<span class='nav-count'>${number(state.stats.people)}</span>`:''}</button>`).join('');}
function title(eyebrow,heading,sub,button=''){return `<div class='page-header'><div><div class='eyebrow'>${eyebrow}</div><h1>${heading}</h1><p class='subtitle'>${sub}</p></div>${button}</div>`;}
function empty(type,heading,body,button=''){return `<div class='empty-state'><div class='empty-icon'>${icon(type)}</div><h3>${heading}</h3><p>${body}</p>${button}</div>`;}
const button=(action,label,type='primary',extra='',symbol='')=>`<button type='button' class='btn ${type}' data-action='${action}' ${extra}>${symbol?icon(symbol):''}${label}</button>`;
let recoveryRequest=0;
function safetyFeatures(){return state.safety_version===1;}
function safetyBlocked(){return safetyFeatures()&&state.account_safety?.blocked;}
function safeAppeal(raw){try{const u=new URL(raw);return u.protocol==='https:'&&['t.me','telegram.org','www.telegram.org'].includes(u.hostname)&&!u.username&&!u.password&&(!u.port||u.port==='443')?u.href:'https://t.me/SpamBot';}catch{return 'https://t.me/SpamBot';}}
// Local limits describe usage only. They are never a Telegram risk score.
function limitRows(row){
 const v=row.view_budget,d=row.discovery,p=row.reaction_pacing,r=row.reaction_budget;
 const budgets=[
  ['Просмотры · 24 ч',v?.used,v?.limit],
  ['Поиск · 1 ч',d?.hour_used,d?.settings?.hour_limit],
  ['Поиск · 24 ч',d?.day_used,d?.settings?.day_limit],
  ['Реакции · 1 ч',p?.hour_used,p?.settings?.hour_limit],
  ['Реакции · 24 ч',r?.used??p?.day_used,r?.limit??p?.day_limit],
  ['Реакции · 1 мин',p?.minute_used,p?.settings?.minute_limit]
 ];
 return budgets.filter(([,used,max])=>Number.isSafeInteger(used)&&used>=0&&Number.isSafeInteger(max)&&max>0)
  .map(([label,used,max])=>({label,used,max,near:used*5>=max*4,full:used>=max,
    pct:Math.floor(used*100/max),left:Math.max(0,max-used)}));
}
function limitTime(stamp){
 return new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit'}).format(stamp*1000)+' МСК';
}
function limitSummary(row,stamp,compact=false){
 const safety=row.safety||row.account_safety;
 if(!row.account)return '';
 const duration=Number.isFinite(row.cooldown_until)&&row.cooldown_until>stamp;
 const active=limitRows(row).filter(x=>x.near).sort((a,b)=>Number(b.full)-Number(a.full)||b.pct-a.pct);
 const notices=[];
 if(safety?.code==='SPAM_RESTRICTED'&&safety.blocked){
  notices.push(['stop',(safety.message?.includes('PEER_FLOOD')?'PEER_FLOOD':'Ограничение Telegram')+' · Автозапуск остановлен. Нужна ручная проверка.']);
 }
 if(duration)notices.push(['stop','FLOOD_WAIT · Пауза до '+limitTime(row.cooldown_until)+'.']);
 if(!notices.length&&active.length){
  const b=active[0];
  const short='ZAVOD · '+b.label+' · '+number(b.used)+' из '+number(b.max);
  notices.push([b.full?'full':'near',short+(b.used>b.max?' · лимит превышен':b.full?' · лимит исчерпан':' · осталось '+number(b.left))+(active.length>1?' · ещё '+number(active.length-1):'')]);
 }
 if(!notices.length)return '';
 const slot=compact?'':'№'+number(row.active_account??accountSlot)+' · ';
 return '<div class="limit-flags" role="status">'+notices.map(([type,label])=>
  '<p class="limit-flag '+type+'">'+esc(slot+label)+'</p>').join('')+'</div>';
}
function limitDetails(row){
 const budgets=limitRows(row);
 if(!budgets.length)return '';
 return '<div class="limit-detail"><strong>Лимиты ZAVOD</strong><p>Предупреждение с 80% по каждому лимиту. Вероятность блокировки Telegram неизвестна.</p>'+
 budgets.map(b=>'<div class="limit-line '+(b.full?'full':b.near?'near':'')+'"><div><span>'+esc(b.label)+'</span><b>'+number(b.used)+' / '+number(b.max)+'</b></div>'+
 quotaMeter(b.label,b.used,b.max)+'<small>'+(b.used>b.max?'Превышение на '+number(b.used-b.max):b.full?'Лимит исчерпан':'Осталось '+number(b.left))+'</small></div>').join('')+'</div>';
}
function selectedLimitNotice(){
 if((page==='overview'&&dashboardFeatures()&&dashboardMode!=='task'&&dashboardData&&!dashboardError)||!state.account||Number(state.active_account??accountSlot)!==Number(accountSlot))return '';
 return limitSummary(state,Date.now()/1000);
}

const fleetReasons={manual:'Вы остановили все задания',automatic:'За час ограничения получили несколько аккаунтов',upgrade:'После обновления нужна проверка аккаунтов'};
const fleetCodes={FLOOD_WAIT:'Пауза по запросу Telegram',ACCOUNT_FROZEN:'Заморозка',ACCOUNT_BANNED:'Блокировка',ACCOUNT_DELETED:'Аккаунт удалён',SPAM_RESTRICTED:'Ограничены действия',SESSION_REVOKED:'Сеанс отозван',SESSION_DUPLICATED:'Дублирование сеанса',SESSION_EXPIRED:'Сеанс истёк',SESSION_INVALID:'Сеанс недействителен',ACTION_UNCERTAIN:'Нет подтверждения действий',ACCOUNT_CHECK_REQUIRED:'Нужна проверка',review:'Общая пауза снята вручную',...fleetReasons};
const fleetSteps={view:'просмотр',reaction:'реакция',masslook:'поиск историй',scan:'проверка чата',people_import:'проверка списка',channel_posts:'публикация',channel:'создание канала',stories:'чтение историй',read:'чтение',check:'проверка статуса',profile:'изменение профиля'};
Object.assign(fleetCodes,{jobs_paused:'Все задания на паузе',jobs_resumed:'Общая очередь включена'});
let fleetBusy=false,jobSwitchBusy=false;
function hasJobSwitch(g=state.fleet_safety){
 return typeof g?.jobs_paused==='boolean'&&typeof g.held==='boolean'&&Number.isSafeInteger(g.revision)&&g.revision>=0;
}
function jobsPaused(){return state.fleet_safety?.jobs_paused===true;}
function switchAffects(status){return jobsPaused()&&['queued','running','waiting'].includes(status);}
function jobLabel(status){return switchAffects(status)?'Общая пауза':statuses[status]||esc(status);}
function jobTag(status){
 return `<span class='tag ${switchAffects(status)?'paused':esc(status)}'>${jobLabel(status)}</span>`;
}
function offerStart(g){
 const q=g.job_queues;
 return g.jobs_paused||!!(q&&!q.enabled&&q.resumable);
}
function queueSummary(q){
 if(!q)return 'Общая пауза снята.';
 const parts=['Включено очередей — '+number(q.enabled)];
 if(q.resumable)parts.push('можно продолжить — '+number(q.resumable));
 if(q.blocked)parts.push('ограничено аккаунтов — '+number(q.blocked));
 if(q.review)parts.push('нужна проверка — '+number(q.review));
 if(q.idle)parts.push('без заданий — '+number(q.idle));
 return parts.join(' · ');
}
function jobSwitch(){
 const g=state.fleet_safety;
 if(!hasJobSwitch(g))return '';
 const lock=g.held,resume=offerStart(g),busy=fleetBusy||jobSwitchBusy;
 const label=lock?'Открыть проверку аккаунтов':resume?'Продолжить задания во всех аккаунтах':'Поставить все задания на паузу';
 const short=lock?'Защита':resume?'Пуск':'Пауза';
 const control=lock?'fleet-report':'fleet-jobs';
 return `<button type="button" class="job-switch ${lock?'held':resume?'resume':'pause'}"
  data-action="${control}" data-revision="${g.revision}" data-pause="${resume?'0':'1'}"
  title="${label}" aria-label="${label}" aria-busy="${busy}" ${busy?'disabled':''}>
  ${icon(busy?'refresh':lock?'lock':resume?'play':'pause')}<span>${busy?'…':short}</span>${lock?'':'<span class="switch-extra">для всех</span>'}</button>`;
}
async function switchAllJobs(target){
 const current=state.fleet_safety;
 if(!hasJobSwitch(current)||current.held||jobSwitchBusy||fleetBusy)return;
 const revision=Number(target.dataset.revision),paused=target.dataset.pause==='1';
 const more=target.dataset.remaining==='1'&&!paused&&!current.jobs_paused&&current.job_queues?.resumable>0;
 if(revision!==current.revision||!['0','1'].includes(target.dataset.pause)||(!more&&paused===offerStart(current))){
  drawFleet();toast('Состояние уже изменилось. Проверьте кнопку в шапке.');return;
 }
 jobSwitchBusy=true;target.disabled=true;drawFleet();
 try{
  const body={paused,revision};
  if(!paused&&current.job_queues)body.resume_all=true;
  const data=await api('/api/safety/jobs',{method:'POST',body});
  if(!hasJobSwitch(data)||data.held||data.jobs_paused!==paused||data.revision<=revision||
     data.revision<(state.fleet_safety?.revision??0))throw new Error('Состояние заданий изменилось. Обновляем данные.');
  invalidateReads();
  state.fleet_safety=data;
  toast(paused?'Все задания на паузе. Отправленный запрос может завершиться.':queueSummary(data.job_queues));
  if(!paused&&data.job_queues){
   // Discard any dashboard request started before the write. Fetch the
   // account cards now instead of displaying the previous 30-second snapshot.
   dashboardRequest++;dashboardLoading=false;dashboardNextRead=0;
   try{await sync(false);}catch{toast('Пуск подтверждён. Не удалось обновить список заданий.');}
  }
 }catch(error){
  invalidateReads();
  toast(error.message||'Нет подтверждения от сервера. Проверяем состояние заданий.');
  try{await sync(false);}catch{toast('Нет подтверждения. Обновите страницу для проверки.');}
 }finally{
  jobSwitchBusy=false;
  drawFleet();
  if(['overview','jobs','sources'].includes(page)&&!dialog.open&&!document.querySelector('.schedule-card details[open],.discovery-card details[open]'))render();
 }
}
function fleetPanel(){
 const g=state.fleet_safety;if(!g)return selectedLimitNotice();
 const q=g.job_queues;
 const warn=g.held||g.attention||g.jobs_paused||q?.resumable||q?.blocked||q?.review;
 const alsoStart=!g.held&&!g.jobs_paused&&q?.enabled>0&&q.resumable>0;
 const hint=g.jobs_paused?'«Пуск» продолжит все доступные задания, включая ручные паузы. Расписание и ограничения сохранятся.':queueSummary(q);
 return `<section class="guard-bar${warn?' alert':''}" aria-label="Защита аккаунтов">
 <div class="guard-lead" role="status"><strong>${g.held?'Все задания на паузе':g.jobs_paused?'Задания на паузе во всех аккаунтах':'Защита аккаунтов'}</strong>
 <span>${g.held?esc(fleetReasons[g.reason]||'Общая пауза включена'):q?esc(hint):g.jobs_paused?'Общая очередь остановлена.':g.attention?'Требуют проверки · '+number(g.attention):'Автостоп включён'}</span>
 ${g.delete_at?`<b>№${number(g.deadline_slot)} · риск удаления ${esc(dashboardDate(g.delete_at))} МСК</b>`:''}</div>
 <div class="guard-actions">${alsoStart?button('fleet-jobs','Продолжить остальные','light small','data-remaining="1" data-pause="0" data-revision="'+g.revision+'" '+(jobSwitchBusy||fleetBusy?'disabled':''),'play'):''}
 ${button('fleet-report',g.held?'Проверить аккаунты':'Журнал','light small',fleetBusy?'disabled':'','lock')}
 ${!g.held&&!hasJobSwitch(g)?button('fleet-pause',fleetBusy?'Останавливаем…':'Пауза для всех','guard-stop small',fleetBusy?'disabled':'','pause'):''}</div></section>`+selectedLimitNotice();
}
function drawFleet(){
 const el=document.getElementById('guard-panel');if(el)el.innerHTML=fleetPanel();
 const host=document.getElementById('job-switch-host');
 if(host){
  const markup=jobSwitch();
  if(host.dataset.markup!==markup){
   const focused=host.contains(document.activeElement);
   host.innerHTML=markup;host.dataset.markup=markup;
   if(focused)host.querySelector('button')?.focus({preventScroll:true});
  }
 }
}
function guardAccount(row){
 const active=row.status==='active',recovered=row.status==='recovered';
 const waiting=row.cooldown_until>Date.now()/1000;
 const status=recovered?'Нужна ручная проверка':active&&waiting?'Пауза Telegram':active?(row.checked_at?'Ограничений не выявлено':'Нет сигналов'):(fleetCodes[row.code]||'Требует проверки');
 return `<div class="guard-row${active&&!waiting?'':' flagged'}"><div><strong>№${number(row.slot)} · ${esc(status)}</strong>
 ${!active&&row.code?`<small>${esc(row.code)}</small>`:''}
 ${waiting?`<b>FLOOD_WAIT · до ${esc(limitTime(row.cooldown_until))}</b>`:''}
 ${row.checked_at?`<small>Проверка · ${esc(dashboardDate(row.checked_at))} МСК</small>`:''}
 ${row.delete_at?`<b>Возможно удаление · ${esc(dashboardDate(row.delete_at))} МСК</b>`:''}</div>
 ${button('fleet-account','Статус','light small',`data-slot="${number(row.slot)}" aria-label="Статус аккаунта ${number(row.slot)}"`)}</div>`;
}
async function fleetReport(){
 const report=await api('/api/safety',{cache:'no-store'});
 if(!Array.isArray(report.accounts)||!Array.isArray(report.events)||!Number.isInteger(report.revision))throw new Error('Сводка пока недоступна. Обновите страницу.');
 if(state.fleet_safety?.revision>report.revision)return;
 state.fleet_safety={...state.fleet_safety,held:report.held,reason:report.reason,revision:report.revision,jobs_paused:report.jobs_paused,job_queues:report.job_queues};
 drawFleet();
 const rows=[...report.accounts].sort((a,b)=>(a.delete_at||Infinity)-(b.delete_at||Infinity)||Number(a.status==='active')-Number(b.status==='active')||a.slot-b.slot);
 const stamp=Date.now()/1000;
 const needsReview=r=>r.status!=='active'||r.cooldown_until>stamp;
 const attention=rows.filter(needsReview),others=rows.filter(r=>!needsReview(r));
 const events=report.events.map(e=>`<li><time>${esc(dashboardDate(e.at))}${e.slot?' · №'+number(e.slot):''}</time><strong>${esc(fleetCodes[e.code]||'Событие защиты')}</strong>${e.slot?`<span>${esc(fleetSteps[e.operation]||'Действие не определено')}</span>`:''}</li>`).join('');
 showDialog(dialogTitle('Защита аккаунтов')+`<div class="guard-report">
 <div class="guard-note${report.held?' alert':''}"><strong>${report.held?'Общая пауза включена':'Автостоп включён'}</strong>
 <p>${report.held?'Автореакции выключены. Уже отправленный запрос может завершиться.':'Заморозка, блокировка или спам-ограничение у двух разных аккаунтов за час остановят все задания.'}</p></div>
 <h3>Требуют проверки · ${number(attention.length)}</h3>
 ${attention.map(guardAccount).join('')}
 <details><summary>Без сигналов · ${number(others.length)}</summary>${others.map(guardAccount).join('')}</details>
 <p>Данные из журнала ZAVOD. «Статус» открывает сохранённые сведения. Проверка в Telegram запускается отдельно.</p>
 <details><summary>Журнал событий · ${number(report.events.length)}</summary>
 <p>Время обнаружения по Москве и действие, при котором получен ответ. Причину решения знает Telegram.</p>
 <ol class="guard-log">${events||'<li>Событий пока нет.</li>'}</ol></details>
 ${report.held?`<div class="guard-review"><p>После проверки можно снять общую паузу. Задания останутся на паузе, автореакции выключены. Личные ограничения сохранятся.</p>
 ${button('fleet-review','Я проверил аккаунты','light',`data-revision="${report.revision}"`)}</div>`:`<div class="guard-review"><p>Аварийный стоп выключит автореакции и оставит задания на ручной паузе. Для временной паузы используйте кнопку в шапке.</p>${button('fleet-pause','Аварийный стоп','guard-stop','','stop')}</div>`}
 </div>`);
}
async function fleetAction(action,target){
 if(!online()||fleetBusy||jobSwitchBusy)return;
 if(action==='fleet-jobs')return switchAllJobs(target);
 if(action==='fleet-report')return fleetReport();
 if(action==='fleet-account'){
  const slot=Number(target.dataset.slot);dialog.close();
  if(slot!==accountSlot){page='overview';await selectAccount(slot);}
  if(accountSlot===slot&&state.account&&state.active_account===slot)recoveryDialog();
  else toast('Обновите список аккаунтов.');
  return;
 }
 const revision=Number(target.dataset.revision);
 if(action==='fleet-review'){
  showDialog(dialogTitle('Снять общую паузу?')+`<p>Задания не запустятся автоматически. У каждого аккаунта сохранятся его ограничения и ручные паузы.</p><div class="dialog-actions">${button('close-dialog','Отмена','light')}${button('fleet-confirm','Снять общую паузу','primary',`data-revision="${revision}"`)}</div>`);
  return;
 }
 if(!['fleet-confirm','fleet-pause'].includes(action))return;
 const pause=action==='fleet-pause';
 if(!pause&&(!state.fleet_safety?.held||revision!==state.fleet_safety.revision)){dialog.close();throw new Error('Сводка изменилась. Откройте её ещё раз.');}
 fleetBusy=true;target.disabled=true;drawFleet();
 try{
  const data=await api('/api/safety/'+(pause?'pause':'review'),{method:'POST',...(pause?{}:{body:{revision,reviewed:true}})});
  if(data.held!==pause||!Number.isInteger(data.revision))throw new Error('Статус не подтверждён. Обновите сводку.');
  state.fleet_safety=data;
  if(dialog.open)dialog.close();
  toast(pause?'Общая пауза сохранена. Автореакции выключены.':'Общая пауза снята. Задания остались на паузе.');
 }catch(error){
  if(dialog.open)dialog.close();
  toast(error.message||'Нет подтверждения. Проверьте сводку.');
 }finally{
  fleetBusy=false;drawFleet();
  try{await sync();}catch{toast('Обновите страницу, чтобы проверить статус заданий.');}
 }
}

function safetyBanner(){
 if(!safetyBlocked())return '';
 return `<section class='banner safety-banner'><div><strong>Действия аккаунта остановлены</strong><p>${esc(state.account_safety.message)}</p></div>${button('recovery-open','Разморозка','light small','','lock')}</section>`;
}
function appealPanel(){
 if(state.appeal_version!==1)return `<p class='field-hint'>Автоматическое обращение появится после обновления сервера. Сейчас проверка статуса выполняется без отправки сообщений. Официальная ссылка доступна сейчас.</p>`;
 const a=state.account_appeal,s=state.account_safety||{},eligible=['ACCOUNT_FROZEN','SPAM_RESTRICTED'].includes(s.code)&&s.status!=='recovered';
 if(!a)return `<p>Кнопка откроет диалог с официальным @SpamBot и отправит нейтральное обращение, когда бот предложит его подать. Повторных апелляций не будет. CAPTCHA, личные сведения и подтверждение фактов потребуют вашего участия.</p><details><summary>Текст обращения</summary><p>Здравствуйте. Прошу пересмотреть ограничение моего аккаунта. Готов предоставить необходимые сведения. Сообщите, пожалуйста, причину ограничения и дальнейшие действия.</p></details>${button('recovery-appeal','Запустить апелляцию','primary',eligible?'':'disabled')}<p class='field-hint'>${eligible?'Наблюдение за ответом — до 24 часов, пока сервер работает.':'Сначала проверьте статус аккаунта. Обращение доступно при подтверждённом ограничении.'}</p>`;
 const names={queued:'Подготовка',waiting:'Ждём ответ Telegram',submitted:'Получение подтверждено ботом',needs_input:'Нужно ваше участие',uncertain:'Отправка не подтверждена',done:'Проверка завершена',stopped:'Остановлено',expired:'Наблюдение завершено'};
 return `<h3>${esc(names[a.status]||'Статус обращения')}</h3><p role='status'>${esc(a.message)}</p>${a.needed?`<p class='notice warning'><strong>Что нужно сделать</strong><br>${esc(a.needed)}</p>`:''}${a.bot_reply?`<details open><summary>Ответ @SpamBot</summary><p class='bot-reply'>${esc(a.bot_reply)}</p></details>`:''}${a.sent_at?`<p class='field-hint'>Текст обращения отправлен: ${esc(date(a.sent_at))}. Решение остаётся за Telegram.</p>`:''}${a.running?button('recovery-appeal-stop','Остановить обращение','light'):''}<p class='field-hint'>Повторное открытие панели не отправляет новую апелляцию. После восстановления задания останутся на паузе.</p>`;
}
function recoveryDialog(){
 if(!state.account){toast('Сначала выберите подключённый аккаунт.');return;}
 const s=state.account_safety||{},supported=safetyFeatures();recoveryRequest++;
 if(state.fleet_safety?.held||managementOnly()){
  showDialog(dialogTitle('Статус · аккаунт '+accountSlot)+`<section id="recovery-panel">
  <p>${esc(s.message||'Сохранённых сообщений об ограничениях нет.')}</p>
  ${s.delete_at?`<p class="notice warning">Возможное удаление · ${esc(dashboardDate(s.delete_at))} МСК</p>`:''}
  <p>${state.fleet_safety?.held?'Общая пауза сохранится после проверки. ':''}Решение о снятии ограничений принимает Telegram.</p>
  <div class="guard-report">${button('recovery-check','Проверить статус','primary')}
  ${s.appeal_url||s.code==='SPAM_RESTRICTED'?`<a class="btn light" href="${esc(safeAppeal(s.appeal_url))}" target="_blank" rel="noopener noreferrer">Открыть в Telegram</a>`:''}
  ${button('fleet-report','Все аккаунты','light')}</div></section>`);
  return;
 }
 showDialog(dialogTitle('Разморозка · аккаунт '+accountSlot)+`<section id='recovery-panel'><p>Снять ограничение может только Telegram после рассмотрения апелляции.</p>${s.message?`<p class='notice'>${esc(s.message)}</p>`:''}${s.delete_at?`<p class='notice warning'>Telegram указал срок до возможного удаления аккаунта: ${esc(date(s.delete_at))}. Это не дата автоматической разморозки.</p>`:''}<section id='account-appeal-panel'>${appealPanel()}</section><a class='btn light' href='${esc(safeAppeal(s.appeal_url))}' target='_blank' rel='noopener noreferrer'>Открыть апелляцию в Telegram</a>${supported?`<div class='recovery-actions'>${button('recovery-check','Проверить статус','light')}${button('recovery-watch',s.watch_enabled?'Выключить наблюдение':'Следить за статусом','light',`data-enabled='${s.watch_enabled?'false':'true'}'`)}${s.can_resume?button('recovery-resume','Продолжить без автореакций','primary'):''}</div><p class='field-hint'>Наблюдение: проверка раз в 15 минут в течение 24 часов, пока сервер работает. После восстановления задания останутся на паузе до вашего продолжения. Паузы Telegram сохраняются.</p>${s.checked_at?`<p>Последняя проверка: ${esc(date(s.checked_at))}</p>`:''}<div class='notice'><span>Автореакции: <strong>${s.reactions_enabled?'включены':'выключены'}</strong>. Ручной выбор сохраняется. При ограничениях аккаунта реакции отключаются.</span></div>${button('safety-reactions',s.reactions_enabled?'Отключить автореакции':'Включить автореакции','light',`${s.blocked?'disabled':''} data-enabled='${s.reactions_enabled?'false':'true'}'`)}`:`<p class='notice'>Официальная апелляция доступна сейчас. Проверка статуса и защитные настройки появятся после обновления серверного модуля.</p>`}</section><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);
}
async function recoveryAction(action,target){
 if(!safetyFeatures()){toast('Дождитесь обновления серверного модуля.');return;}
 if(action.startsWith('recovery-appeal')&&state.appeal_version!==1){toast('Дождитесь обновления модуля апелляций.');return;}
 const request=++recoveryRequest;
 const path=action==='safety-reactions'?'/api/account/safety/reactions':'/api/account/recovery/'+action.slice(9);
 const options={method:'POST'};if(action==='recovery-watch'||action==='safety-reactions')options.body={enabled:target.dataset.enabled==='true'};
 const result=await api(path,options);state.account_safety=result.safety;if('appeal' in result)state.account_appeal=result.appeal;await sync();
 if(request===recoveryRequest&&dialog.open&&dialog.innerHTML.includes("id='recovery-panel'"))recoveryDialog();
}
function queuePauseBanner(){
 if(safetyBlocked())return '';
 const pause=state.queue_pause;if(!pause||jobsPaused())return '';
 return `<section class='banner queue-pause-banner'>${icon('pause')}<div><strong>${taskFeatures()?'Задание приостановлено':'Очередь чатов на паузе'}</strong><p>${esc(pause.message||'Текущее задание приостановлено.')} ${pause.waiting_count?'Следующих чатов в очереди: '+number(pause.waiting_count)+'.':''}</p><small>При продолжении неподтверждённые просмотры будут пропущены.</small></div><div class='queue-pause-actions'>${button('resume-queue','Продолжить очередь','primary small',`data-id='${esc(pause.id)}'`,'play')}${button('go-jobs','Все задания','light small')}</div></section>`;
}
function render(){
 const opened=new Set([...document.querySelectorAll('details[data-keep][open]')].map(el=>el.dataset.keep));
 app.innerHTML=`<div class='app-shell'><aside class='sidebar'><a class='brand' href='#' data-tab='overview'><img src='/assets/icon.svg' alt=''><div class='brand-name'>ZAVOD <small>2.1</small></div></a><nav class='nav-list' aria-label='Основная навигация'>${nav()}</nav><div class='account-mini'><div class='avatar'>${state.account?esc(initials(state.account.name)):icon('account')}</div><div><strong>${state.account?esc(state.account.name):'Аккаунт '+accountSlot}</strong><small>${state.account?'Подключён':'Не подключён'}</small></div></div></aside><div class='workspace'><header class='topbar'><a class='mobile-brand' href='#' data-tab='overview'><img src='/assets/icon.svg' alt=''>ZAVOD <span>2.1</span></a><div id='job-switch-host'>${jobSwitch()}</div><div class='breadcrumb'>${labels[page]}</div><div class='topbar-actions'>${accountPicker()}<button type='button' class='icon-btn' data-action='help' aria-label='Помощь'>${icon('info')}</button></div></header><main class='content'>${!server?`<div class='banner'>${icon('info')}<span><b>Предпросмотр интерфейса.</b> Сервер Telegram ещё не запущен. Импорт и задания станут доступны после запуска.</span></div>`:''}${state.storage_error?`<div class='banner error-banner'>${icon('info')}<span>${esc(state.storage_error)}</span></div>`:''}<div id="guard-panel">${fleetPanel()}</div>${safetyBanner()}${state.fleet_safety?.held?"":queuePauseBanner()}<div id='page-content'>${({overview:overview,sources:sourcesPage,audience:audiencePage,jobs:jobsPage,channels:channelsPage,account:accountPage}[page])()}</div></main></div><nav class='mobile-nav${dashboardFeatures()?' dashboard-enabled':''}' aria-label='Навигация с телефона'>${nav(true)}</nav></div>`;
 document.querySelectorAll('details[data-keep]').forEach(el=>{if(opened.has(el.dataset.keep))el.open=true;});
 if(page==='audience'&&!managementOnly())renderPeople();lockAccountPicker();
}
function dashboardFeatures(){return [1,2].includes(state.dashboard_version);}
function resetDashboard(){clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;dashboardObservedAt=0;dashboardRequest++;dashboardData=null;dashboardTasks=null;dashboardTaskData=null;dashboardTaskKey='';dashboardLoading=false;dashboardError='';dashboardUpdated=0;dashboardNextRead=0;dashboardRetryAt=0;dashboardOffset=0;dashboardSearch='';dashboardHour=23;}
function expireDashboardDay(){
 const data=dashboardData;
 if(!data||data.period!=='day'||!dashboardObservedAt)return false;
 const estimatedNow=data.as_of+Math.max(0,Date.now()-dashboardObservedAt)/1000;
 if(estimatedNow<data.reset_at)return false;
 clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;dashboardObservedAt=0;
 dashboardRequest++;dashboardData=null;dashboardUpdated=0;dashboardNextRead=0;dashboardLoading=false;dashboardError='';
 invalidateReads();
 return true;
}
function scheduleDashboardMidnight(){
 clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;
 if(page!=='overview'||dashboardMode==='task'||document.visibilityState!=='visible'||dashboardData?.period!=='day')return;
 const delay=Math.max(1,(dashboardData.reset_at-dashboardData.as_of)*1000-Math.max(0,Date.now()-dashboardObservedAt));
 dashboardMidnightTimer=setTimeout(()=>{dashboardMidnightTimer=null;if(page==='overview'&&document.visibilityState==='visible'){expireDashboardDay();render();void loadDashboard(true);}},Math.min(2147000000,delay));
}
const dashboardDate=v=>v?new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}).format(v*1000):'—';
const dashboardTime=v=>new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',hour:'2-digit',minute:'2-digit'}).format(v*1000);
const dashboardStatuses={...statuses,restricted:'Ограничен',idle:'Нет активных заданий'};
function dashboardMetrics(items){return `<div class='dashboard-metrics'>${items.map(([label,value,note])=>`<section class='metric'><span>${label}</span><strong>${number(value)}</strong><small>${note}</small></section>`).join('')}</div>`;}
function dashboardQueue(counts={}){
 if(jobsPaused())counts={...counts,paused:(counts.paused||0)+(counts.running||0)+(counts.waiting||0)+(counts.queued||0),running:0,waiting:0,queued:0};
 return `<div class='dashboard-queue'>${['running','queued','waiting','paused','done','failed','cancelled'].filter(k=>counts[k]).map(k=>`<span><b>${number(counts[k])}</b> ${dashboardStatuses[k].toLowerCase()}</span>`).join('')||'<span>Активных заданий нет</span>'}</div>`;}
function dashboardChart(rows=[]){
 if(rows.length!==24)return '';
 const maximum=Math.max(1,...rows.map(r=>Math.max(r.views||0,r.reactions||0))),selectedHour=rows[dashboardHour]||rows[23];
 return `<section class='card dashboard-chart'><div class='section-top'><h2>${dashboardData?.period==='day'?'Активность сегодня':'Активность за 24 часа'}</h2><span class='dashboard-legend'><span class='chart-view'>Просмотры</span><span class='chart-reaction'>Реакции</span></span></div><p class='field-hint'>Один столбец — один час. Время московское.</p><div class='dashboard-bars' role='img' aria-label='Почасовые просмотры и реакции. Точные значения доступны в списке под графиком.'>${rows.map((r,i)=>`<div class='dashboard-bar-pair ${i===dashboardHour?'selected':''}' title='${esc(dashboardTime(r.start))}–${esc(dashboardTime(r.end))}: ${number(r.views)} просмотров, ${number(r.reactions)} реакций'><span class='chart-view' style='--bar-height:${Math.round(100*(r.views||0)/maximum)}%'></span><span class='chart-reaction' style='--bar-height:${Math.round(100*(r.reactions||0)/maximum)}%'></span></div>`).join('')}</div><div class='dashboard-axis' aria-hidden='true'><span>${esc(dashboardTime(rows[0].start))}</span><span>${esc(dashboardTime(rows[12].start))}</span><span>${esc(dashboardTime(rows[23].end))}</span></div><div class='dashboard-hour-detail'><label class='field'><span>Выбрать час</span><select id='dashboard-hour'>${rows.map((r,i)=>`<option value='${i}' ${i===dashboardHour?'selected':''}>${esc(dashboardTime(r.start))}–${esc(dashboardTime(r.end))}</option>`).join('')}</select></label><p aria-live='polite'><b>${number(selectedHour.views)}</b> просмотров · <b>${number(selectedHour.reactions)}</b> реакций</p></div></section>`;
}
function dashboardAccountCard(row){
 if(switchAffects(row.status))row={...row,status:'paused'};
 const s=row.stats||{},v=row.view_budget||{},d=row.discovery||{},a=row.account||{},phoneSupported=state.dashboard_version===2;
 const waits={storage_error:'Сбой сохранения',storage:'Ожидание хранилища',work_schedule:'Вне расписания',uncertain_view:'Результат не подтверждён',fleet:'Пауза после защитной остановки',manual:'Ручная пауза',account:'Ограничение аккаунта',daily_limit:'Суточный лимит',view_limit:'Суточный лимит просмотров',reaction_limit:'Лимит реакций',flood_wait:'Ожидание Telegram',schedule:'Вне рабочего расписания',discovery_budget:'Бюджет поиска',uncertain:'Неподтверждённое действие'};
 const compact={running:'Работает',queued:'В очереди',waiting:'Ожидание',paused:'Пауза',restricted:'Ограничен',idle:'Простой'};
 const messages=[];
 if(row.safety?.blocked)messages.push(row.safety.message||'Действия аккаунта приостановлены.');
 const reason=row.safety?.blocked?'Нужна проверка аккаунта':jobsPaused()?'Общая пауза':waits[row.waits?.[0]?.pause_reason];
 if(row.cooldown_until>(dashboardData?.as_of||0))messages.push('FLOOD_WAIT · до '+limitTime(row.cooldown_until)+'. Другие паузы сохраняются.');
 if(row.schedule?.allowed===false)messages.push('Вне расписания. Следующий запуск: '+dashboardDate(row.schedule.next_open_at)+'.');
 if(d.next_available_at)messages.push('Бюджет поиска восстановится после '+dashboardDate(d.next_available_at)+'.');
 return `<article class='card dashboard-account'><div class='dashboard-account-heading'><div><h3><span title='${esc(a.name||'Аккаунт')}'>${esc(a.name||'Аккаунт')}</span><small>№${number(row.slot)}</small></h3><p>${a.username?'@'+esc(a.username):'Без юзернейма'}</p><p class='dashboard-phone' title='Номер телефона аккаунта'>${a.phone?esc(a.phone):phoneSupported?'Телефон не загружен':'Телефон: после обновления'}</p></div><span class='tag ${['running','queued','waiting','paused'].includes(row.status)?row.status:row.status==='restricted'?'failed':'done'}' title='${esc(dashboardStatuses[row.status]||'Нет данных')}'>${esc(compact[row.status]||dashboardStatuses[row.status]||'Нет данных')}</span></div>
 <dl class='dashboard-account-stats' aria-label='Статистика аккаунта'><div><dt>Историй</dt><dd>${number(s.views)}</dd></div><div><dt>Авторов</dt><dd>${number(s.authors)}</dd></div><div><dt>Реакций</dt><dd>${number(s.reactions)}</dd></div><div><dt title='Историй без подтверждения' aria-label='Историй без подтверждения'>Без подтв.</dt><dd>${number(s.unconfirmed_stories)}</dd></div></dl>${dashboardQueue(row.tasks)}
 ${reason&&['paused','restricted'].includes(row.status)?`<p class="dashboard-account-note">${esc(reason)}</p>`:''}
 ${limitSummary(row,dashboardData?.as_of||Date.now()/1000,true)}
 <div class='dashboard-card-footer'><details data-keep='dashboard-account-${number(row.slot)}'><summary>Лимиты и ожидание</summary>${messages.length?`<p class='dashboard-account-note'>${messages.map(esc).join('<br>')}</p>`:''}${limitDetails(row)}<p>Периоды скользящие. Сброс статистики в полночь не сбрасывает лимиты.</p><p>Просмотры за 24 ч · подтверждено ${number(v.confirmed)}, без подтверждения ${number(v.unconfirmed)}.${v.next_available_at?' Следующее место освободится после '+esc(dashboardDate(v.next_available_at))+' МСК.':''}</p><p>Автореакции ${row.safety?.reactions_enabled?'включены':'выключены'}.</p>${(row.waits||[]).map(w=>`<p>${esc(waits[w.pause_reason]||'Ожидание задания')}: ${number(w.steps)} этапов${w.next_run?', продолжение после '+esc(dashboardDate(w.next_run)):''}.</p>`).join('')}<p class='muted'>${phoneSupported?'Если номер ещё не загружен, откройте профиль аккаунта и нажмите «Обновить из Telegram».':'Номер телефона появится после обновления серверного модуля.'}</p></details>${button('dashboard-account','Открыть','light small',`data-slot='${number(row.slot)}' aria-label='Открыть статистику аккаунта ${number(row.slot)}'`)}</div></article>`;
}
function dashboardTaskPicker(){
 const tasks=dashboardTasks?.tasks||[],selectedTask=dashboardTaskData?.task;
 const extra=selectedTask&&!tasks.some(t=>t.kind+':'+t.id===dashboardTaskKey)?`<option value='${esc(dashboardTaskKey)}' selected>${esc(selectedTask.name)}</option>`:'';
 return `<section class='card dashboard-task-picker'><div class='section-top'><h2>Задания аккаунта ${accountSlot}</h2><button class='text-btn' type='button' data-tab='jobs'>Управление заданиями</button></div><form id='dashboard-task-search-form' class='dashboard-search'><label class='field'><span>Найти задание</span><input name='search' value='${esc(dashboardSearch)}' maxlength='80' placeholder='Название или файл' autocomplete='off'></label><button class='btn light' type='submit'>Найти</button></form><label class='field'><span>Задание</span><select id='dashboard-task-picker' ${tasks.length||extra?'':'disabled'}><option value=''>Выберите задание</option>${extra}${tasks.map(t=>`<option value='${esc(t.kind+':'+t.id)}' ${dashboardTaskKey===t.kind+':'+t.id?'selected':''}>${esc(t.name)}${t.filename?' · '+esc(t.filename):''}</option>`).join('')}</select></label>${dashboardTasks?`<div class='dashboard-task-pagination'><span>Найдено: ${number(dashboardTasks.total)}${dashboardTasks.total?' · '+number(dashboardTasks.offset+1)+'–'+number(dashboardTasks.offset+tasks.length):''}</span>${button('dashboard-tasks-prev','Назад','light small',dashboardOffset===0?'disabled':'')}${button('dashboard-tasks-next','Далее','light small',dashboardOffset+dashboardTasks.limit>=dashboardTasks.total?'disabled':'')}</div>`:''}<p class='field-hint'>Здесь видны задания выбранного сверху аккаунта. Удалённые карточки скрыты; история аккаунта сохранена.</p></section>`;
}
function dashboardTaskReport(){
 const data=dashboardTaskData;if(!data)return dashboardLoading?'':`<section class='card'>${empty('jobs','Выберите задание','Статистика появится после выбора задания из списка.')}</section>`;
 const t=data.totals||{},item=data.task||{},current=data.current||{},percent=data.total_steps?Math.min(100,Math.round(data.finished_steps/data.total_steps*100)):0;
 return `<section class='card dashboard-task-heading'><div class='section-top'><h2>${esc(item.name)}</h2>${jobTag(item.status)}</div><p>За всё время задания · создано ${esc(dashboardDate(item.created_at))} МСК</p><div class='progress-track' role='progressbar' aria-label='Завершённые этапы задания' aria-valuemin='0' aria-valuemax='100' aria-valuenow='${percent}'><div class='progress-fill' style='width:${percent}%'></div></div><p>Этапов завершено: <b>${number(data.finished_steps)} / ${number(data.total_steps)}</b> · с ошибками: ${number(data.failed_runs)}</p>${current.message?`<p class='dashboard-account-note'>${esc(current.message)}</p>`:''}${current.next_run>Date.now()/1000?`<p>Продолжение после ${esc(dashboardDate(current.next_run))} МСК.</p>`:''}${dashboardQueue(data.steps)}</section>`+dashboardMetrics([['Проверок людей',t.checked,'Повторные проверки в разных чатах учитываются'],['Авторы с историями',t.found,'Находки по чатам, возможны повторы'],['Просмотрено историй',t.viewed,'Подтверждённые просмотры'],['Отправлено реакций',t.reacted,'Подтверждённые реакции']])+`<section class='card dashboard-task-details'><h2>Результаты и нагрузка</h2><dl class='dashboard-detail-list'><div><dt>Попыток без подтверждения</dt><dd>${number(t.unconfirmed)}</dd></div><div><dt>Поисковых запросов</dt><dd>${number(t.query_count)}</dd></div><div><dt>Проверок из кэша</dt><dd>${number(t.cache_hits)}</dd></div><div><dt>Время работы</dt><dd>${number(Math.round((t.work_ms||0)/60000))} мин.</dd></div><div><dt>Проверок за минуту работы</dt><dd>${t.checks_per_minute==null?'Нет данных':number(t.checks_per_minute)}</dd></div></dl><p class='field-hint'>Учёт нагрузки есть для ${number(t.tracked_steps)} из ${number(data.total_steps)} этапов. ${esc(data.metrics_note)}</p>${reactionReport(data.reaction_stats,'dashboard:'+dashboardTaskKey)}</section>`;
}
function dashboardPage(){
 expireDashboardDay();
 const taskMode=dashboardMode==='task',data=dashboardData,day=data?.period==='day'||(!data&&state.dashboard_version===2);
 const heading=title('ZAVOD 2.1','Дашборд',taskMode?'Статистика выбранного задания за всё время.':day?'Статистика за сегодня с 00:00 по Москве. Новый день начинается в 00:00.':'Подтверждённая активность за последние 24 часа.',button('dashboard-refresh',dashboardLoading?'Обновляем…':'Обновить','light',dashboardLoading?'disabled':'','refresh'));
 const modes=`<div class='dashboard-modes' role='group' aria-label='Сводка статистики'>${[['all','Все аккаунты'],['account','Аккаунт '+accountSlot],['task','Задание']].map(([mode,label])=>`<button type='button' class='btn ${dashboardMode===mode?'primary':'light'}' data-action='dashboard-mode' data-mode='${mode}' aria-pressed='${dashboardMode===mode}'>${label}</button>`).join('')}</div><p class='dashboard-updated' aria-live='polite'>${dashboardUpdated?'Обновлено '+esc(dashboardDate((taskMode?dashboardTaskData?.as_of:data?.as_of)||dashboardUpdated/1000))+' МСК · автоматически раз в 30 секунд при открытом дашборде.':dashboardLoading?'Загружаем сохранённую статистику…':'Нет загруженной статистики.'}</p>${dashboardLoading?progressTrack('Загружаем статистику'):''}`;
 const error=dashboardError?`<div class='banner error-banner' role='alert'><span>${esc(dashboardError)}${data||dashboardTaskData?' Показаны предыдущие данные.':''}</span></div>`:'';
 if(taskMode)return heading+modes+error+dashboardTaskPicker()+dashboardTaskReport();
 if(!data)return heading+modes+error+`<section class='card'>${empty('dashboard',dashboardLoading?'Загружаем статистику':'Статистика недоступна',dashboardLoading?'Читаем журнал просмотров и реакций.':'Нажмите «Обновить», чтобы повторить загрузку.')}</section>`;
 const t=data.totals||{};
 return heading+modes+error+dashboardMetrics([['Просмотрено историй',t.views,day?'Подтверждённые просмотры сегодня':'Подтверждённые просмотры за 24 часа'],['Уникальных авторов',t.authors,dashboardMode==='all'?'Без повторов между аккаунтами':'С подтверждёнными просмотрами'],['Отправлено реакций',t.reactions,day?'Подтверждённые реакции сегодня':'Подтверждённые реакции за 24 часа'],['Историй без подтверждения',t.unconfirmed_stories,'В общий счётчик просмотров не входят']])+`<p class='field-hint'>У одного автора бывает несколько историй. Неопределённые попытки занимают лимит, пока не истечёт 24 часа.${t.unconfirmed_reactions?' Реакций без подтверждения: '+number(t.unconfirmed_reactions)+'.':''}</p>`+dashboardChart(data.series)+`<section class='dashboard-accounts'><div class='section-top'><h2>${dashboardMode==='all'?'Аккаунты':'Текущий аккаунт'} <span class='muted'>${number(data.accounts.length)}</span></h2></div>${data.accounts.length?`<div class='dashboard-account-grid'>${data.accounts.map(dashboardAccountCard).join('')}</div>`:`<section class='card'>${empty('account','Аккаунт не подключён','Подключите аккаунт, чтобы отслеживать его работу.',button('go-account','Аккаунты','primary'))}</section>`}</section>${data.future_records?`<p class='notice warning'>Найдены записи с будущим временем: ${number(data.future_records)}. Они исключены из графика, но сохранены в расчёте лимитов. Проверьте время сервера.</p>`:''}`;
}
async function loadDashboard(force=false){
 if(expireDashboardDay()&&page==='overview')render();
 if(!dashboardFeatures()||!server||!authenticated||page!=='overview')return;
 if(Date.now()<Math.max(dashboardRetryAt,pollRetryAt)||(!force&&(dashboardLoading||Date.now()<dashboardNextRead)))return;
 const request=++dashboardRequest,epoch=accountEpoch,slot=accountSlot,mode=dashboardMode;
 dashboardLoading=true;dashboardError='';dashboardNextRead=Date.now()+30000;render();
 const current=()=>request===dashboardRequest&&epoch===accountEpoch&&mode===dashboardMode;
 try{
  if(mode==='task'){
   const q=new URLSearchParams({offset:String(dashboardOffset),search:dashboardSearch});
   const choices=await api('/api/dashboard/tasks?'+q);if(!current())return;
   if(choices.active_account!==slot||!Array.isArray(choices.tasks))throw new Error('Список заданий не соответствует выбранному аккаунту.');
   dashboardTasks=choices;
   if(!dashboardTaskKey&&choices.tasks.length)dashboardTaskKey=choices.tasks[0].kind+':'+choices.tasks[0].id;
   if(dashboardTaskKey){
    const [kind,...parts]=dashboardTaskKey.split(':'),identifier=parts.join(':');
    const report=await api('/api/dashboard/tasks/'+encodeURIComponent(kind)+'/'+encodeURIComponent(identifier));if(!current())return;
    if(report.active_account!==slot||report.period!=='lifetime')throw new Error('Статистика задания не соответствует выбранному аккаунту.');
    dashboardTaskData=report;
   }else dashboardTaskData=null;
  }else{
   const result=await api('/api/dashboard?scope='+mode);if(!current())return;
   if(![1,2].includes(result.version)||result.active_account!==slot||result.scope!==mode||!Array.isArray(result.accounts))throw new Error('Сервер вернул неполную статистику.');
   if(result.version===2&&(result.period!=='day'||result.timezone!=='Europe/Moscow'||!Number.isFinite(result.as_of)||!Number.isFinite(result.window_start)||!Number.isFinite(result.reset_at)||result.reset_at<=result.as_of||result.window_start>result.as_of))throw new Error('Сервер вернул неверный период статистики.');
   if(result.period==='day'&&dashboardData?.window_start!==result.window_start)dashboardHour=Math.min(23,Math.max(0,Math.floor((result.as_of-result.window_start)/3600)));
   dashboardData=result;dashboardObservedAt=Date.now();scheduleDashboardMidnight();
  }
  if(current())dashboardUpdated=Date.now();
 }catch(err){
  if(!current())return;
  if(err.code!=='ACCOUNT_CHANGED'&&err.code!=='READ_SUPERSEDED'){
   dashboardError=err.message||'Не удалось загрузить статистику.';
   if(err.status===429)dashboardRetryAt=Date.now()+Math.max(30000,err.retryAfter||30000);
   if(mode==='task'&&err.status===404){dashboardTaskData=null;dashboardTaskKey='';}
  }
 }finally{if(current()){dashboardLoading=false;if(page==='overview')render();}}
}
async function setDashboardMode(mode){if(!['all','account','task'].includes(mode)||!dashboardFeatures())return;clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;dashboardObservedAt=0;dashboardMode=mode;dashboardRequest++;dashboardData=null;dashboardTaskData=null;dashboardLoading=false;dashboardUpdated=0;dashboardNextRead=0;dashboardError='';await loadDashboard(true);}
function overview(){if(dashboardFeatures())return dashboardPage();if(taskFeatures())return taskOverview();
 return title('ZAVOD 2.1','Всё под контролем',state.account?esc(state.account.name)+' · аккаунт '+accountSlot:'Подключите аккаунт, чтобы начать.',button('refresh','Обновить','light','','refresh'))+`<div class='metrics'><section class='metric'><span>Сохранено пользователей</span><strong>${number(state.stats.people)}</strong></section><section class='metric'><span>С историями</span><strong>${number(state.stats.active)}</strong></section><section class='metric'><span>Просмотров за 24 ч</span><strong>${number(state.stats.views_24h)}<small> / ${state.view_limit_24h}</small></strong></section></div><div class='quick-actions'>${button('go-sources','Чаты','light','','chat')}${button('go-audience','Пользователи','light','','people')}${button('go-account',state.account?'Настройки аккаунта':'Подключить аккаунт','primary','','account')}</div><p class='policy-note'>Автор с Premium — просмотр. Без Premium — просмотр и 👍. Если статус определить не удалось, только просмотр.</p><section class='card'><div class='section-top'><h2>Последние задания</h2><button type='button' class='text-btn' data-tab='jobs'>Все задания</button></div>${state.jobs.length?state.jobs.slice(0,3).map(jobCard).join(''):empty('jobs','Заданий пока нет','Добавьте чаты или пользователей и найдите активные истории.')}</section>`;
}
function sourceCard(s){
 const busy=['queued','running','waiting','paused'].includes(s.scan_status);
 return `<article class='source-card'><div class='source-icon'>${icon('chat')}</div><div class='source-info'><h3>${esc(s.title)}</h3><p>${esc(s.ref)}</p><div class='source-meta'><span>${s.mode==='authors'?'Авторы сообщений':'Участники группы'}</span><span>До ${number(s.max_users)} человек</span><span>В сохранённой аудитории: ${number(s.collected)}</span>${s.scan_status?`${jobTag(s.scan_status)}`:''}</div>${s.scan_message?`<p class='source-note'>${esc(s.scan_message)}</p>`:''}</div><div class='source-actions'>${button('scan-source',busy?'В очереди':'Парсить и смотреть','primary small',`data-id='${esc(s.id)}' ${busy?'disabled':''}`,'search')}${button('source-people','Аудитория','light small',`data-id='${esc(s.id)}'`)}<button type='button' class='round-btn' data-action='delete-source' data-id='${esc(s.id)}' aria-label='Удалить чат'>${icon('trash')}</button></div></article>`;
}
function sourcesPage(){if(managementOnly())return managementNotice()+button('go-account','Открыть профиль','light');if(taskFeatures())return taskFilesPage();return title('ИСТОЧНИКИ АУДИТОРИИ','Ваши чаты',`Добавьте группу вручную или загрузите до ${chatFileLimit()} чатов из файла.`,`<div class='page-actions'>${button('import-chats','Загрузить файл','primary','','cloud')}${button('add-source','Добавить чат','light','','plus')}</div>`)+(state.sources.length?`<p class='list-count'>Чатов: ${number(state.sources.length)}</p>`+state.sources.map(sourceCard).join(''):`<section class='card'>${empty('chat','Добавьте чаты для сбора','Загрузите TXT/CSV со списком групп или укажите один чат вручную.',button('import-chats','Загрузить файл с чатами','light','','cloud'))}</section>`)+`<div class='notice'>${icon('info')}<span>Каждые 5 пользователей с историями сразу переходят к просмотру. В конце чата обрабатывается и остаток. Временная аудитория удаляется после обработки; сохранённые вручную люди остаются. Если список участников скрыт, можно собрать авторов доступных сообщений. Аккаунт должен иметь доступ к переписке. Приватность историй учитывается при проверке.</span></div>`;}
function audiencePage(){if(managementOnly())return managementNotice()+button('go-account','Открыть профиль','light');
 const pending=peopleImportStatus();
 return title('ЛЮДИ И ИХ ИСТОРИИ','Аудитория','Добавьте людей по юзернейму или выберите собранных из чатов.',`<div class='page-actions'>${button('go-sources','Чаты','light','','chat')}${button('import-people','Загрузить список','primary','','cloud')}${button('export','Скачать CSV','light','','download')}</div>`)+
 `<section class='card people-add-card'><h2>Добавить пользователя</h2><p>Укажите @username или t.me/username. Проверим пользователя и его доступные истории.</p><form id='people-add-form'><input type='hidden' name='request_id' value='${crypto.randomUUID()}'><div class='people-add-row'><label class='field'><span>Юзернейм пользователя</span><input name='username' placeholder='@username' required maxlength='200' autocomplete='off' autocapitalize='off' spellcheck='false' ${state.account?'':'disabled'}></label><button class='btn primary' type='submit' ${state.account?'':'disabled'}>${icon('plus')}Добавить</button></div><div id='people-add-error' class='inline-error' role='alert'></div></form>${state.account?`<p class='file-import-note'>Для нескольких пользователей нажмите «Загрузить список». Проверка идёт в очереди, просмотр историй запускается отдельно.</p>`:`<p class='file-import-note'>Сначала подключите Telegram-аккаунт во вкладке «Аккаунт».</p>`}</section>`+
 `<div id='people-import-status'>${pending}</div>`+
 `<div class='toolbar'><div class='search-box'>${icon('search')}<input id='people-search' aria-label='Поиск по аудитории' placeholder='Имя, username или ID' value='${esc(search)}' autocomplete='off'></div><select id='source-filter' class='filter-select' aria-label='Источник пользователей'><option value=''>Все источники</option><option value='manual' ${source==='manual'?'selected':''}>Добавленные по юзернейму</option>${state.sources.map(s=>`<option value='${esc(s.id)}' ${source===s.id?'selected':''}>${esc(s.title)}</option>`).join('')}</select><div class='segmented' aria-label='Фильтр историй'><button class='segment ${activeOnly?'active':''}' data-action='filter-active'>С историями</button><button class='segment ${!activeOnly?'active':''}' data-action='filter-all'>Все</button></div></div><div id='audience-data'></div><div id='selection'></div>`;
}
function importPeople(){showDialog(dialogTitle('Пользователи из файла')+`<p>TXT или CSV, до 200 уникальных пользователей и 512 КБ. В TXT укажите один юзернейм на строку. В CSV можно использовать столбец username.</p><pre class='chat-file-example'>@first_user\nsecond_user\nhttps://t.me/third_user</pre><form id='people-file-form'><fieldset><input type='hidden' name='request_id' value='${crypto.randomUUID()}'><label class='field'><span>Файл со списком юзернеймов</span><input type='file' name='file' accept='.txt,.csv,text/plain,text/csv' required></label><p class='file-import-note'>${state.account?'Проверим каждого пользователя и его доступные истории. Повторы объединятся в общей аудитории. Несуществующие имена, боты и чаты будут пропущены с пояснениями в задании.':'Для проверки пользователей сначала подключите Telegram-аккаунт во вкладке «Аккаунт».'} Просмотр историй запускается отдельно.</p><div id='people-file-error' class='inline-error' role='alert'></div></fieldset><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button class='btn primary' type='submit' ${state.account?'':'disabled'}>Добавить и проверить</button></div></form>`);}
function peopleImportResult(r){showDialog(dialogTitle('Пользователи в очереди')+`<div class='import-result' role='status'><p><strong>Юзернеймов на проверку: ${number(r.valid)}.</strong></p><p>Повторов в файле: ${number(r.duplicates)}. Неверных записей: ${number(r.invalid_count)}.</p><p>Пользователи появятся в аудитории по мере проверки. Ход работы, пауза и причины пропуска доступны в разделе «Задания».</p>${r.replayed?'<p>Этот запрос уже принят. Повторное задание не создано.</p>':''}</div>${r.invalid_count?`<details class='import-errors' open><summary>Неверные записи в файле</summary><ul>${r.invalid_rows.map(row=>`<li>Строка ${row.line}: <code>${esc(row.value||'пустое поле')}</code><br>${esc(row.message)}</li>`).join('')}</ul>${r.invalid_count>r.invalid_rows.length?'<p>Показаны первые 20 ошибок.</p>':''}</details>`:''}<div class='dialog-actions'>${button('close-dialog','К аудитории','light')}${button('go-jobs','Открыть задания','primary')}</div>`);}
async function refreshImportedPeople(){
 page='audience';source='';search='';activeOnly=false;offset=0;selected.clear();
 try{await sync(false);}catch{toast('Список принят. Данные обновятся после восстановления связи.');}
 render();
}
function peopleImportStatus(){const pending=state.jobs.filter(j=>j.kind==='people_import'&&['queued','running','waiting','paused'].includes(j.status));return pending.length?`<div class='notice'>${icon('clock')}<span>Проверка юзернеймов: ${number(pending.length)} списков. Пользователи появятся здесь по мере обработки.</span>${button('go-jobs','Открыть задания','light small')}</div>`:'';}
function renderPeople(){
 const status=document.querySelector('#people-import-status');if(status)status.innerHTML=peopleImportStatus();
 const el=document.querySelector('#audience-data');if(!el)return;
 el.innerHTML=people.length?`<div class='table-wrap'><table class='people-table'><thead><tr><th><input type='checkbox' id='select-page' aria-label='Выбрать доступных на странице' ${people.filter(p=>p.stories_count).every(p=>selected.has(p.user_id))?'checked':''}></th><th>Пользователь</th><th>Истории</th><th class='desktop-only'>Проверено</th><th>Просмотров</th></tr></thead><tbody>${people.map(p=>`<tr><td><input type='checkbox' data-person='${esc(p.user_id)}' aria-label='Выбрать ${esc(p.name)}' ${selected.has(p.user_id)?'checked':''} ${!p.stories_count?'disabled':''}></td><td><div class='person-name'><span class='avatar'>${esc(initials(p.name))}</span><div><strong>${esc(p.name)}</strong><small>${p.username?'@'+esc(p.username):'ID '+esc(p.user_id)}</small></div></div></td><td>${p.stories_count?`<span class='tag ready'>${p.stories_count} активн.</span>`:`<span class='muted'>Нет</span>`}</td><td class='desktop-only muted'>${esc(date(p.checked_at))}</td><td class='muted'>${number(p.viewed_count)}${p.unconfirmed_count?`<small class='uncertain-count'>Без подтверждения: ${number(p.unconfirmed_count)}</small>`:''}</td></tr>`).join('')}</tbody></table></div><div class='pagination'><span>${offset+1}–${offset+people.length} из ${number(totalPeople)}</span><div>${button('prev-page','Назад','light small',offset===0?'disabled':'')}${button('next-page','Далее','light small',offset+people.length>=totalPeople?'disabled':'')}</div></div>`:`<section class='card'>${empty('people',search?'Никого не нашли':activeOnly?'Активные истории ещё не найдены':'Аудитория пока пуста',search?'Попробуйте другое имя или username.':'Добавьте пользователя по юзернейму, загрузите список или запустите сбор из чата.',!search?button('go-sources','Перейти к чатам','light','','chat'):'')}</section>`;
 renderSelection();
}
function renderSelection(){const el=document.querySelector('#selection');if(el)el.innerHTML=selected.size?`<div class='selection-bar'><span>Выбрано: <strong>${number(selected.size)}</strong></span><div>${button('clear-selection','Снять','small')}${button('confirm-view','Смотреть истории','lime small','','play')}</div></div>`:'';}
function renderJobCard(j){
 if(j.kind==='channel_posts')return channelPostCard(j);
 const sourceRow=state.sources.find(s=>s.id===j.source_id);
 const scanning=j.kind==='scan',streaming=j.kind==='masslook',importing=j.kind==='people_import';
 const processed=importing?j.processed:j.checked;
 const heading=streaming?'Парсинг и просмотр':importing?'Добавление пользователей':scanning?'Только сбор и проверка':'Просмотр историй';
 return `<article class='job-card'><div class='job-head'><div class='job-title'><div class='source-icon'>${icon(importing?'people':scanning?'search':'eye')}</div><div><h3>${heading}</h3><small>${scanning||streaming?esc(sourceRow?.title||'Чат'):number(j.total)+' пользователей'} · ${esc(date(j.created_at))}</small></div></div>${jobTag(j.status)}</div>${(streaming||!j.total)&&j.status!=='done'?(!jobsPaused()&&j.status==='running'?activityBar(heading):''):jobProgress(heading,j.status==='done'?(j.total||1):processed,j.total||1,j.status)}<div class='job-summary'><span>${importing?'Обработано '+number(j.processed)+' из '+number(j.total):streaming?'Проверено: '+number(j.checked)+' · С историями: '+number(j.found):scanning&&j.phase==='gather'?'Собрано '+number(j.collected)+' человек':'Проверено '+number(j.checked)+' из '+number(j.total)}</span><span>${scanning||importing?'С историями: '+number(j.found):'Подтверждено просмотров: '+number(j.viewed)}</span></div>${!scanning&&!importing?`<div class='batch-counts'><span>Авторов просмотрено: ${j.viewed&&!j.viewed_users?'нет старых данных':number(j.viewed_users)}</span><span>Реакций: ${number(j.reacted)}</span>${streaming?`<span>${j.batch_size===1?'Истории смотрим сразу':'В пачке: '+number(j.batch_pending)+' / 5'}</span>`:''}${j.unconfirmed?`<span class='uncertain-count'>Попыток без подтверждения: ${number(j.unconfirmed)}</span>`:''}</div>`:''}${scanning?"<p class='job-note'>Это задание собирает аудиторию и проверяет истории. Просмотр в нём не запускался.</p>":''}${importing?`<div class='batch-counts'><span>Новых: ${number(j.added)}</span><span>В аудитории: ${number(j.collected)}</span><span>Повторов: ${number(j.duplicate_users)}</span><span>Пропущено: ${number(j.rejected)}</span></div>`:''}<p class='job-note'>${esc(switchAffects(j.status)?'Включена общая пауза.':j.message||'Ожидает выполнения.')}${j.status==='waiting'&&j.next_run>Date.now()/1000?' До '+esc(date(j.next_run))+'.':''}</p>${importing&&j.import_errors?.length?`<details class='import-errors'><summary>Причины пропуска (${number(j.rejected)})</summary><ul>${j.import_errors.map(row=>`<li><code>${esc(row.ref)}</code>: ${esc(row.message)}</li>`).join('')}</ul>${j.rejected>j.import_errors.length?'<p>Показаны первые 20 ошибок.</p>':''}</details>`:''}${['queued','running','waiting','paused','failed'].includes(j.status)?`<div class='job-controls'>${['paused','failed'].includes(j.status)?button('job-resume','Продолжить','light small',`data-id='${esc(j.id)}'`,'play'):button('job-pause','Пауза','light small',`data-id='${esc(j.id)}'`,'pause')}${button('job-cancel','Остановить','light small',`data-id='${esc(j.id)}'`,'stop')}</div>`:''}${state.task_delete_version===1?`<div class='job-controls'>${deletionButton('job',j.id)}</div>`:''}</article>`;
}
function eventsView(max=20){return state.events.length?state.events.slice(0,max).map(e=>`<div class='event'><i class='event-mark ${esc(e.level)}'></i><div><p>${esc(e.message)}</p><time>${esc(date(e.created_at))}</time></div></div>`).join(''):empty('clock','Ничего не пропущено','Подключения, результаты и паузы Telegram будут записаны здесь.');}
function importBatchCard(b){
 const active=(b.queued||0)+(b.running||0)+(b.waiting||0),resumable=(b.paused||0)+(b.failed||0),finished=(b.done||0)+(b.failed||0)+(b.cancelled||0);
 return `<section class='card import-batch'><div class='section-top'><h2>Сбор из файла · ${number(b.total)} чатов</h2><small>${esc(date(b.created_at))}</small></div>${jobProgress('Чатов обработано',finished,b.total,b.running?'running':'')}<div class='batch-counts'><span>Готово: ${number(b.done)}</span><span>В очереди: ${number(b.queued)}</span><span>В работе: ${number(b.running)}</span><span>Ожидание: ${number(b.waiting)}</span><span>Пауза: ${number(b.paused)}</span><span>Ошибки: ${number(b.failed)}</span></div>${active||resumable?`<div class='job-controls'>${active?button('import-pause','Пауза всего импорта','light small',`data-id='${esc(b.id)}'`,'pause'):''}${resumable?button('import-resume','Продолжить импорт','light small',`data-id='${esc(b.id)}'`,'play'):''}${button('import-cancel','Остановить импорт','light small',`data-id='${esc(b.id)}'`,'stop')}</div>`:''}</section>`;
}
function jobsPage(){if(managementOnly())return managementNotice()+button('go-account','Открыть профиль','light');
 if(taskFeatures())return tasksPage();
 const counts=state.job_counts||{};
 return title('ФОНОВАЯ РАБОТА','Задания',state.free_mode?'После сна сервера очередь восстановится. Для непрерывной работы при закрытом телефоне нужен сервер без сна.':'После запуска можно закрыть страницу — сервер продолжит работу.',button('refresh','Обновить','light','','refresh'))+`${workSchedulePanel()}${reactionPacingPanel()}<div class='queue-summary'><span>В очереди: ${number(counts.queued)}</span><span>В работе: ${number(counts.running)}</span><span>Готово: ${number(counts.done)}</span><span>Ошибки: ${number(counts.failed)}</span></div>${(state.source_imports||[]).map(importBatchCard).join('')}<div class='bottom-grid'><section>${state.jobs.length?state.jobs.slice(0,jobsShown).map(jobCard).join('')+`<div class='pagination'><span>Показано ${Math.min(jobsShown,state.jobs.length)} из ${state.jobs.length}</span>${jobsShown<state.jobs.length?button('more-jobs','Показать ещё','light'):''}</div>`:`<div class='card'>${empty('jobs','Очередь пуста','Начните со сбора аудитории из одного чата.',button('go-sources','Выбрать чат','light','','chat'))}</div>`}</section><details class='card journal'><summary>Журнал событий</summary>${eventsView()}</details></div>`;
}

function chatFileLimit(){return Number.isInteger(state.max_file_chats)&&state.max_file_chats>0?state.max_file_chats:200;}
function deletionButton(kind,id){return state.task_delete_version===1?button(kind+'-delete','Удалить','light small',`data-id='${esc(id)}'`,'trash'):'';}
function confirmTaskDeletion(kind,id){
 if(state.task_delete_version!==1)throw new Error('Дождитесь обновления модуля удаления заданий.');
 const item=(kind==='task'?state.masslook_tasks:state.jobs)?.find(x=>x.id===id);
 if(!item)throw new Error('Задание уже изменилось. Обновите список.');
 const active=['queued','running','waiting','paused'].includes(item.status);
 showDialog(dialogTitle('Удалить задание из списка?')+`<p><strong>${esc(item.name||'Задание')}</strong></p><p>Карточка исчезнет со всех экранов. ${active?'Выполнение будет остановлено; уже отправленный запрос сможет завершиться. ':''}Учёт просмотров, реакций и неизвестных результатов сохранится.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('confirm-task-delete',active?'Остановить и удалить':'Удалить','danger',`data-id='${esc(id)}' data-kind='${kind}' data-slot='${accountSlot}' data-epoch='${accountEpoch}'`,'trash')}</div>`);
}
function taskFeatures(){return state.task_version===3;}
function taskEntries(){return [...(state.masslook_tasks||[]).map(item=>({kind:'task',item})),...(state.jobs||[]).map(item=>({kind:'job',item}))];}
function taskKey(kind,id){return kind+':'+id;}
function taskMatches(item){if(switchAffects(item.status))return taskFilter==='all'||taskFilter==='waiting';return taskFilter==='all'||(taskFilter==='active'?['queued','running'].includes(item.status):taskFilter==='waiting'?['waiting','paused'].includes(item.status):taskFilter==='done'?['done','cancelled'].includes(item.status):item.status==='failed');}
function pruneTaskSelection(){const keys=new Set(taskEntries().map(({kind,item})=>taskKey(kind,item.id)));for(const key of selectedTaskCards)if(!keys.has(key))selectedTaskCards.delete(key);}
function visibleTaskEntries(){return [...(state.masslook_tasks||[]).filter(taskMatches).map(item=>({kind:'task',item})),...(state.jobs||[]).filter(taskMatches).slice(0,jobsShown).map(item=>({kind:'job',item}))];}
function selectionBox(kind,item){
 if(state.task_bulk_version!==1||page!=='jobs')return '';
 const key=taskKey(kind,item.id);
 return `<label class='task-select'><input type='checkbox' data-action='toggle-task' data-key='${esc(key)}' aria-label='Выбрать ${esc(item.name||'задание')}' ${selectedTaskCards.has(key)?'checked':''}><span>Выбрать</span></label>`;
}
function reactionReport(stats,key){
 if(state.reaction_report_version!==1)return '';
 const rows=Object.entries(stats||{}).filter(([name,count])=>state.reaction_reason_labels?.[name]&&Number.isInteger(count)&&count>0);
 return `<details class='reaction-report' data-keep='${esc(key)}'><summary>Реакции: решения и результаты</summary>${rows.length?`<dl>${rows.map(([name,count])=>`<div><dt>${esc(state.reaction_reason_labels[name])}</dt><dd>${number(count)}</dd></div>`).join('')}</dl>`:`<p class='muted'>Причины появятся при дальнейшей обработке. Старые решения не восстанавливаются задним числом.</p>`}<small>Решения считаются по авторам, результаты — по реакциям. У одного автора может быть несколько историй.</small></details>`;
}
function decorateTaskCard(html,kind,item){
 const reads=kind==='task'||['scan','masslook','view','people_import'].includes(item.kind),reactions=kind==='task'||['masslook','view'].includes(item.kind);
 const metrics=reads&&state.chat_report_version===1&&(item.tracked_runs||item.metrics_started_at)?`<p class='task-read-metrics'>Поисковых запросов: ${number(item.query_count)} · Проверок из кэша: ${number(item.cache_hits)} · В работе: ${number(Math.round((item.work_ms||0)/1000))} сек.</p>`:'';
 return html.replace(/(<article[^>]*>)/,'$1'+selectionBox(kind,item)).replace('</article>',metrics+(reactions?reactionReport(item.reaction_stats,taskKey(kind,item.id)+':reactions'):'')+'</article>');
}
function jobCard(item){return decorateTaskCard(renderJobCard(item),'job',item);}
function masslookTaskCard(item){return decorateTaskCard(renderMasslookTaskCard(item),'task',item);}
function bulkTaskBar(){
 if(state.task_bulk_version!==1)return '';
 pruneTaskSelection();
 return `<section class='task-tools card'><label class='field'><span>Показать задания</span><select id='task-status-filter' aria-label='Фильтр заданий'>${[['all','Все'],['active','Работают и в очереди'],['waiting','Ожидают и на паузе'],['done','Завершены'],['failed','С ошибками']].map(([v,label])=>`<option value='${v}' ${taskFilter===v?'selected':''}>${label}</option>`).join('')}</select></label><div class='bulk-actions' role='group' aria-label='Действия с выбранными заданиями'><strong role='status'>Выбрано: ${number(selectedTaskCards.size)}</strong>${button('select-visible-tasks','Выбрать показанные','light small')}${button('clear-task-selection','Снять выбор','light small',selectedTaskCards.size?'':'disabled')}${button('bulk-pause','На паузу','light small',selectedTaskCards.size?'':'disabled','pause')}${button('bulk-delete','Удалить','danger small',selectedTaskCards.size?'':'disabled','trash')}</div></section>`;
}
function confirmBulk(action){
 if(state.task_bulk_version!==1)throw new Error('Дождитесь обновления группового управления.');
 pruneTaskSelection();
 const entries=taskEntries().filter(({kind,item})=>selectedTaskCards.has(taskKey(kind,item.id)));
 if(!entries.length||entries.length>100)throw new Error('Выберите от 1 до 100 карточек.');
 const token=crypto.randomUUID();pendingBulk={token,action,slot:accountSlot,epoch:accountEpoch,items:entries.map(({kind,item})=>({kind,id:item.id}))};
 showDialog(dialogTitle(action==='delete'?'Удалить выбранные задания?':'Приостановить выбранные задания?')+`<p>Аккаунт ${accountSlot}. Карточек: <strong>${number(entries.length)}</strong>.</p><ul class='bulk-preview'>${entries.slice(0,5).map(({item})=>`<li>${esc(item.name||item.message||'Задание')}</li>`).join('')}${entries.length>5?'<li>И ещё '+number(entries.length-5)+'</li>':''}</ul><p>${action==='delete'?'Карточки исчезнут с экрана. Учёт просмотров, реакций и неизвестных результатов сохранится.':'Дальнейшие шаги активных заданий остановятся до вашего продолжения. Завершённые задания сохранят своё состояние.'} Уже отправленный запрос сможет завершиться.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('confirm-bulk',action==='delete'?'Остановить и удалить':'На паузу',action==='delete'?'danger':'primary',`data-token='${token}'`)}</div>`);dialog.dataset.bulkToken=token;
}
const accountSettings=(()=>{
 let pending=null,busy=false,request=0;
 const current=p=>pending===p&&p.epoch===accountEpoch&&p.slot===accountSlot&&dialog.open&&dialog.dataset.settings===p.token;
 const allowed=(p,a)=>p.enabled!==true||!a.blocked;
 function summary(p){
  const s=p.settings,parts=[];
  if(p.kind==='discovery')parts.push(`Поиск: ${number(s.hour_limit)} в час, ${number(s.day_limit)} в сутки; кэш ${number(s.cache_seconds)} сек.`);
  else{
   if(s)parts.push(`Реакции: ${number(s.minute_limit)} в минуту, ${number(s.hour_limit)} в час; интервал ${number(s.interval_seconds)} сек.`);
   parts.push(p.enabled===true?'Автореакции включатся.':p.enabled===false?'Автореакции выключатся.':'Включение автореакций останется прежним.');
  }
  return parts.join(' ');
 }
 function rows(p){
  const query=p.search.trim().toLocaleLowerCase('ru');
  const visible=p.accounts.filter(a=>`${a.slot} ${a.name} ${a.username||''}`.toLocaleLowerCase('ru').includes(query));
  return visible.length?visible.map(a=>`<label class='settings-account-row ${allowed(p,a)?'':'unavailable'}'><input type='checkbox' data-settings-slot='${a.slot}' data-settings-token='${p.token}' ${p.selected.has(a.slot)?'checked':''} ${allowed(p,a)?'':'disabled'}><span><strong>${a.slot}. ${esc(a.name)}</strong><small>${a.username?'@'+esc(a.username)+' · ':''}${a.blocked?'Действует защитная пауза':a.reactions_enabled?'Автореакции включены':'Автореакции выключены'}</small>${!allowed(p,a)?'<small>Включение недоступно до снятия защиты.</small>':''}</span></label>`).join(''):'<p class="field-hint">Аккаунты не найдены.</p>';
 }
 function paint(p,updateRows=true){
  if(!current(p))return;
  const list=document.getElementById('settings-account-list'),count=document.getElementById('settings-selected-count'),apply=document.getElementById('settings-apply');
  if(list&&updateRows)list.innerHTML=rows(p);
  if(count)count.textContent='Выбрано: '+p.selected.size+' из '+p.accounts.length;
  if(apply)apply.disabled=busy||!p.selected.size;
 }
 async function open(spec){
  if(!online())return;
  if(state.account_settings_version!==1)throw new Error('Дождитесь обновления выбора аккаунтов.');
  if(busy){toast('Дождитесь завершения сохранения.');return;}
  const p={...spec,settings:spec.settings?Object.freeze({...spec.settings}):null,token:crypto.randomUUID(),epoch:accountEpoch,slot:accountSlot,accounts:[],selected:new Set(),search:''};
  const seq=++request;pending=p;
  showDialog(dialogTitle('К каким аккаунтам применить?')+activityBar('Загружаем аккаунты'));
  dialog.dataset.settings=p.token;
  try{
   const result=await api('/api/accounts/settings');
   if(seq!==request||!current(p))return;
   const seen=new Set();
   p.accounts=(result.accounts||[]).filter(a=>Number.isInteger(a.slot)&&a.slot>=1&&a.slot<=accountLimit()&&typeof a.user_id==='string'&&/^[0-9]{1,24}$/.test(a.user_id)&&!seen.has(a.slot)&&seen.add(a.slot)).map(a=>({...a}));
   if(p.accounts.some(a=>a.slot===p.slot&&allowed(p,a)))p.selected.add(p.slot);
   showDialog(dialogTitle('К каким аккаунтам применить?')+`<p class='settings-summary'>${esc(summary(p))}</p><p class='field-hint'>Изменения получат только отмеченные аккаунты. Остальные сохранят свои настройки.</p><fieldset id='settings-choices'><label class='field'><span>Поиск аккаунта</span><input id='settings-account-search' type='search' placeholder='Имя, username или номер' autocomplete='off'></label><div class='settings-selection-tools'>${button('settings-all','Выбрать все','light small',`data-token='${p.token}'`)}${button('settings-none','Снять выбор','light small',`data-token='${p.token}'`)}</div><p id='settings-selected-count' role='status' aria-live='polite'>Выбрано: ${p.selected.size} из ${p.accounts.length}</p><div id='settings-account-list' class='settings-account-list'>${rows(p)}</div></fieldset><p class='field-hint'>Расход бюджета и обязательные паузы сохраняются.</p><div id='settings-result' role='status' aria-live='polite'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('settings-apply','Применить к выбранным','primary',`id='settings-apply' data-token='${p.token}' ${p.selected.size?'':'disabled'}`)}</div>`);
   dialog.dataset.settings=p.token;
  }catch(err){if(current(p)){pending=null;showDialog(dialogTitle('Не удалось загрузить аккаунты')+`<p role='alert'>${esc(err.message)}</p><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);}}
 }
 async function action(action,target){
  const p=pending;if(!p||!current(p)||target.dataset.token!==p.token||busy)return;
  if(action==='settings-all'){p.accounts.filter(a=>allowed(p,a)).forEach(a=>p.selected.add(a.slot));paint(p);return;}
  if(action==='settings-none'){p.selected.clear();paint(p);return;}
  if(action!=='settings-apply'||!p.selected.size)return;
  const accounts=p.accounts.filter(a=>p.selected.has(a.slot)&&allowed(p,a));
  if(!accounts.length)return;
  const body={targets:accounts.map(a=>({slot:a.slot,user_id:a.user_id}))};
  if(p.settings)body.settings={...p.settings};
  if(p.kind==='reactions'&&typeof p.enabled==='boolean')body.enabled=p.enabled;
  busy=true;target.disabled=true;
  const choices=document.getElementById('settings-choices'),status=document.getElementById('settings-result');
  if(choices)choices.disabled=true;
  if(status)status.innerHTML=activityBar('Сохраняем настройки выбранных аккаунтов');
  try{
   const result=await api('/api/accounts/settings/'+p.kind,{method:'POST',body});
   let refreshed=true;try{await sync();}catch{refreshed=false;}
   const text=`Сохранено: ${number(result.applied)}. Пропущено: ${number(result.skipped)}. Ошибок: ${number(result.failed)}.`;
   if(!current(p)){toast(text);return;}
   const details=(result.results||[]).filter(r=>r.status!=='applied').map(r=>`<li>Аккаунт ${esc(r.slot)}: ${esc(r.message)}</li>`).join('');
   pending=null;
   showDialog(dialogTitle('Настройки применены')+`<p role='status'>${text}</p>${details?`<ul class='settings-outcomes'>${details}</ul>`:''}${refreshed?'':"<p class='notice'>Настройки сохранены. Обновите панель, чтобы увидеть текущее состояние.</p>"}<div class='dialog-actions'>${button('close-dialog','Закрыть','primary')}</div>`);
  }catch(err){
   if(!current(p))return;
   // A lost reply is never an instruction to replay the write automatically.
   pending=null;
   showDialog(dialogTitle('Проверьте сохранение настроек')+`<p role='alert'>${esc(err.message||'Ответ сервера не получен.')}</p><p>Часть настроек могла сохраниться. Проверьте состояние аккаунтов перед повторным применением.</p><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);
  }finally{busy=false;if(target.isConnected)target.disabled=false;}
 }
 function change(target){
  const p=pending;if(!p||!current(p)||busy||target.dataset.settingsToken!==p.token)return;
  const slot=Number(target.dataset.settingsSlot),account=p.accounts.find(a=>a.slot===slot);
  if(!account||!allowed(p,account))return;
  target.checked?p.selected.add(slot):p.selected.delete(slot);paint(p,false);
 }
 function search(value){const p=pending;if(p&&current(p)&&!busy){p.search=String(value);paint(p);}}
 function clear(){pending=null;request++;delete dialog.dataset.settings;}
 return {open,action,change,search,clear};
})();

function discoveryPanel(){
 const d=state.discovery;if(state.discovery_version!==1||!d||!state.account)return '';
 const s=d.settings||{};
 return `<section class='card discovery-card'><div class='quota-heading'><strong>Бюджет поиска · аккаунт ${accountSlot}</strong>${icon('search')}</div><div class='quota-counts'><span>Запросов за час: <b>${number(d.hour_used)} / ${number(s.hour_limit)}</b>${quotaMeter('Поиск за час',d.hour_used,s.hour_limit)}</span><span>За сутки: <b>${number(d.day_used)} / ${number(s.day_limit)}</b>${quotaMeter('Поиск за сутки',d.day_used,s.day_limit)}</span><span>Кэш пустых проверок: <b>${number(s.cache_seconds)} сек.</b></span></div>${d.next_available_at?`<p class='notice' role='status'>Бюджет поиска исчерпан. Автоматическое продолжение после ${esc(date(d.next_available_at))}.</p>`:''}<details data-keep='discovery-settings'><summary>Настроить поиск</summary><form id='discovery-form'><fieldset><div class='pacing-grid'><label class='field'><span>Запросов в час</span><input name='hour_limit' type='number' min='1' max='3000' step='1' value='${esc(s.hour_limit)}' required inputmode='numeric'></label><label class='field'><span>Запросов в сутки</span><input name='day_limit' type='number' min='1' max='10000' step='1' value='${esc(s.day_limit)}' required inputmode='numeric'></label><label class='field'><span>Кэш, секунд</span><input name='cache_seconds' type='number' min='0' max='600' step='1' value='${esc(s.cache_seconds)}' required inputmode='numeric'></label></div><p class='field-hint'>Учитываются попытки поисковых запросов, а не люди. Несколько людей могут проверяться одним запросом. Учёт начинается с этого обновления; при потере ответа попытка остаётся в бюджете. Окна скользящие, с точностью до минуты; настройки не обнуляют расход. Кэш 0 — выключен. Новая история может обнаружиться после истечения кэша. Внутренние бюджеты не гарантируют отсутствие ограничений Telegram.</p><div id='discovery-error' class='inline-error' role='alert'></div><button class='btn primary' type='submit'>${state.account_settings_version===1?'Выбрать аккаунты':'Сохранить бюджет поиска'}</button></fieldset></form></details></section>`;
}
async function showChatReport(sort='yield',offset=0){
 if(state.chat_report_version!==1)throw new Error('Дождитесь обновления отчётов.');
 const request=++chatReportRequest,slot=accountSlot,epoch=accountEpoch;
 showDialog(dialogTitle('Сравнение чатов')+`<div role="status">${activityBar("Загружаем результаты…")}</div>`);dialog.dataset.chatReport=String(request);
 let data;
 try{data=await api('/api/reports/chats?'+new URLSearchParams({sort,offset:String(offset),limit:'25'}));}
 catch(error){
  if(dialog.open&&dialog.dataset.chatReport===String(request)&&epoch===accountEpoch)
   showDialog(dialogTitle('Сравнение чатов')+`<p role="alert" class="inline-error">${esc(error.message||'Не удалось получить отчёт.')}</p>`);
  return;
 }
 if(request!==chatReportRequest||dialog.dataset.chatReport!==String(request)||slot!==accountSlot||epoch!==accountEpoch||!dialog.open)return;
 const options=[['yield','Доля проверок с историями'],['checks','Количество проверок'],['repeats','Повторные проверки из кэша'],['queries','Поисковые запросы'],['errors','Ошибки чатов'],['time','Время обработки']];
 showDialog(dialogTitle('Сравнение чатов')+`<p>Аккаунт ${slot}. Чатов в истории: ${number(data.total)}.</p><label class='field'><span>Сортировать по</span><select id='chat-report-sort'>${options.map(([v,label])=>`<option value='${v}' ${v===sort?'selected':''}>${label}</option>`).join('')}</select></label><p class='field-hint'>${esc(data.metrics_note)}</p><div class='chat-report-list'>${data.rows.length?data.rows.map(r=>`<article class='chat-report-row'><strong>${esc(r.ref)}</strong><div class='batch-counts'><span>Проверок: ${number(r.checked)}</span><span>С историями: ${number(r.found)} (${number(r.story_percent)}%)</span><span>Запусков: ${number(r.runs)}</span><span>Ошибок: ${number(r.errors)}</span></div><p>${r.tracked_runs?`Поисковых запросов: ${number(r.query_count)} · Из кэша: ${number(r.cache_hits)} · В работе: ${number(Math.round(r.work_ms/1000))} сек.${r.checks_per_minute!=null?' · Темп в работе: '+number(r.checks_per_minute)+' проверок/мин.':''}`:'Новые метрики для этого чата ещё не собирались.'}</p></article>`).join(''):'<p>Результаты появятся после обработки чатов.</p>'}</div><div class='pagination'><span>${data.total?offset+1:0}–${offset+data.rows.length} из ${number(data.total)}</span><div>${button('report-page','Назад','light small',`data-sort='${esc(sort)}' data-offset='${Math.max(0,offset-25)}' ${offset?'':'disabled'}`)}${button('report-page','Далее','light small',`data-sort='${esc(sort)}' data-offset='${offset+25}' ${offset+data.rows.length<data.total?'':'disabled'}`)}</div></div><div class='dialog-actions'>${button('export-chat-report','Скачать CSV','light',`data-sort='${esc(sort)}'`,'download')}${button('close-dialog','Закрыть','light')}</div>`);
}
async function downloadChatReport(sort){
 const slot=accountSlot,epoch=accountEpoch;
 const stop=beginActivity('/api/reports/chats.csv',false,{});try{
 const response=await fetch('/api/reports/chats.csv?'+new URLSearchParams({sort}),{credentials:'same-origin',headers:{'X-Story-Account':String(slot)}});
 if(epoch!==accountEpoch)throw scopeChanged();if(!response.ok)throw new Error('Не удалось скачать отчёт.');
 const blob=await response.blob();if(epoch!==accountEpoch)throw scopeChanged();
 const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='zavod-account-'+slot+'-chats.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
 }finally{stop?.();}
}
function viewLimit(){return Number.isInteger(state.view_limit_24h)&&state.view_limit_24h>0?state.view_limit_24h:200;}
function budgetUsed(){return state.view_budget?.used??state.stats.views_24h;}
function reactionPolicyText(){if(safetyFeatures()&&!state.account_safety?.reactions_enabled)return 'Автореакции выключены. Просмотр выполняется без отправки реакций.';if(state.reaction_policy_version>=4)return 'Без Premium — каждый автор; с Premium — каждый третий Premium-автор. Не более одной реакции автору за 24 часа; смотрим все доступные истории. Эмодзи чередуются. Неизвестный статус Premium — только просмотр.';if(state.reaction_policy_version>=3)return 'Без Premium — реакция всегда. С Premium — примерно 33%: каждому третьему Premium-автору с подтверждённым просмотром. Счётчик Premium отдельный для каждого аккаунта. Эмодзи чередуются: ❤️, 🔥, 👏, 🎉. Неизвестный статус Premium — только просмотр.';return state.reaction_policy_version>=2?'Без Premium — реакция всегда. Каждому второму автору в потоке — ❤️, 🔥, 👏 или 🎉 по очереди; остальным без Premium — 👍. Неизвестный статус Premium — только просмотр.':'Автор с Premium — только просмотр; без Premium — просмотр и 👍.';}
function reactionPacingPanel(){
 const p=state.reaction_pacing;if(state.reaction_pacing_version!==1||!p||!state.account)return '';
 const s=p.settings||{},enabled=!!state.account_safety?.reactions_enabled,waitUntil=Math.max(p.next_available_at||0,p.day_next_available_at||0);
 return `<section class='card pacing-card'><div class='quota-heading'><strong>Автореакции · аккаунт ${accountSlot}</strong>${button('safety-reactions',enabled?'Выключить':'Включить','light small',`${safetyBlocked()&&state.account_settings_version!==1?'disabled':''} data-enabled='${enabled?'false':'true'}'`)}</div><p><strong>${enabled?'Включены':'Выключены'}</strong> · одна реакция автору за 24 часа.</p><div class='quota-counts'><span>Попыток за минуту: <b>${number(p.minute_used)} / ${number(s.minute_limit)}</b>${quotaMeter('Реакции за минуту',p.minute_used,s.minute_limit)}</span><span>За час: <b>${number(p.hour_used)} / ${number(s.hour_limit)}</b>${quotaMeter('Реакции за час',p.hour_used,s.hour_limit)}</span><span>За сутки: <b>${number(p.day_used)} / ${number(p.day_limit||state.reaction_limit_24h||777)}</b>${quotaMeter('Реакции за сутки',p.day_used,p.day_limit||state.reaction_limit_24h||777)}</span><span>Интервал: <b>${number(p.effective_interval)} сек.</b></span></div>${waitUntil?`<p class='notice' role='status'>${p.day_next_available_at===waitUntil?'Суточный лимит попыток реакций.':p.reason==='telegram'?'Обязательная пауза Telegram.':'Ожидание темпа реакций аккаунта.'} Автоматическое продолжение после ${esc(date(waitUntil))}.</p>`:''}${p.adaptive_multiplier>1?`<p class='notice warning'>После FloodWait интервал увеличен в ${number(p.adaptive_multiplier)} раза. Темп будет восстанавливаться ступенями по 15 минут, до ${esc(date(p.adaptive_until))}.</p>`:''}<details><summary>Настроить темп реакций</summary><form id='reaction-pacing-form'><fieldset><div class='pacing-grid'><label class='field'><span>Попыток в минуту</span><input name='minute_limit' type='number' min='1' max='30' required value='${esc(s.minute_limit)}'></label><label class='field'><span>Попыток в час</span><input name='hour_limit' type='number' min='1' max='777' required value='${esc(s.hour_limit)}'></label><label class='field'><span>Интервал, секунд</span><input name='interval_seconds' type='number' min='1' max='300' required value='${esc(s.interval_seconds)}'></label></div><p class='field-hint'>Общие ограничения для всех заданий аккаунта. Это настройки ZAVOD, а не гарантированные безопасные нормы Telegram. Обязательная пауза Telegram и ручные паузы заданий сохраняются.</p>${state.account_settings_version===1?`<label class='field'><span>Автореакции для выбранных аккаунтов</span><select name='reactions_enabled'><option value='keep'>Не менять включение</option><option value='on'>Включить</option><option value='off'>Выключить</option></select></label>`:''}<div id='reaction-pacing-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>${state.account_settings_version===1?'Выбрать аккаунты':'Сохранить темп'}</button></fieldset></form></details></section>`;
}
function scheduleDate(stamp,zone){if(!stamp)return '—';try{return new Intl.DateTimeFormat('ru-RU',{timeZone:zone,day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'}).format(stamp*1000);}catch{return date(stamp);}}
function scheduleRow(w={start:'',end:''}){return `<div class='schedule-row'><label class='field'><span>С</span><input type='time' name='window_start' value='${esc(w.start)}' aria-label='Начало интервала'></label><label class='field'><span>До</span><input type='time' name='window_end' value='${esc(w.end)}' aria-label='Конец интервала'></label>${button('schedule-remove','Удалить','light small','','trash')}</div>`;}
function workSchedulePanel(){
 const w=state.work_schedule;if(state.work_schedule_version!==1||!w||!state.account)return '';
 const c=w.settings||{},windows=c.intervals?.length?c.intervals:[{start:'11:00',end:'15:00'},{start:'19:00',end:'23:30'}];
 const zones=[['Europe/Moscow','Москва'],['UTC','UTC'],['Europe/Berlin','Берлин'],['Asia/Tbilisi','Тбилиси'],['Asia/Almaty','Алматы'],['Asia/Yekaterinburg','Екатеринбург'],['Asia/Novosibirsk','Новосибирск'],['Asia/Vladivostok','Владивосток']];
 if(c.timezone&&!zones.some(z=>z[0]===c.timezone))zones.push([c.timezone,c.timezone]);
 const status=w.invalid?'Расписание требует исправления. Задания ожидают.':w.allowed?(c.mode==='always'?'Круглосуточно':w.closes_at?`Рабочий интервал до ${scheduleDate(w.closes_at,c.timezone)}`:'Работа по интервалам разрешена'):`Вне рабочего времени. Следующее окно: ${scheduleDate(w.next_open_at,c.timezone)}`;
 return `<section class='card schedule-card'><div class='quota-heading'><strong>Время работы · аккаунт ${accountSlot}</strong>${icon('clock')}</div><p role='status'>${esc(status)} · ${esc(c.timezone||'Europe/Moscow')}</p><details><summary>Настроить расписание</summary><form id='work-schedule-form'><fieldset><div class='pacing-grid'><label class='field'><span>Режим</span><select name='mode' id='work-schedule-mode'><option value='always' ${c.mode==='always'?'selected':''}>Круглосуточно</option><option value='intervals' ${c.mode==='intervals'?'selected':''}>По интервалам</option></select></label><label class='field'><span>Часовой пояс</span><select name='timezone'>${zones.map(([key,label])=>`<option value='${esc(key)}' ${key===c.timezone?'selected':''}>${esc(label)} · ${esc(key)}</option>`).join('')}</select></label></div><div id='schedule-intervals' ${c.mode==='always'?'hidden':''}><div id='schedule-windows'>${windows.map(scheduleRow).join('')}</div>${button('schedule-add','Добавить интервал','light small','','plus')}<p class='field-hint'>До 8 интервалов ежедневно. Например, 11:00–15:00 и 19:00–23:30. Конец раньше начала — переход через полночь. Пересечения объединяются.</p></div><p class='field-hint'>Расписание действует на очередь поиска, просмотров, реакций и переноса постов. Начатый шаг завершится безопасно, следующие дождутся окна. Ручные паузы, ограничения аккаунта и ожидания Telegram сохраняются. Проверка статуса и поданная апелляция работают отдельно.</p>${state.free_mode?`<p class='field-hint'>Расписание действует, пока сервер запущен. После сна или перезапуска пропущенные интервалы не догоняются.</p>`:''}<div id='work-schedule-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>Сохранить расписание</button></fieldset></form></details></section>`;
}
function apiSetupGuide(){return `<details class='api-setup-guide'><summary>Свои API ID и API Hash · инструкция для телефона</summary><ol><li>Откройте <a href='https://my.telegram.org' target='_blank' rel='noopener noreferrer'>my.telegram.org</a> в браузере телефона и войдите в свой аккаунт Telegram.</li><li>Откройте «API development tools», заполните форму приложения. Для названия можно использовать ZAVOD 2.1.</li><li>Скопируйте API ID и API Hash в поля «Свои API ID и API Hash» при новом подключении аккаунта в ZAVOD.</li></ol><p>Получение параметров бесплатно. Параметры вводятся в форме ZAVOD; отправлять их в чат не нужно. Текущие сессии автоматически не меняются.</p><p>Собственный API ID требуется по <a href='https://core.telegram.org/api/terms' target='_blank' rel='noopener noreferrer'>правилам Telegram</a>; это не гарантия отсутствия ограничений.</p></details>`;}
function quotaSummary(){
 const q=state.view_budget;if(!q)return '';
 return `<section class='card quota-card' aria-label='Суточный лимит аккаунта'><div class='quota-heading'><strong>Квота аккаунта за 24 часа</strong><span>${number(q.used)} / ${number(q.limit)}</span></div>${quotaMeter('Истории за сутки',q.used,q.limit)}<div class='quota-counts'><span>Подтверждено: <b>${number(q.confirmed)}</b></span><span>Историй без подтверждения: <b>${number(q.unconfirmed)}</b></span><span>Осталось: <b>${number(q.remaining)}</b></span></div><p>Общая для всех заданий этого аккаунта. Карточки ниже показывают результаты отдельных заданий. Неподтверждённые истории занимают место до истечения 24 часов, но не засчитываются в просмотры.</p></section>`;
}
function taskOverview(){
 const tasks=state.masslook_tasks||[],active=jobsPaused()?0:tasks.filter(t=>['queued','running','waiting'].includes(t.status)).length;
 return title('ZAVOD 2.1','Масслукинг',state.account?`${esc(state.account.name)} · аккаунт ${accountSlot}`:'Подключите аккаунт, чтобы создать задание.',button('new-task','Создать задание','primary',state.account?'':'disabled','plus'))+`<div class='metrics'><section class='metric'><span>Активных заданий</span><strong>${number(active)}</strong></section><section class='metric'><span>Файлов с чатами</span><strong>${number(tasks.length)}</strong></section><section class='metric'><span>Учтено за 24 ч</span><strong>${number(budgetUsed())}<small> / ${number(viewLimit())}</small></strong></section></div><div class='quick-actions'>${button('go-jobs','Все задания','light','','jobs')}${button('go-channels','Каналы','light','','chat')}${button('go-account','Настройки аккаунта','light','','account')}</div>${quotaSummary()}<p class='policy-note'>Нашли активную историю — сразу смотрим. ${reactionPolicyText()}</p><div class='task-grid'>${tasks.length?tasks.slice(0,4).map(masslookTaskCard).join(''):`<section class='card'>${empty('jobs','Создайте первое задание','Дайте ему название и загрузите файл со своими чатами.',button('new-task','Создать задание','primary',state.account?'':'disabled','plus'))}</section>`}</div>`;
}
function taskFilesPage(){
 const tasks=state.masslook_tasks||[];
 return title('СПИСКИ ЧАТОВ','Чаты заданий','Каждый файл принадлежит своему заданию. Списки между заданиями не смешиваются.',button('new-task','Создать задание','primary',state.account?'':'disabled','plus'))+`<div class='task-grid'>${tasks.length?tasks.map(t=>`<article class='card task-file-card'><div class='source-icon'>${icon('chat')}</div><div><h3>${esc(t.name)}</h3><p>${esc(t.filename)}</p><small>${number(t.total)} чатов · ${jobLabel(t.status)}</small></div><div class='task-file-actions'>${button('task-chats','Открыть чаты','light small',`data-id='${esc(t.id)}'`)}${deletionButton('task',t.id)}</div></article>`).join(''):`<section class='card'>${empty('chat','Файлов пока нет','Создайте задание с TXT или CSV. У следующего задания будет свой файл.',button('new-task','Создать задание','primary',state.account?'':'disabled','plus'))}</section>`}</div>${state.sources.length?`<details class='card other-jobs'><summary>Ранее сохранённые чаты · ${number(state.sources.length)}</summary>${state.sources.map(sourceCard).join('')}</details>`:''}`;
}
function viewErrorNote(error){
 if(!error)return '';
 const messages={RPC_RESPONSE_DECODE:'Не удалось прочитать ответ Telegram. Запрос мог быть выполнен.',RPC_ACK_UNEXPECTED:'Telegram вернул неподдерживаемый ответ.',RPC_RESPONSE_TIMEOUT:'Не дождались ответа Telegram.',RPC_CONNECTION_LOST:'Соединение прервалось до подтверждения.',RPC_INTERRUPTED:'Запрос был прерван до подтверждения.'};
 return `<p class='notice warning task-view-error'><strong>Последняя ошибка просмотра:</strong> ${esc(messages[error.code]||'Telegram не подтвердил действие.')}<br><code>${esc(error.code)} · ${esc(error.exception_type)}</code><br><small>Диагностика: ${esc(error.diagnostic_id)}. Эта попытка не засчитана и не отправляется повторно.</small></p>`;
}
function renderMasslookTaskCard(t){
 const active=['queued','running','waiting'].includes(t.status),finished=(t.done||0)+(t.failed||0)+(t.cancelled||0);
 return `<article class='job-card masslook-task'><div class='job-head'><div class='job-title'><div class='source-icon'>${icon('jobs')}</div><div><h3>${esc(t.name)}</h3><small>${esc(t.filename)} · ${number(t.total)} чатов</small></div></div>${jobTag(t.status)}</div>${jobProgress('Чатов обработано',finished,t.total,t.status)}<div class='task-stats'><div><strong>${number(t.checked)}</strong><span>Проверено людей</span></div><div><strong>${number(t.found)}</strong><span>С историями</span></div><div><strong>${number(t.viewed)}</strong><span>Просмотров</span></div><div><strong>${number(t.reacted)}</strong><span>Реакций</span></div></div><div class='batch-counts'><span>Чатов готово: ${number(t.done)} / ${number(t.total)}</span>${t.failed?`<span>Ошибок чатов: ${number(t.failed)}</span>`:''}${t.unconfirmed?`<span class='uncertain-count'>Попыток без подтверждения: ${number(t.unconfirmed)}</span>`:''}${t.skipped_seen?`<span>Уже просмотрено ранее: ${number(t.skipped_seen)}</span>`:''}${t.skipped_unknown?`<span>Пропущено после прежней потери ответа: ${number(t.skipped_unknown)}</span>`:''}</div>${active&&t.current_chat?`<p class='task-current'>${icon('chat')}<span>${esc(t.current_chat)}</span></p>`:''}<p class='job-note'>${esc(switchAffects(t.status)?'Общая пауза. После «Пуска» задание продолжится с сохранённого места.':t.status==='paused'&&t.pause_reason==='manual'?'Задание на паузе. Нажмите «Продолжить», когда будете готовы.':t.status==='cancelled'?'Задание остановлено.':t.status==='done'?'Обработка файла завершена.':t.message||'Ждёт своей очереди на выбранном аккаунте.')}${!jobsPaused()&&t.status==='waiting'&&t.next_run>Date.now()/1000?' Продолжим автоматически после '+esc(date(t.next_run))+'.':''}</p>${viewErrorNote(t.last_view_error)}<div class='job-controls'>${button('task-chats','Чаты и результаты','light small',`data-id='${esc(t.id)}'`,'chat')}${active?button('task-pause','Пауза','light small',`data-id='${esc(t.id)}'`,'pause'):t.status==='paused'?button('task-resume','Продолжить','primary small',`data-id='${esc(t.id)}'`,'play'):''}${active||t.status==='paused'?button('task-cancel','Остановить','light small',`data-id='${esc(t.id)}'`,'stop'):''}${deletionButton('task',t.id)}</div></article>`;
}
function tasksPage(){
 const allTasks=state.masslook_tasks||[],tasks=allTasks.filter(taskMatches),other=(state.jobs||[]).filter(taskMatches);
 const reports=state.chat_report_version===1?button('chat-report','Сравнение чатов','light','','jobs'):'';
 return title('МАССЛУКИНГ','Задания',`Каждое задание — отдельный файл с чатами. Аккаунт ${accountSlot}.`,`<div class='page-actions'>${button('new-task','Создать задание','primary',state.account?'':'disabled','plus')}${reports}${button('refresh','Обновить','light','','refresh')}</div>`)+
 `${quotaSummary()}${workSchedulePanel()}${discoveryPanel()}${reactionPacingPanel()}${bulkTaskBar()}<p class='queue-summary'>Истории смотрим сразу после обнаружения. ${state.discovery_version===1?'Поиск учитывает бюджет запросов аккаунта и кратковременный кэш. Ожидания Telegram сохраняются.':'Поиск без искусственной задержки. Ожидание Telegram и суточных лимитов завершается автоматически.'}</p><div class='task-grid'>${tasks.length?tasks.map(masslookTaskCard).join(''):`<section class='card'>${empty('jobs',allTasks.length?'Нет заданий с таким статусом':'Создайте первое задание',allTasks.length?'Выберите другой фильтр.':`Укажите название и загрузите TXT или CSV — до ${chatFileLimit()} чатов в каждом задании.`,allTasks.length?'':button('new-task','Создать задание','primary',state.account?'':'disabled','plus'))}</section>`}</div>${(state.source_imports||[]).map(importBatchCard).join('')}${other.length?`<details class='card other-jobs' data-keep='other-jobs'><summary>Другие задания · ${number(other.length)}</summary>${other.slice(0,jobsShown).map(jobCard).join('')}${jobsShown<other.length?button('more-jobs','Показать ещё','light'):''}</details>`:''}<details class='card journal' data-keep='events'><summary>Журнал событий</summary>${eventsView()}</details>`;
}
function newMasslookTask(){
 if(!taskFeatures()){toast('Дождитесь обновления сервера.');return;}
 if(!state.account){toast('Сначала подключите аккаунт.');return;}
 showDialog(dialogTitle('Новое задание')+`<p>Задание выполнит аккаунт ${accountSlot}. Для каждого задания загрузите свой список чатов.</p><form id='masslook-task-form'><fieldset><input type='hidden' name='request_id' value='${crypto.randomUUID()}'><label class='field'><span>Название задания</span><input name='name' required maxlength='80' placeholder='Например: предприниматели' autocomplete='off'></label><label class='field'><span>Файл с чатами</span><input type='file' name='file' accept='.txt,.csv,text/plain,text/csv' required><small>До ${chatFileLimit()} чатов, TXT или CSV до 512 КБ. Одна ссылка или @username на строку.</small></label><label class='field'><span>Кого искать</span><select name='mode'><option value='members'>Участников группы</option><option value='authors'>Авторов доступных сообщений</option></select></label><details class='task-settings'><summary>Настройки обработки</summary><label class='field'><span>Лимит людей на один чат</span><input type='number' name='max_users' value='5000' min='1' max='5000' required inputmode='numeric'></label><label class='field'><span>Интервал между просмотрами, секунд</span><input type='number' name='delay' value='5' min='5' max='300' required inputmode='numeric'><small>Поиск идёт без дополнительной паузы. Найденную историю смотрим сразу; ограничения Telegram учитываются автоматически.</small></label></details><div id='masslook-task-error' class='inline-error' role='alert'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button class='btn primary' type='submit'>Создать и запустить</button></div></fieldset></form>`);
}
async function showTaskChats(id,offset=0){
 const request=++taskDetailsRequest,task=(state.masslook_tasks||[]).find(t=>t.id===id);
 showDialog(dialogTitle(task?.name||'Чаты задания')+`<div role="status">${activityBar("Загружаем результаты…")}</div>`);dialog.dataset.task=id;
 let result;
 try{result=await api(`/api/masslook/tasks/${encodeURIComponent(id)}?offset=${offset}&limit=50`);}
 catch(error){
  if(dialog.open&&dialog.dataset.task===id&&taskDetailsRequest===request)
   showDialog(dialogTitle(task?.name||'Чаты задания')+`<p role="alert" class="inline-error">${esc(error.message||'Не удалось получить отчёт.')}</p>`);
  return;
 }
 if(request!==taskDetailsRequest||!dialog.open||dialog.dataset.task!==id)return;
 dialog.innerHTML=`<div class='dialog-inner'>${dialogTitle(task?.name||'Чаты задания')}<div class='task-chat-list'>${result.chats.map(c=>`<article class='task-chat-row'><div><code>${esc(c.ref)}</code>${jobTag(c.status)}</div><p>Проверено ${number(c.checked)} · С историями ${number(c.found)} · Просмотров ${number(c.viewed)}</p><small>${esc(c.message||'Ожидает своей очереди.')}</small>${viewErrorNote(c.last_view_error)}</article>`).join('')}</div><div class='pagination'><span>${result.total?offset+1:0}–${offset+result.chats.length} из ${number(result.total)}</span><div>${button('task-chats','Назад','light small',`data-id='${esc(id)}' data-offset='${Math.max(0,offset-50)}' ${offset===0?'disabled':''}`)}${button('task-chats','Далее','light small',`data-id='${esc(id)}' data-offset='${offset+50}' ${offset+result.chats.length>=result.total?'disabled':''}`)}</div></div></div>`;
}

function channelPostCard(j){
 const names={forwarded:'Перенесено',skipped:'Пропущено',uncertain:'Без подтверждения'};
 return `<article class='job-card'><div class='job-head'><div class='job-title'><div class='source-icon'>${icon('chat')}</div><div><h3>Публикации канала</h3><small>${esc(j.channel_title)} · ${esc(date(j.created_at))}</small></div></div>${jobTag(j.status)}</div>${jobProgress('Публикаций обработано',j.checked,j.total,j.status)}<div class='job-summary'><span>Обработано ${number(j.checked)} из ${number(j.total)} ссылок</span><span>Перенесено: ${number(j.published)}</span></div><div class='batch-counts'><span>Сообщений: ${number(j.published_messages)}</span><span>Пропущено: ${number(j.rejected)}</span><span>Без подтверждения: ${number(j.unconfirmed)}</span></div><p class='job-note'>${esc(j.message||'Ожидает переноса.')}</p>${j.uncertain_post?"<p class='notice warning'>Проверьте последний пост в Telegram. При продолжении он будет пропущен без повторной пересылки.</p>":''}${j.post_results?.length?`<details class='post-results'><summary>Результаты по ссылкам</summary><ul>${j.post_results.map(r=>`<li><strong>${names[r.status]||'Результат'}</strong><code>${esc(r.link)}</code><span>${esc(r.message)}</span></li>`).join('')}</ul></details>`:''}${['queued','running','waiting','paused','failed'].includes(j.status)?`<div class='job-controls'>${['paused','failed'].includes(j.status)?button('job-resume','Продолжить','light small',`data-id='${esc(j.id)}'`,'play'):button('job-pause','Пауза','light small',`data-id='${esc(j.id)}'`,'pause')}${button('job-cancel','Остановить','light small',`data-id='${esc(j.id)}'`,'stop')}</div>`:''}</article>`;
}
function workspaceFeatures(){return state.workspace_version===1;}
function usernameTools(scope){
 if(!workspaceFeatures())return "<p class='field-hint'>Проверка доступности username ожидает обновления сервера.</p>";
 return `<div class='username-tools'>${button('check-username','Проверить доступность','light small',`data-scope='${scope}'`,'search')}<span class='username-result' role='status' aria-live='polite'></span></div>`;
}
async function checkUsername(target){
 if(!online())return;
 if(!workspaceFeatures()){toast('Проверка username ожидает обновления сервера.');return;}
 const form=target.closest('form'),field=form?.elements.username,result=form?.querySelector('.username-result');
 if(!field||!result)return;
 const value=field.value,epoch=accountEpoch,probe=crypto.randomUUID();
 form.dataset.usernameProbe=probe;target.disabled=true;result.dataset.state='checking';result.innerHTML=activityBar('Проверяем в Telegram…');
 try{
  const d=await api('/api/account/username/check',{method:'POST',body:{username:value,scope:target.dataset.scope,channel_id:form.dataset.channel||''}});
  if(!form.isConnected||epoch!==accountEpoch||field.value!==value||form.dataset.usernameProbe!==probe)return;
  result.textContent=d.username_check.message;result.dataset.state=d.username_check.available?'available':d.username_check.status;
 }catch(err){
  if(form.isConnected&&epoch===accountEpoch&&field.value===value&&form.dataset.usernameProbe===probe){result.textContent=[err.message,err.hint].filter(Boolean).join(' ');result.dataset.state='error';}
 }finally{if(target.isConnected)target.disabled=false;}
}
function profileSections(){
 const headings={name:'Имя и фамилия',username:'Username',about:'Описание аккаунта',channel:'Канал в профиле',photo:'Аватарка'};
 return profileForms().replace(/<form id='profile-([a-z]+)-form'[\s\S]*?<\/form>/g,(html,kind)=>`<details class='profile-fold' ${kind==='username'?'open':''}><summary>${headings[kind]||'Профиль'}</summary>${html}</details>`);
}
function profileAvatar(){return state.account?.has_avatar?`<img src='/api/account/profile/photo?account=${accountSlot}&v=${esc(state.account.photo_revision)}' alt='Текущая аватарка'>`:esc(initials(state.account?.name));}
function profileForms(){
 const a=state.account,disabled=profileLoading||profileBusy||!a.profile_loaded;
 return `<div class='profile-forms'>
 <form id='profile-name-form' class='profile-form'><fieldset ${disabled?'disabled':''}><h3>Имя и фамилия</h3><div class='field-row'><label class='field'><span>Имя</span><input name='first_name' value='${esc(a.first_name)}' maxlength='64' required autocomplete='given-name'></label><label class='field'><span>Фамилия</span><input name='last_name' value='${esc(a.last_name)}' maxlength='64' autocomplete='family-name'><small>Можно оставить пустой.</small></label></div><div id='profile-name-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>Сохранить имя</button><span class='profile-saved' role='status'></span></fieldset></form>
 <form id='profile-username-form' class='profile-form'><fieldset ${disabled?'disabled':''}><h3>Username</h3><label class='field'><span>Имя пользователя</span><input name='username' value='${esc(a.username)}' maxlength='33' placeholder='@username' autocapitalize='off' autocomplete='off' spellcheck='false'><small>5–32 латинские буквы, цифры или _. Пустое поле удалит username.</small></label><div id='profile-username-error' class='inline-error' role='alert'></div>${usernameTools('profile')}<button type='submit' class='btn primary'>Сохранить username</button><span class='profile-saved' role='status'></span></fieldset></form>
 <form id='profile-about-form' class='profile-form'><fieldset ${disabled?'disabled':''}><h3>Описание аккаунта</h3><label class='field'><span>Био</span><textarea name='about' maxlength='${a.is_premium?140:70}' rows='3' placeholder='Описание профиля'>${esc(a.about)}</textarea><small>До ${a.is_premium?140:70} символов. Пустое поле удалит описание.</small></label><div id='profile-about-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>Сохранить описание</button><span class='profile-saved' role='status'></span></fieldset></form>
 <form id='profile-channel-form' class='profile-form'><fieldset ${disabled?'disabled':''}><h3>Канал в профиле</h3><p>${a.personal_channel?'Сейчас: '+esc(a.personal_channel.title||a.personal_channel.username):'Канал не закреплён'}</p><label class='field'><span>Свой публичный канал</span><input name='ref' value='${esc(a.personal_channel?.username?'@'+a.personal_channel.username:'')}' placeholder='@my_channel' autocapitalize='off' autocomplete='off' spellcheck='false'><small>Укажите канал, которым владеет этот аккаунт. Пустое поле открепит его.</small></label><div id='profile-channel-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>Сохранить канал</button><span class='profile-saved' role='status'></span></fieldset></form>
 <form id='profile-photo-form'  class='profile-form'><fieldset ${disabled?'disabled':''}><h3>Аватарка</h3><div class='avatar-upload'><span id='avatar-preview' class='avatar'>${profileAvatar()}</span><label class='field'><span>Выберите фото из галереи</span><input name='file' type='file' accept='image/jpeg,image/png,image/webp' required><small>JPG, PNG или WebP до 5 МБ, от 160 × 160 пикселей. Сохраняется квадрат по центру фотографии.</small></label></div><div id='profile-photo-error' class='inline-error' role='alert'></div><button type='submit' class='btn primary'>Сохранить аватарку</button><span class='profile-saved' role='status'></span></fieldset></form></div>`;
}
function showError(el,err){
 if(!el||err.code==='ACCOUNT_CHANGED')return;
 el.replaceChildren();
 const message=document.createElement('strong');message.textContent=err.message;el.append(message);
 if(err.stageLabel){const stage=document.createElement('p');stage.textContent='Этап: '+err.stageLabel;el.append(stage);}
 if(err.hint){const hint=document.createElement('p');hint.textContent=err.hint;el.append(hint);}
 if(err.freezeUntil){const deadline=document.createElement('p');deadline.textContent='Telegram указал срок до возможного удаления аккаунта: '+new Intl.DateTimeFormat('ru-RU',{dateStyle:'medium',timeStyle:'short',timeZone:'Europe/Moscow'}).format(new Date(err.freezeUntil*1000))+' (МСК). Это не дата разморозки.';el.append(deadline);}
 if(err.appealUrl){try{const url=new URL(err.appealUrl);if(url.protocol==='https:'&&['telegram.org','www.telegram.org','t.me'].includes(url.hostname)){const link=document.createElement('a');link.href=url.href;link.textContent='Открыть апелляцию Telegram';link.target='_blank';link.rel='noopener noreferrer';el.append(link);}}catch{}}
 if(err.code){const code=document.createElement('small');code.textContent='Код: '+err.code;el.append(code);}
 if(err.diagnosticId){const diagnostic=document.createElement('small');diagnostic.textContent='Диагностика: '+err.diagnosticId;el.append(diagnostic);}
}
function updateProfileHeader(){
 const a=state.account;if(!a)return;
 const name=document.getElementById('profile-current-name'),username=document.getElementById('profile-current-username');
 if(name)name.textContent=a.name;if(username)username.textContent=a.username?'@'+a.username:'ID '+a.user_id;
 document.querySelectorAll('[data-profile-avatar]').forEach(el=>el.innerHTML=profileAvatar());
 const mini=document.querySelector('.account-mini strong');if(mini)mini.textContent=a.name;
 const miniAvatar=document.querySelector('.account-mini .avatar');if(miniAvatar)miniAvatar.innerHTML=profileAvatar();
}
function lockProfileForms(value){document.querySelectorAll('.profile-form fieldset').forEach(el=>el.disabled=value);const refresh=document.querySelector('[data-action="refresh-profile"]');if(refresh)refresh.disabled=value;document.querySelectorAll('#channel-create-form fieldset,.channel-username-form fieldset').forEach(el=>el.disabled=value);lockAccountPicker();}
async function refreshProfile(){
 if(!state.account||profileBusy||profileLoading||state.fleet_safety?.held)return;
 const epoch=accountEpoch;profileLoading=true;lockProfileForms(true);
 const loading=document.getElementById('profile-loading');if(loading)loading.innerHTML=activityBar('Проверяем профиль…');
 const error=document.getElementById('profile-error');if(error)error.textContent='';
 try{const d=await api('/api/account/profile');state.account=d.account;if(page==='account'){render();}}
 catch(err){if(page==='account')showError(document.getElementById('profile-error'),err);else toast(err.message);}
 finally{if(epoch===accountEpoch){profileLoading=false;if(page==='account'){updateGeneratorPanel();lockProfileForms(!state.account?.profile_loaded);const label=document.getElementById('profile-loading');if(label)label.textContent='';}}}
}

function accountCards(){
 const accounts=connectedAccounts();if(!accounts.length)return '';
 return `<details class='account-list' data-keep='account-list'><summary>Подключённые аккаунты · ${number(accounts.length)}</summary><div class='account-cards'>${accounts.map(a=>`<button type='button' class='account-card ${Number(a.slot)===accountSlot?'active':''}' data-action='select-account' data-slot='${Number(a.slot)}' aria-pressed='${Number(a.slot)===accountSlot}' ${accountWrites||profileBusy?'disabled':''}><span class='avatar'>${esc(initials(a.name))}</span><span><strong>${esc(a.name)}</strong><small>№ ${Number(a.slot)}${a.username?' · @'+esc(a.username):''}</small></span><span class='account-row-status'>${Number(a.slot)===accountSlot?'Выбран':'Открыть'}</span>${icon(Number(a.slot)===accountSlot?'check':'account')}</button>`).join('')}</div></details>`;
}


const channelTitleEmojis=['🥺','🫪','😸','🔥','😻','🥰','😇','😈','😎','😘','🤩','✨','💜','🩷','🫶','💫','💕','🫧','🌙','🌸','🦋'];
// Match the profile generator: a Latin name stem and four random bytes in hex.
const channelUsernameStems=['alina','anna','maria','eva','sofia','daria','vika','polina','alisa','kira','valeria','milana','liza','nika','katya','nastya','elena','galina','olga','irina','natalya','tanya','sveta','yulia','nadya','lyuda','lyuba','vera'];
function generatedChannelValue(field){
 const choose=values=>values[crypto.getRandomValues(new Uint32Array(1))[0]%values.length];
 if(field==='title'){
  const first=choose(channelTitleEmojis),second=choose(channelTitleEmojis.filter(emoji=>emoji!==first));
  return (first+second).repeat(5);
 }
 const suffix=Array.from(crypto.getRandomValues(new Uint8Array(4)),value=>value.toString(16).padStart(2,'0')).join('');
 return choose(channelUsernameStems)+'_'+suffix;
}
function generateChannelField(target){
 const name=target.dataset.channelGenerate;
 if(!['title','username'].includes(name))return;
 const form=target.closest('#channel-create-form'),field=form?.elements[name];
 if(!form?.isConnected||!field||form.querySelector('fieldset')?.disabled)return;
 field.readOnly=target.checked;
 if(target.checked)field.value=generatedChannelValue(name);
 if(name==='username'){
  delete form.dataset.usernameProbe;
  const result=form.querySelector('.username-result');
  if(result){result.textContent='';delete result.dataset.state;}
 }
}
function postImportFields(){
 if(managementOnly())return '';
 if(!workspaceFeatures())return "<p class='field-hint'>Перенос начальных публикаций станет доступен после обновления сервера.</p>";
 return `<div class='post-import-fields'><h3>Начальные публикации</h3><label class='field'><span>Ссылки на существующие посты — необязательно</span><textarea name='post_links' maxlength='8000' rows='4' placeholder='https://t.me/channel/123&#10;https://t.me/channel/124' autocapitalize='off' autocomplete='off' spellcheck='false'></textarea><small>До 20 ссылок, по одной на строку. Альбом переносится целиком; ?single — только указанное сообщение. Источники должны быть доступны выбранному аккаунту.</small></label><label class='check-field'><input name='hide_author' type='checkbox'><span>Пересылать без указания автора</span></label><p class='field-hint'>Если галочка выключена, сохраняется источник пересылки. Защищённые от пересылки публикации будут пропущены.</p></div>`;
}
function channelForms(){
 const disabled=profileLoading||profileBusy||!state.account;
 const channels=state.channels||[];
 return `<div class='channels-layout'><details class='card channel-create-panel' id='channel-create-panel' ${channels.length?'':'open'}><summary>${icon('plus')}Создать канал</summary>${state.channel_management_version===2?`<div class='page-actions'>${button('channel-sync','Проверить мои каналы в Telegram','light small','','refresh')}</div>`:''}<p class='form-intro'>Канал создаётся от аккаунта ${accountSlot}. Ссылки на посты можно добавить сразу.</p><form id='channel-create-form'><fieldset ${disabled?'disabled':''}><input type='hidden' name='request_id' value='${crypto.randomUUID()}'><label class='field'><span>Название канала</span><input name='title' maxlength='128' required placeholder='Мой канал'></label><label class='check-field'><input id='channel-auto-title' name='auto_title' type='checkbox' data-channel-generate='title'><span>Сгенерировать автоматически название</span></label><label class='field'><span>Публичный username</span><input name='username' minlength='5' maxlength='33' required placeholder='@my_channel' autocapitalize='off' autocomplete='off' spellcheck='false'><small>5–32 символа, первая — латинская буква.</small></label><label class='check-field'><input id='channel-auto-username' name='auto_username' type='checkbox' data-channel-generate='username'><span>Сгенерировать автоматически юзернейм</span></label>${usernameTools('channel')}<label class='field'><span>Описание канала</span><textarea name='about' maxlength='255' rows='3' placeholder='О чём этот канал'></textarea></label>${postImportFields()}<label class='check-field'><input name='pin' type='checkbox' checked><span>Закрепить в профиле аккаунта ${accountSlot}</span></label><div id='channel-create-error' class='inline-error' role='alert'></div><button class='btn primary' type='submit'>Создать канал</button></fieldset></form></details><section class='card owned-channels'><div class='section-top'><h2>Созданные каналы</h2><span class='tag'>${number(channels.length)}</span></div>${channels.length?channels.map(c=>`<article class='owned-channel'><div class='owned-channel-heading'><span class='source-icon'>${icon('chat')}</span><div><h3>${esc(c.title)}</h3><p>${c.username?'@'+esc(c.username):'Username не установлен'}</p></div></div><details class='channel-edit'><summary>Изменить username</summary><form class='channel-username-form' data-channel='${esc(c.id)}'><fieldset ${disabled?'disabled':''}><label class='field'><span>Username канала</span><input name='username' value='${esc(c.username||'')}' minlength='5' maxlength='33' required autocapitalize='off' autocomplete='off'></label>${usernameTools('channel')}<div class='inline-error' role='alert'></div><button type='submit' class='btn light small'>Сохранить username</button></fieldset></form></details>${button('pin-created-channel','Закрепить в профиле','light small',`data-id='${esc(c.id)}' ${!c.username?'disabled':''}`)}</article>`).join(''):empty('chat','Каналов пока нет','Создайте первый канал в форме рядом.')}</section></div>`;
}
function channelsPage(){
 return title('КАНАЛЫ','Каналы',state.account?`${esc(state.account.name)} · аккаунт ${accountSlot}`:'Выберите подключённый аккаунт.')+(state.account?channelForms():`<section class='card'>${empty('account','Нужен Telegram-аккаунт','Подключите аккаунт или выберите его в верхней панели.',button('go-account','Открыть аккаунты','primary'))}</section>`);
}


function channelResult(result){
 const c=result.channel||{};
 showDialog(dialogTitle('Канал создан')+`<div class='import-result' role='status'><p><strong>${esc(c.title)}</strong></p>${c.username?`<p>@${esc(c.username)}</p>`:''}<p>${result.pinned?'Закреплён в профиле.':'Канал не закреплён в профиле.'}</p>${result.posts_total?`<p>Ссылок в очереди переноса: <strong>${number(result.posts_total)}</strong>. Подтверждения и ошибки появятся в заданиях.</p>`:''}${result.warning?`<p class='warning'>${esc(result.warning)}</p>`:''}${result.replayed?'<p>Повторный канал не создан.</p>':''}</div><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}${result.posts_job_id?button('go-jobs','Открыть перенос постов','primary'):''}</div>`);
}

function proxySection(){
 const current=state.proxy,rows=[...proxyData.rows];
 if(current&&!rows.some(p=>p.id===current.id))rows.unshift(current);
 return `<div class='section-top'><h2>Прокси · аккаунт ${accountSlot}</h2>${button('add-proxy','Добавить прокси','light small','','plus')}</div><p class='form-intro'>Список общий, подключение выбирается для каждого аккаунта отдельно. Количество прокси не ограничено. Можно настроить до импорта tdata.</p><form id='proxy-assignment-form'><div class='proxy-assignment'><label class='field'><span>Подключение аккаунта ${accountSlot}</span><select name='proxy_id' aria-label='Прокси выбранного аккаунта'><option value='' ${!current?'selected':''}>Без прокси · прямое подключение</option>${rows.map(p=>`<option value='${esc(p.id)}' ${current?.id===p.id?'selected':''} ${!p.allow_shared&&p.assigned_slots?.some(slot=>slot!==accountSlot)?'disabled':''}>${esc(p.label)} · ${esc(p.host)}:${p.port}${p.assigned_slots?.length?' · аккаунты '+p.assigned_slots.join(', '):''}</option>`).join('')}</select></label><button type='submit' class='btn primary'>Применить</button></div><div class='inline-error' role='alert'></div></form><p class='file-import-note'>${current?'Выбран: '+esc(current.label)+'. При недоступности прокси задание покажет ошибку подключения.':'Выбрано прямое подключение.'} По умолчанию 1 прокси = 1 аккаунт. Общий доступ включается в настройках конкретного прокси.</p><details class='proxy-registry'><summary>Список прокси${proxyData.loaded?' · '+number(proxyData.total):''}</summary><div class='proxy-list'>${proxyData.rows.map(p=>`<article class='proxy-row'><div><strong>${esc(p.label)}</strong><small>${p.protocol==='http'?'HTTP CONNECT':'SOCKS5'} · ${esc(p.host)}:${p.port}${p.has_auth?' · с паролем':''}</small><small>${p.assigned_slots?.length?'Аккаунты: '+p.assigned_slots.join(', '):'Свободен'}${p.allow_shared?' · общий доступ разрешён':''}</small></div><div class='proxy-actions'>${button('edit-proxy','Изменить','light small',`data-id='${esc(p.id)}'`)}${button('delete-proxy','Удалить','light small',`data-id='${esc(p.id)}' ${p.assigned_slots?.length?'disabled':''}`)}</div></article>`).join('')||'<p class="muted">Прокси пока не добавлены.</p>'}</div><div class='page-actions'>${button('refresh-proxies','Обновить список','light small')}${proxyData.rows.length<proxyData.total?button('more-proxies','Показать ещё','light small'):''}</div></details>`;
}
async function loadProxies(append=false){
 if(!server||!authenticated)return;
 const request=++proxyRequest,epoch=accountEpoch;
 const data=await api('/api/proxies?offset='+(append?proxyData.rows.length:0)+'&limit=50');
 if(request!==proxyRequest||epoch!==accountEpoch)return;
 const rows=append?[...proxyData.rows,...data.proxies]:data.proxies;
 proxyData={rows:[...new Map(rows.map(p=>[p.id,p])).values()],total:data.total,loaded:true};state.proxy=data.selected;
 const section=document.getElementById('proxy-section');if(section)section.innerHTML=proxySection();
}
function proxyDialog(proxy=null){
 showDialog(dialogTitle(proxy?'Изменить прокси':'Добавить прокси')+`<p>SOCKS5 или HTTP CONNECT с публичным адресом. Логин и пароль хранятся зашифрованно.</p>${proxy?.has_auth?"<p class='file-import-note'>При смене адреса, порта или типа укажите логин и пароль заново либо отметьте их удаление. При смене логина повторите пароль.</p>":''}<form id='proxy-form' ${proxy?`data-proxy='${esc(proxy.id)}'`:''}><fieldset><label class='field'><span>Название</span><input name='label' maxlength='80' value='${esc(proxy?.label||'')}' placeholder='Прокси для аккаунта ${accountSlot}'></label><label class='field'><span>Тип</span><select name='protocol'><option value='socks5' ${proxy?.protocol!=='http'?'selected':''}>SOCKS5</option><option value='http' ${proxy?.protocol==='http'?'selected':''}>HTTP CONNECT</option></select></label><div class='field-row'><label class='field'><span>Адрес</span><input name='host' required maxlength='253' value='${esc(proxy?.host||'')}' placeholder='IP или имя сервера' autocapitalize='off' autocomplete='off' spellcheck='false'></label><label class='field'><span>Порт</span><input name='port' type='number' inputmode='numeric' min='1' max='65535' required value='${proxy?.port||1080}'></label></div><div class='field-row'><label class='field'><span>Логин</span><input name='username' maxlength='512' autocomplete='off' autocapitalize='off' ${proxy?'placeholder="Оставить для того же сервера"':''}></label><label class='field'><span>Пароль</span><input name='password' type='password' maxlength='512' autocomplete='new-password' ${proxy?'placeholder="Оставить для того же сервера"':''}></label></div>${proxy?"<label class='check-field'><input type='checkbox' name='clear_auth'><span>Удалить сохранённый логин и пароль</span></label>":''}<label class='check-field'><input type='checkbox' name='allow_shared' ${proxy?.allow_shared?'checked':''}><span>Разрешить этот прокси нескольким аккаунтам</span></label><p class='file-import-note'>Добавление в список не назначает прокси аккаунтам. После сохранения выберите его в поле подключения нужного аккаунта.</p><div class='inline-error' role='alert'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button type='submit' class='btn primary'>Сохранить прокси</button></div></fieldset></form>`);
}
// Dialog content is deliberately local to the open viewer. Never add it to state,
// the polling cache, URLs, background sync or the dashboard.
const dialogViewer=(()=>{
 let view=null;
 const slotName=()=>`Аккаунт ${accountSlot} · ${state.account?.name||''}`;
 const dayFormat=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',year:'numeric'});
 const clock=new Intl.DateTimeFormat('ru-RU',{hour:'2-digit',minute:'2-digit'});
 const shortDate=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short'});
 const day=ts=>ts?dayFormat.format(ts*1000):'';
 const time=ts=>ts?clock.format(ts*1000):'';
 const when=ts=>ts?(day(ts)===day(Date.now()/1000)?time(ts):shortDate.format(ts*1000)):'';
 const face=item=>{
  const mark=item.title.split(/\s+/).filter(Boolean).slice(0,2).map(s=>Array.from(s)[0]).join('').toUpperCase();
  const color=(String(item.key).charCodeAt(0)||0)%6;
  return `<span class="dm-face dm-c${color}" aria-hidden="true">${esc(mark||'?')}</span>`;
 };
 function clear(close=true){
  if(!view)return;
  view.pending?.abort();view=null;
  dialog.classList.remove('dm-window');dialog.innerHTML='';
  dialog.removeAttribute?.('aria-label');
  if(close&&dialog.open)dialog.close();
 }
 function list(v){
  const needle=v.query.toLocaleLowerCase('ru').trim();
  const rows=v.items.map((row,index)=>{
   if(needle&&!row.title.toLocaleLowerCase('ru').includes(needle))return '';
   const preview=(row.out?'Вы · ':'')+(row.preview||row.category);
   return `<button type="button" class="dm-row" data-action="dm-chat" data-id="${index}">
    ${face(row)}<span class="dm-content"><strong dir="auto">${esc(row.title)}</strong><span dir="auto">${esc(preview)}</span></span>
    <span class="dm-meta"><time>${when(row.at)}</time>${row.unread?`<b aria-label="Непрочитанных ${number(row.unread)}">${number(row.unread)}</b>`:row.pinned?'<small>Закреплён</small>':''}</span></button>`;
  }).join('');
  const empty=(!v.pending&&!v.error&&!rows)?`<p class="dm-note">${needle?'В загруженных диалогах совпадений нет.':v.folder==='archive'?'В архиве пока пусто.':'Нет доступных диалогов.'}</p>`:'';
  return rows+empty+(v.next&&!v.error?more(v,'Ещё диалоги'):'');
 }
 function more(v,label){
  return `<button type="button" class="dm-more" data-action="dm-more" ${v.pending?'disabled':''}>${v.pending?activityBar('Загружаем…'):label}</button>`;
 }
 function history(v){
  const thread=v.thread;
  const byId=new Map(thread.rows.map(m=>[m.id,m]));
  let lastDay='';
  const body=thread.rows.map(m=>{
   const date=day(m.at),title=date!==lastDay?`<div class="dm-day">${date}</div>`:'';
   lastDay=date;
   const reply=byId.get(m.reply_to);
   const quoted=reply?(reply.text||reply.media||'').slice(0,96):'Ответ на сообщение';
   const sender=!m.out&&m.sender&&m.sender!==thread.item.title;
   return title+`<div class="dm-line${m.out?' dm-mine':''}"><article class="dm-bubble" aria-label="${m.out?'Вы':esc(m.sender||thread.item.title)}">
    ${sender?`<b dir="auto">${esc(m.sender)}</b>`:''}
    ${m.reply_to?`<blockquote dir="auto">${esc(quoted)}</blockquote>`:''}
    ${m.media?`<span class="dm-media">${esc(m.media)}</span>`:''}
    ${m.text?`<span class="dm-text" dir="auto">${esc(m.text)}</span>`:''}
    <time>${m.edited?'изм. · ':''}${time(m.at)}</time></article></div>`;
  }).join('');
  return (thread.next&&!v.error?more(v,'Предыдущие сообщения'):'')+body+(!body&&!v.pending&&!v.error?'<p class="dm-note">В этом чате нет сообщений.</p>':'');
 }
 function render(v,where='keep'){
  if(view!==v)return;
  const prev=document.getElementById('dm-scroll');
  const top=prev?.scrollTop||0,height=prev?.scrollHeight||0;
  const item=v.thread?.item;
  const title=item?.title||'Диалоги';
  const subtitle=slotName();
  const status=v.error?`<div class="dm-error" role="alert">${esc(v.error)}<button type="button" data-action="dm-retry">${v.expired?'К списку':'Повторить'}</button></div>`:
   v.pending&&!v.paging?`<div role="status" class="dm-progress">${activityBar(item?'Загружаем переписку…':'Загружаем диалоги…')}</div>`:'';
  dialog.setAttribute('aria-label',title+' · '+subtitle);
  dialog.innerHTML=`<section class="dm-shell">
   <div class="dm-head">
    ${item?`<button type="button" data-action="dm-back" aria-label="Назад к диалогам"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>${face(item)}`:''}
    <div class="dm-content"><h2 dir="auto">${esc(title)}</h2><small>${esc(subtitle)}</small></div>
    <button type="button" data-action="dm-refresh" aria-label="Обновить" ${v.pending?'disabled':''}>${icon('refresh')}</button>
    <button type="button" data-action="dm-close" aria-label="Закрыть">${icon('close')}</button>
   </div>
   ${item?'':`<div class="dm-filter"><div class="dm-tabs">${[['inbox','Основные'],['archive','Архив']].map(([key,name])=>`<button type="button" data-action="dm-folder" data-id="${key}" aria-pressed="${key===v.folder}">${name}</button>`).join('')}</div>
    <label>${icon('search')}<input type="search" id="dm-search" aria-label="Поиск по загруженным диалогам" placeholder="Поиск по названию" autocomplete="off" value="${esc(v.query)}"></label></div>`}
   ${status}
   <div id="dm-scroll" class="${item?'dm-thread':'dm-list'}">${item?history(v):list(v)}</div>
   <div class="dm-foot">${icon('eye')}Только чтение · Без отметки о прочтении</div>
  </section>`;
  const box=document.getElementById('dm-scroll');
  if(box)box.scrollTop=where==='latest'?box.scrollHeight:where==='older'?top+box.scrollHeight-height:where==='back'?v.listTop:where==='start'?0:top;
 }
 function visible(v){
  return view===v&&dialog.open&&v.epoch===accountEpoch&&v.slot===accountSlot&&v.owner===String(state.account?.user_id);
 }
 async function load(v,more=false){
  if(!visible(v)||v.pending)return;
  const thread=v.thread;
  const kind=thread?'history':v.folder;
  const ref=more?(thread||v).next:thread?.item.ref;
  if(more&&!ref)return;
  const controller=new AbortController();
  v.pending=controller;v.paging=more;v.error='';v.expired=false;
  render(v);
  const timeout=setTimeout(()=>controller.abort(),35000);
  try{
   const headers={'X-Story-Dialog-Owner':v.owner,'X-CSRF-Token':csrf};
   if(ref)headers['X-Story-Dialog']=ref;
   const data=await api('/api/account/dialogs/'+kind,{headers,signal:controller.signal,cache:'no-store'});
   if(v.pending!==controller||!visible(v))return;
   const page=data.page;
   if(page?.active_account!==v.slot||!Array.isArray(page.items))throw new Error('Обновите список диалогов.');
   if(thread){
    const rows=more?[...page.items,...thread.rows]:page.items;
    thread.rows=Array.from(new Map(rows.map(row=>[row.id,row])).values());
    thread.next=page.next;
   }else{
    const rows=more?[...v.items,...page.items]:page.items;
    v.items=Array.from(new Map(rows.map(row=>[row.key,row])).values());
    v.next=page.next;
   }
  }catch(err){
   if(v.pending!==controller||!visible(v))return;
   v.expired=err.code==='DIALOG_EXPIRED';
   v.error=err.name==='AbortError'?'Telegram не ответил вовремя.':err.message||'Не удалось загрузить переписку.';
  }finally{
   clearTimeout(timeout);
   if(v.pending===controller&&visible(v)){
    v.pending=null;
    render(v,v.error?'keep':thread?(more?'older':'latest'):more?'keep':'start');
   }
  }
 }
 async function action(name,id){
  if(name==='dm-open'){
   if(!online()||state.dialogs_version!==1||!state.account?.user_id||profileBusy||view)return;
   showDialog('');
   dialog.classList.add('dm-window');
   view={slot:accountSlot,owner:String(state.account.user_id),epoch:accountEpoch,folder:'inbox',items:[],next:'',query:'',thread:null};
   return load(view);
  }
  const v=view;
  if(!v||!visible(v)||name==='dm-close'){clear();return;}
  if(name==='dm-refresh'||name==='dm-more')return load(v,name==='dm-more');
  if(name==='dm-retry'&&!v.expired)return load(v,v.paging);
  if(name==='dm-chat'){
   const item=v.items[Number(id)];if(!item||v.thread)return;
   v.listTop=document.getElementById('dm-scroll')?.scrollTop||0;
   v.thread={item,rows:[],next:''};
  }else if(name==='dm-back'){
   v.pending?.abort();v.pending=null;v.thread=null;v.error='';v.expired=false;
   render(v,'back');return;
  }else if(name==='dm-folder'||name==='dm-retry'){
   if(name==='dm-folder'){
    if(v.thread||!['inbox','archive'].includes(id)||id===v.folder)return;
    v.folder=id;
   }
   v.thread=null;v.query='';v.items=[];v.next='';
  }else return;
  v.pending?.abort();v.pending=null;
  await load(v);
 }
 document.addEventListener('input',e=>{
  if(e.target.id!=='dm-search'||!view||view.thread)return;
  view.query=e.target.value;
  const box=document.getElementById('dm-scroll');
  if(box){box.innerHTML=list(view);box.scrollTop=0;}
 });
 dialog.addEventListener('close',()=>{if(!dialog.open)clear(false);});
 window.addEventListener('pagehide',()=>clear());
 document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden')clear();});
 return {action,clear};
})();


function generatorFeatures(){return state.profile_generator_version===2;}
function generatorControls(){
 if(!generatorFeatures())return '';
 const next=state.profile_generation?.next_allowed_at||0,waiting=next>Date.now()/1000;
 const disabled=profileBusy||profileLoading||safetyBlocked()||waiting||state.cooldown_until>Date.now()/1000;
 return button('generate-profile',profileBusy?'Генерируем…':'Сгенерировать','primary',disabled?'disabled':'')+`<p class='field-hint'>${safetyBlocked()?'Доступно после восстановления аккаунта.':waiting?'Следующая генерация после '+esc(date(next))+'.':state.anime_version===1?'Случайный аниме-портрет, русское женское имя со смайликом, призыв в фамилии и новый username. В описании останется только фраза без кавычек и ссылок.':'Новый рисованный аватар, русское женское имя со смайликом и призыв в фамилии: «Чек био», «Смотри закреп» или «Чекни опис». В био — цитата. Заменит поля только этого аккаунта.'}</p>`;
}
function generatorReport(value=state.profile_generation){
 if(!value)return '';
 const labels={about:'Описание',name:'Имя и фамилия',username:'Username',photo:'Аватар'},statuses={done:'Готово',failed:'Не изменено',skipped:'Пропущено',uncertain:'Не подтверждено',pending:'Не выполнялось'};
 const plan=value.plan||{},photo=/^\/api\/account\/profile\/generator\/avatar\/(?:draw1|anime1)_[0-9a-f]{32}$/.test(value.avatar_url||'')?value.avatar_url:'';
 const confirmed=Object.keys(labels).filter(key=>value.steps?.[key]?.status==='done').length;
 return `<details class='generator-report' data-keep='generation-${esc(value.id)}'><summary>Результат генерации: ${value.status==='done'?'готово':value.status==='partial'?'частично':'проверьте профиль'}</summary>${activityBar('Подтверждено изменений',confirmed,4,confirmed+' из 4')}<div class='generator-preview'>${photo?`<img src='${esc(photo)}?account=${accountSlot}' alt='Аватар профиля'>`:''}<div><strong>${esc(plan.first_name)} ${esc(plan.last_name)}</strong><p>@${esc(plan.username)}</p><p>${esc(plan.about)}</p></div></div><p>${esc(value.message||'Автоматического повтора изменений нет.')}</p><dl>${Object.entries(labels).map(([key,label])=>{const s=value.steps?.[key]||{};return `<div><dt>${label}</dt><dd><b>${esc(statuses[s.status]||'Не подтверждено')}</b>${s.message?`<span>${esc(s.message)}</span>`:''}</dd></div>`;}).join('')}</dl><p class='field-hint'>Показан сгенерированный вариант. Применённые поля отмечены отдельно. Изменения не откатываются автоматически.</p></details>`;
}
function updateGeneratorPanel(){
 const controls=document.getElementById('profile-generator-controls');if(controls)controls.innerHTML=generatorControls();
 const result=document.getElementById('profile-generator-status'),key=JSON.stringify(state.profile_generation||null);if(result&&result.dataset.generationKey!==key){const opened=result.querySelector('details')?.open;result.innerHTML=generatorReport();result.dataset.generationKey=key;if(opened&&result.querySelector('details'))result.querySelector('details').open=true;}
}
async function runProfileGenerator(){
 if(!online()||!state.account||!generatorFeatures()||profileBusy||profileLoading)return;
 if(safetyBlocked()||state.cooldown_until>Date.now()/1000){toast('Сначала дождитесь окончания ограничения аккаунта.');return;}
 if(!generationPendingId&&state.profile_generation?.next_allowed_at>Date.now()/1000){toast('Следующая генерация после '+date(state.profile_generation.next_allowed_at)+'.');return;}
 const slot=accountSlot,epoch=accountEpoch;
 const requestId=generationPendingId||crypto.randomUUID();generationPendingId=requestId;
 profileBusy=true;lockProfileForms(true);updateGeneratorPanel();
 showDialog(dialogTitle('Генерация · аккаунт '+slot)+`<section id="generator-progress" aria-live="polite" aria-atomic="true">${activityBar('Подготавливаем профиль')}</section><p class="generation-note">Подберём аватар, имя, описание и свободный username.</p>`);
 const activity=document.getElementById('generator-progress');
 const visible=()=>dialog.open&&dialog.dataset.generation===requestId;
 dialog.dataset.generation=requestId;
 try{
  const data=await api('/api/account/profile/generate',{method:'POST',body:{request_id:requestId}});
  if(epoch!==accountEpoch)throw scopeChanged();
  state.profile_generation=data.generation;generationPendingId='';
  if(visible()&&activity)activity.innerHTML=activityBar('Обновляем данные профиля');
  try{await sync(false);}catch{}
  if(epoch!==accountEpoch||!visible())return;
  showDialog(dialogTitle('Результат · аккаунт '+slot)+generatorReport(data.generation)+`<div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);
  const report=dialog.querySelector?.('.generator-report');if(report)report.open=true;
 }catch(err){
  if(epoch!==accountEpoch||err.code==='ACCOUNT_CHANGED'||err.status===401)return;
  let recovered=null;
  if(visible()&&activity)activity.innerHTML=activityBar('Проверяем результат без повторной отправки');
  try{recovered=(await api('/api/account/profile/generate/'+encodeURIComponent(requestId))).generation;}catch{}
  if(epoch!==accountEpoch)return;
  if(!visible()){if(recovered){state.profile_generation=recovered;generationPendingId='';}return;}
  if(recovered){state.profile_generation=recovered;generationPendingId='';showDialog(dialogTitle('Результат · аккаунт '+slot)+generatorReport(recovered)+`<div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);const report=dialog.querySelector?.('.generator-report');if(report)report.open=true;}
  else showDialog(dialogTitle('Генерация · аккаунт '+slot)+`<p class='inline-error' role='alert'>${esc(err.message)}${err.hint?' '+esc(err.hint):''}</p><p>Проверьте профиль. Повторное нажатие использует тот же запрос и не повторяет подтверждённые изменения.</p><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);
 }finally{profileBusy=false;if(epoch===accountEpoch&&page==='account')render();lockProfileForms(page==='account'&&!state.account?.profile_loaded);}
}
const chatCleanup=(()=>{
 let busy=false;
 const active=value=>['queued','running','waiting'].includes(value?.status);
 function report(value){
  if(!value)return '<p>Очистка ещё не запускалась.</p>';
  return `<p role='status'>${esc(value.message)}</p>${active(value)?activityBar(value.phase==='scan'?'Собираем список чатов':'Проверяем права и выходим',value.phase==='scan'?undefined:value.position,value.phase==='scan'?undefined:value.total):''}<dl><div><dt>Проверено диалогов</dt><dd>${number(value.scanned)}</dd></div><div><dt>Вышли из чатов</dt><dd>${number(value.left)}</dd></div><div><dt>Сохранены: администратор или владелец</dt><dd>${number(value.protected)}</dd></div><div><dt>Права не подтверждены — сохранены</dt><dd>${number(value.unknown)}</dd></div><div><dt>Выход не подтверждён — без повтора</dt><dd>${number(value.unconfirmed)}</dd></div></dl>${active(value)?button('cleanup-cancel','Остановить очистку','danger',`data-id='${esc(value.id)}'`):''}`;
 }
 function present(value){
  state.chat_cleanup=value;
  const slot=accountSlot,epoch=accountEpoch,token=crypto.randomUUID();
  showDialog(dialogTitle('Очистка чатов · аккаунт '+slot)+`<section id='cleanup-progress' aria-live='polite'>${report(value)}</section><p class='field-hint'>Личные переписки сохраняются. Очистка продолжится на сервере после закрытия окна.</p><div class='dialog-actions'>${button('close-dialog','Закрыть','light')}</div>`);
  dialog.dataset.cleanup=token;
  const visible=()=>dialog.open&&dialog.dataset.cleanup===token&&epoch===accountEpoch&&slot===accountSlot;
  async function poll(){
   if(!visible())return;
   try{
    const result=await api('/api/account/chat-cleanup');
    if(!visible())return;
    state.chat_cleanup=result.cleanup;
    const panel=document.getElementById('cleanup-progress');if(panel)panel.innerHTML=report(result.cleanup);
    if(!active(result.cleanup))return;
   }catch(error){if(!visible()||error.status===401)return;}
   if(visible())setTimeout(poll,3000);
  }
  if(active(value))setTimeout(poll,1500);
 }
 async function action(name,target){
  if(!online()||!state.account||state.chat_cleanup_version!==1||busy)return;
  if(name==='cleanup-open'){
   const epoch=accountEpoch,result=await api('/api/account/chat-cleanup');
   if(epoch!==accountEpoch)return;
   if(active(result.cleanup)){present(result.cleanup);return;}
   showDialog(dialogTitle('Выйти из всех чатов?')+`<p>Аккаунт <strong>${accountSlot} · ${esc(state.account.name)}</strong> выйдет из групп и каналов, где он обычный участник.</p><p>Чаты, где он администратор или владелец, и личные переписки сохранятся. Если права не удастся проверить, чат будет пропущен.</p><p class='notice warning'>Для повторного вступления в закрытые чаты может понадобиться новая ссылка-приглашение.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('cleanup-start','Выйти из чатов','danger',`data-epoch='${accountEpoch}' data-account='${esc(state.account.user_id)}' data-id='${crypto.randomUUID()}'`)}</div>`);
   return;
  }
  const epoch=accountEpoch;
  if(name==='cleanup-start'&&(Number(target.dataset.epoch)!==epoch||target.dataset.account!==String(state.account.user_id)))throw scopeChanged();
  busy=true;target.disabled=true;
  try{
   let result;
   if(name==='cleanup-start'){
    try{result=await api('/api/account/chat-cleanup',{method:'POST',body:{request_id:target.dataset.id,account_id:target.dataset.account}});}
    catch(error){
     if(epoch!==accountEpoch)throw error;
     const recovered=await api('/api/account/chat-cleanup').catch(()=>null);
     if(recovered?.cleanup?.id!==target.dataset.id)throw error;
     result=recovered;
    }
   }else if(name==='cleanup-cancel')result=await api('/api/account/chat-cleanup/'+encodeURIComponent(target.dataset.id)+'/cancel',{method:'POST'});
   if(epoch===accountEpoch&&result)present(result.cleanup);
  }finally{busy=false;if(target.isConnected)target.disabled=false;}
 }
 return {action};
})();

function accountPage(){
 let body;
 if(state.account){body=`<h2>Аккаунт ${accountSlot} · Профиль Telegram</h2><p class='form-intro'>Изменения сохраняются в вашем аккаунте Telegram.</p><div class='connected-account'><span class='avatar' data-profile-avatar>${profileAvatar()}</span><div><h3 id='profile-current-name'>${esc(state.account.name)}</h3><p id='profile-current-username'>${state.account.username?'@'+esc(state.account.username):'ID '+esc(state.account.user_id)}</p></div></div><div class='profile-toolbar'>${state.chat_cleanup_version===1?button('cleanup-open','Выйти из всех чатов','light','','logout'):''}${state.dialogs_version===1?button('dm-open','Диалоги','light dm-open','','chat'):''}${button('refresh-profile','Обновить из Telegram','light','','refresh')}${button('recovery-open','Разморозка','light','','lock')}${generatorFeatures()?`<div id='profile-generator-controls' class='profile-generator-controls'>${generatorControls()}</div>`:''}<span id='profile-loading' role='status'>${profileLoading?activityBar('Проверяем профиль…'):''}</span></div><div id='profile-error' class='inline-error' role='alert'></div><div id='profile-generator-status'>${generatorReport()}</div>${profileSections()}<div class='notice'>${icon('lock')}<span>Создана отдельная сессия ZAVOD 2.1. Её можно завершить здесь или в разделе «Устройства» в Telegram.</span></div><p class='form-intro'>Подключён ${esc(date(state.account.created_at))}. Архив tdata после импорта удалён.</p>${button('confirm-disconnect','Отключить аккаунт','danger','','logout')}`;}
 else body=`<h2>Аккаунт ${accountSlot} · Подключение через tdata</h2><p class='form-intro'>Загрузите ZIP с папкой tdata. Из архива будет выбран активный аккаунт Telegram Desktop.</p>${!server?`<div class='notice warning'>${icon('cloud')}<span>Импорт откроется после запуска сервера. В предпросмотре файлы не загружаются и данные аккаунта не запрашиваются.</span></div>`:''}<form id='tdata-form'><fieldset ${!server?'disabled':''}><label class='field'><span>Архив tdata</span><input name='file' type='file' accept='.zip,application/zip' required><small>ZIP до 20 МБ. Файлы авторизации без кэша и медиа.</small></label>${!state.telegram_api_configured?`<div class='field-row'><label class='field'><span>API ID</span><input name='api_id' type='text' inputmode='numeric' pattern='[0-9]+' placeholder='12345678' required autocomplete='off'></label><label class='field'><span>API Hash</span><input name='api_hash' type='password' placeholder='32 символа' minlength='32' maxlength='32' required autocomplete='off'></label></div><p class='links-inline'>Параметры своего приложения: <a href='https://my.telegram.org/apps' target='_blank' rel='noopener noreferrer'>my.telegram.org</a>. Их достаточно ввести при подключении.</p>`:''}${state.telegram_api_mode==='public'?`<div class='notice'>${icon('info')}<span>Доступны опубликованные параметры Telegram Desktop. Для рабочего приложения Telegram требует собственные API ID и API Hash; инструкция находится в блоке «Быстрый доступ».</span></div>`:''}${state.telegram_api_configured?`<details ${state.telegram_api_mode==='public'?'open':''}><summary>Свои API ID и API Hash</summary><div class='field-row'><label class='field'><span>API ID</span><input name='api_id' type='text' inputmode='numeric' pattern='[0-9]+' placeholder='Оставить по умолчанию' autocomplete='off'></label><label class='field'><span>API Hash</span><input name='api_hash' type='password' placeholder='Оставить по умолчанию' minlength='32' maxlength='32' autocomplete='off'></label></div><p class='links-inline'>Параметры собственного приложения можно бесплатно получить с телефона на <a href='https://my.telegram.org/apps' target='_blank' rel='noopener noreferrer'>my.telegram.org</a>.</p></details>`:''}<details><summary>Пароли, если они установлены</summary><label class='field'><span>Код-пароль Telegram Desktop</span><input name='passcode' type='password' autocomplete='off' maxlength='512' placeholder='Если tdata зашифрована'><small>Локальный код-пароль исходного Telegram Desktop.</small></label><label class='field'><span>Пароль двухэтапной проверки</span><input name='password' type='password' autocomplete='off' maxlength='512' placeholder='Если включена в Telegram'><small>Нужен Telegram для создания отдельной облачной сессии.</small></label></details><div id='import-error' class='inline-error' role='alert'></div><div class='form-bottom'><small>Пароли и исходный архив не сохраняются после импорта.</small><button type='submit' class='btn primary'>${icon('lock')}Подключить аккаунт</button></div></fieldset></form>`;
 const panes=`<div class='account-tabs' role='group' aria-label='Настройки аккаунта'>${button('account-pane',state.account?'Профиль':'Подключение',accountPane==='profile'?'primary':'light',"data-pane='profile'")}${button('account-pane','Прокси',accountPane==='proxy'?'primary':'light',"data-pane='proxy'")}${state.account?button('go-channels','Каналы','light','','chat'):''}</div>`;
 return title('УПРАВЛЕНИЕ TELEGRAM','Аккаунты',`${connectedAccounts().length} из ${accountLimit()} подключено. Выбран аккаунт ${accountSlot}.`,button('add-account','Добавить аккаунт','primary',`${connectedAccounts().length>=accountLimit()?'disabled':''}`,'plus'))+(managementOnly()?managementNotice():'')+storagePanel()+accountCards()+panes+(managementOnly()?'':workSchedulePanel()+discoveryPanel()+reactionPacingPanel())+(accountPane==='proxy'?`<section class='card proxy-card' id='proxy-section'>${proxySection()}</section>`:`<div class='account-grid'><section class='card'>${body}</section><aside class='card account-help'><h2>Быстрый доступ</h2>${apiSetupGuide()}<p>Выбранный аккаунт виден в верхней панели. Здесь вы редактируете только его профиль.</p><div class='quick-actions'>${button('go-sources','Добавить чаты','light','','chat')}${button('go-channels','Создать канал','light','','plus')}${button('go-jobs','Открыть задания','light','','jobs')}</div><details><summary>Подключение и хранение</summary><p>Сессии хранятся зашифрованно. Исходный архив tdata и пароли после импорта удаляются. При отключении удаляются сессия и аудитория выбранного аккаунта.</p></details></aside></div>`)+(server?`<div class='footer-logout'>${state.auth_mode==='chatgpt'?`<a class='btn light' href='/signout-with-chatgpt?return_to=%2F' target='_top'>${icon('logout')}Выйти из панели</a>`:button('logout','Выйти из панели','light','','logout')}</div>`:'');
}

function showDialog(content,login=false){dialogViewer.clear(false);delete dialog.dataset.settings;delete dialog.dataset.cleanup;delete dialog.dataset.generation;delete dialog.dataset.task;delete dialog.dataset.chatReport;delete dialog.dataset.bulkToken;dialog.innerHTML=`<div class='dialog-inner'>${content}</div>`;dialog.dataset.login=login?'true':'false';if(!dialog.open)dialog.showModal();}
function dialogTitle(t){return `<div class='dialog-title'><h2>${t}</h2><button type='button' class='round-btn' data-action='close-dialog' aria-label='Закрыть'>${icon('close')}</button></div>`;}
function showLogin(){showDialog(`<div class='dialog-title'><h2>Вход в личную панель</h2></div><p>Введите пароль, заданный при запуске сервера.</p><form id='login-form'><label class='field'><span>Пароль панели</span><input name='password' type='password' autocomplete='current-password' required autofocus></label><div id='login-error' class='inline-error' role='alert'></div><button class='btn primary' type='submit'>Войти в панель</button></form>`,true);}
function addSource(){showDialog(dialogTitle('Добавить чат')+`<p>Укажите группу, к которой есть доступ у подключённого аккаунта.</p><form id='source-form'><label class='field'><span>Ссылка или username группы</span><input name='ref' placeholder='t.me/название_группы' required maxlength='200' autocomplete='off' autocapitalize='off'></label><label class='mode-choice'><input type='radio' name='mode' value='members' checked><span><strong>Участники группы</strong><small>Люди из доступного аккаунту списка участников.</small></span></label><label class='mode-choice'><input type='radio' name='mode' value='authors'><span><strong>Авторы сообщений</strong><small>Авторы из доступной переписки, до 5 000 последних сообщений.</small></span></label><label class='field' style='margin-top:19px'><span>Сколько людей собрать</span><input name='max_users' type='number' inputmode='numeric' min='1' max='5000' value='300' required><small>Начните с небольшой аудитории. Проверка историй запускается в этом же задании.</small></label><div id='source-error' class='inline-error' role='alert'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button class='btn primary' type='submit'>Добавить чат</button></div></form>`);}
function importChats(){showDialog(dialogTitle('Чаты из файла')+`<p>TXT или CSV, до ${chatFileLimit()} уникальных чатов и 512 КБ. В TXT укажите один чат на строку. В CSV можно использовать столбец «Ссылка», username или chat_id.</p><pre class='chat-file-example'>https://t.me/my_group_01\n@my_group_02\n-1001234567890</pre><form id='chat-file-form'><fieldset><input type='hidden' name='request_id' value='${crypto.randomUUID()}'><label class='field'><span>Файл со списком чатов</span><input type='file' name='file' accept='.txt,.csv,text/plain,text/csv' required></label><label class='field'><span>Кого собирать в каждом чате</span><select name='mode'><option value='members'>Участники группы</option><option value='authors'>Авторы сообщений</option></select></label><label class='field'><span>Лимит людей на каждый чат</span><input type='number' name='max_users' value='300' inputmode='numeric' min='1' max='5000' required></label><label class='mode-choice'><input type='checkbox' name='start_scans' ${state.account?'checked':'disabled'}><span><strong>Запустить после добавления</strong><small>${state.account?'Для каждого доступного чата создаётся отдельное задание.':'Для запуска сначала подключите Telegram-аккаунт. Чаты можно добавить заранее.'}</small></span></label><label class='mode-choice'><input type='checkbox' name='auto_view' checked><span><strong>Сразу смотреть найденные истории</strong><small>Если отключить, будет только сбор и проверка историй без просмотра.</small></span></label><label class='field'><span>Интервал между пользователями, сек.</span><input type='number' name='delay' min='5' max='300' value='15' required></label><p class='file-import-note'>Чаты одного аккаунта обрабатываются последовательно. Повторы не создают новые чаты. Для чата с незавершённым сбором второе задание не запускается. Ошибки отдельных строк покажем в отчёте; доступность групп проверяется при сборе. Настройки применяются к чатам без действующего сбора.</p><div id='chat-file-error' class='inline-error' role='alert'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button class='btn primary' type='submit'>${state.account?'Добавить и запустить':'Добавить чаты'}</button></div></fieldset></form>`);}
function importResult(r){showDialog(dialogTitle('Файл обработан')+`<div class='import-result' role='status'><p><strong>Новых чатов: ${number(r.added)}.</strong> Уже были в панели: ${number(r.existing)}.</p><p>Поставлено заданий: <strong>${number(r.queued)}</strong>. Уже есть незавершённый сбор: ${number(r.busy)}.</p><p>Повторов в файле: ${number(r.duplicates)}. Неверных записей: ${number(r.invalid_count)}.</p>${r.replayed?'<p>Этот запрос уже был выполнен. Повторные задания не созданы.</p>':''}</div>${r.invalid_count?`<details class='import-errors' open><summary>Пропущенные записи</summary><ul>${r.invalid_rows.map(row=>`<li>Строка ${row.line}: <code>${esc(row.value||'пустое поле')}</code><br>${esc(row.message)}</li>`).join('')}</ul>${r.invalid_count>r.invalid_rows.length?`<p>Показаны первые ${r.invalid_rows.length} ошибок.</p>`:''}</details>`:''}<div class='dialog-actions'>${button('close-dialog','Закрыть','light')}${button(r.queued?'go-jobs':'go-sources',r.queued?'Открыть очередь':'Открыть чаты','primary')}</div>`);}
function viewDialog(){if(!selected.size)return;showDialog(dialogTitle('Смотреть выбранные истории')+`<p>Выбрано пользователей: <strong>${number(selected.size)}</strong>. Перед просмотром доступность историй будет проверена повторно. Уже просмотренные истории пропускаются. ${reactionPolicyText()}</p><form id='view-form'><label class='field'><span>Интервал между пользователями, сек.</span><input name='delay' type='number' inputmode='numeric' min='5' max='300' value='15' required><small>Внутренний предел приложения — ${state.view_limit_24h} историй за 24 часа. Запросы ожидания Telegram имеют приоритет.</small></label><div class='inline-error' id='view-error' role='alert'></div><div class='dialog-actions'>${button('close-dialog','Отмена','light')}<button class='btn primary' type='submit'>${icon('play')}Запустить</button></div></form>`);}
function verifyServerState(value){if(![15,30,50,75].includes(value?.max_accounts)||value.module_version!==2||!Array.isArray(value.accounts)||Number(value.active_account)!==accountSlot)throw Object.assign(new Error('Новая серверная версия ещё не запущена.'),{status:503,code:'SERVER_UPDATE_REQUIRED'});
 if(value.fleet_safety?.revision<state.fleet_safety?.revision)value.fleet_safety=state.fleet_safety;
 return value;
}
async function sync(renderAfter=true){if(!server||!authenticated)return;state=verifyServerState(await api('/api/state'));drawFleet();pruneTaskSelection();if(page==='audience')await loadPeople();else{if(page==='overview')await loadDashboard();if(renderAfter)render();}if(page==='account')updateGeneratorPanel();const panel=document.getElementById('account-appeal-panel');if(dialog.open&&panel)panel.innerHTML=appealPanel();}
async function loadPeople(){if(!server||!authenticated){people=[];totalPeople=0;renderPeople();return;}const request=++peopleRequest;const q=new URLSearchParams({search,source,active:String(activeOnly),offset:String(offset)});const d=await api('/api/people?'+q);if(request!==peopleRequest)return;people=d.people;totalPeople=d.total;renderPeople();}
async function go(next){if(managementOnly()&&['audience','jobs','sources'].includes(next)){next='account';toast('В этом слоте доступны профиль и обзор без фоновых заданий.');}if(avatarPreview){URL.revokeObjectURL(avatarPreview);avatarPreview='';}if(next!=='overview'){clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;dashboardRequest++;dashboardLoading=false;}page=next;if(next==='audience'){render();await loadPeople();}else{render();if(next==='overview')await loadDashboard(true);}window.scrollTo({top:0,behavior:'instant'});if(next==='account'){await loadProxies();if(state.account)await refreshProfile();}}
dialog.addEventListener('cancel',e=>{if(dialog.dataset.login==='true')e.preventDefault();});
document.addEventListener('click',async e=>{
 const target=e.target.closest('[data-action],[data-tab]');if(!target)return;
 e.preventDefault();if(target.disabled)return;
 if(target.dataset.tab){try{await go(target.dataset.tab);}catch(err){toast(err.message);}return;}
 const action=target.dataset.action,id=target.dataset.id;
 try{
  if(action==='fleet-jobs'&&e.detail>1)return;
  if(action?.startsWith('fleet-')){await fleetAction(action,target);return;}
  if(action==='dashboard-refresh'){await loadDashboard(true);return;}
  if(action==='dashboard-mode'){await setDashboardMode(target.dataset.mode);return;}
  if(action==='dashboard-account'){const slot=Number(target.dataset.slot);if(!connectedAccounts().some(a=>Number(a.slot)===slot))return;dashboardMode='account';if(slot!==accountSlot)await selectAccount(slot);else await loadDashboard(true);return;}
  if(action==='dashboard-tasks-prev'||action==='dashboard-tasks-next'){dashboardOffset=Math.max(0,dashboardOffset+(action==='dashboard-tasks-next'?50:-50));dashboardUpdated=0;await loadDashboard(true);return;}
  if(action==='select-account'){await selectAccount(target.dataset.slot||id);return;}
  if(action==='add-account'){if(accountWrites||profileBusy){toast('Дождитесь завершения сохранения.');return;}const occupied=new Set(connectedAccounts().map(a=>Number(a.slot)));const free=Array.from({length:accountLimit()},(_,i)=>i+1).find(slot=>!occupied.has(slot));if(!free){toast(`Можно подключить до ${accountLimit()} аккаунтов.`);return;}page='account';await selectAccount(free);return;}
  if(action==='check-username'){await checkUsername(target);return;}
  if(action==='schedule-add'){const rows=document.getElementById('schedule-windows');if(!rows)return;if(rows.querySelectorAll('.schedule-row').length>=8){toast('Можно задать до 8 интервалов.');return;}rows.insertAdjacentHTML('beforeend',scheduleRow());return;}
  if(action==='schedule-remove'){target.closest('.schedule-row')?.remove();return;}
  if(action==='toggle-task'){const key=target.dataset.key;if(!taskEntries().some(({kind,item})=>taskKey(kind,item.id)===key))return;if(selectedTaskCards.has(key))selectedTaskCards.delete(key);else{if(selectedTaskCards.size>=100)throw new Error('Можно выбрать до 100 карточек.');selectedTaskCards.add(key);}render();return;}
  if(action==='select-visible-tasks'){const items=visibleTaskEntries();if(new Set([...selectedTaskCards,...items.map(({kind,item})=>taskKey(kind,item.id))]).size>100)throw new Error('Можно выбрать до 100 карточек. Выберите часть вручную или измените фильтр.');items.forEach(({kind,item})=>selectedTaskCards.add(taskKey(kind,item.id)));render();return;}
  if(action==='clear-task-selection'){selectedTaskCards.clear();render();return;}
  if(action==='bulk-pause'||action==='bulk-delete'){if(online())confirmBulk(action==='bulk-pause'?'pause':'delete');return;}
  if(action==='confirm-bulk'){
   if(!online())return;const pending=pendingBulk;
   if(state.task_bulk_version!==1||!dialog.open||!pending||target.dataset.token!==pending.token||dialog.dataset.bulkToken!==pending.token)throw new Error('Откройте подтверждение заново.');
   if(pending.slot!==accountSlot||pending.epoch!==accountEpoch)throw scopeChanged();
   target.disabled=true;const original=target.textContent;target.textContent='Выполняем…';
   try{const result=await api('/api/tasks/bulk',{method:'POST',body:{action:pending.action,items:pending.items}});selectedTaskCards.clear();pendingBulk=null;taskDetailsRequest++;dialog.close();await sync();toast('Карточек обработано: '+number(result.affected)+'.');}
   finally{if(target.isConnected){target.disabled=false;target.textContent=original;}}return;
  }
  if(action==='chat-report'){if(online())await showChatReport();return;}
  if(action==='report-page'){if(online())await showChatReport(target.dataset.sort,Number(target.dataset.offset));return;}
  if(action==='export-chat-report'){if(online())await downloadChatReport(target.dataset.sort);return;}
  if(action==='task-delete'||action==='job-delete'){if(online())confirmTaskDeletion(action==='task-delete'?'task':'job',id);return;}
  if(action==='confirm-task-delete'){
   if(!online())return;
   if(state.task_delete_version!==1)throw new Error('Дождитесь обновления модуля удаления заданий.');
   if(Number(target.dataset.slot)!==accountSlot||Number(target.dataset.epoch)!==accountEpoch)throw scopeChanged();
   const kind=target.dataset.kind;if(!['task','job'].includes(kind))throw new Error('Неверное задание.');
   const original=target.textContent;target.disabled=true;target.textContent='Удаляем…';
   try{await api((kind==='task'?'/api/masslook/tasks/':'/api/jobs/')+encodeURIComponent(id),{method:'DELETE'});taskDetailsRequest++;dialog.close();await sync();toast('Задание удалено из списка.');}
   finally{if(target.isConnected){target.disabled=false;target.textContent=original;}}
   return;
  }
  if(action==='new-task'){if(online())newMasslookTask();return;}
  if(action==='task-chats'){if(online())await showTaskChats(id,Number(target.dataset.offset)||0);return;}
  if(['task-pause','task-resume','task-cancel'].includes(action)){if(!online())return;await api(`/api/masslook/tasks/${encodeURIComponent(id)}/control`,{method:'POST',body:{action:action.slice(5)}});await sync();return;}
  if(action?.startsWith('settings-')){await accountSettings.action(action,target);return;}
  if(action==='safety-reactions'&&state.account_settings_version===1){await accountSettings.open({kind:'reactions',enabled:target.dataset.enabled==='true'});return;}
  if(action?.startsWith('cleanup-')){await chatCleanup.action(action,target);return;}
  if(action?.startsWith('dm-')){await dialogViewer.action(action,id);return;}
  if(action==='generate-profile'){await runProfileGenerator();return;}
  if(action==='recovery-open'){recoveryDialog();return;}
  if(['recovery-check','recovery-watch','recovery-resume','recovery-appeal','recovery-appeal-stop','safety-reactions'].includes(action)){await recoveryAction(action,target);return;}
  if(action==='channel-sync'){if(state.channel_management_version!==2){toast('Дождитесь обновления модуля каналов.');return;}await api('/api/account/channels/sync',{method:'POST'});await sync();toast('Список собственных каналов обновлён из Telegram. Новые каналы не создавались.');return;}
  if(action==='account-pane'){accountPane=target.dataset.pane==='proxy'?'proxy':'profile';render();if(accountPane==='proxy')await loadProxies();return;}
  if(action==='close-dialog'){recoveryRequest++;if(dialog.dataset.login!=='true')dialog.close();return;}
  if(action==='retry-boot'){if(Date.now()<bootRetryAt){scheduleBoot();return;}await boot();return;}
  if(action==='wake-server'){if(backendWakeUrl)window.location.replace(backendWakeUrl.href);return;}
  if(action==='add-source'){addSource();return;}
  if(action==='import-chats'){if(online())importChats();return;}
  if(action==='import-people'){if(online())importPeople();return;}
  if(action.startsWith('go-')){if(dialog.open&&dialog.dataset.login!=='true')dialog.close();await go(action.slice(3));return;}
  if(action==='help'||action==='launch-info'){showDialog(dialogTitle(server?'Как это работает':'Запуск облачной панели')+(server?`<ol class='help-list'><li>Подключите свой аккаунт через ZIP с tdata.</li><li>Добавьте чат или файл со списком чатов.</li><li>Нажмите «Парсить и смотреть»: найденные истории обрабатываются сразу.</li><li>Следите за подтверждёнными просмотрами в заданиях. ${state.free_mode?'При закрытой странице бесплатный сервер может уснуть. Очередь сохранится.':'Страницу можно закрыть.'}</li></ol>`:`<p>Интерфейс уже доступен с телефона. Для подключения tdata и работы заданий нужен постоянно работающий сервер с сохранением данных.</p><div class='notice'>${icon('cloud')}<span>Сервер ещё не подключён. Поэтому импорт и запуск заданий сейчас недоступны. После размещения сервер выдаст отдельную ссылку на рабочую панель.</span></div>`)+`<div class='dialog-actions'>${button('close-dialog','Понятно','primary')}</div>`);return;}
  if(action==='clear-selection'){selected.clear();renderPeople();return;}
  if(action==='confirm-view'){if(online())viewDialog();return;}
  if(action==='filter-active'||action==='filter-all'){activeOnly=action==='filter-active';offset=0;selected.clear();render();await loadPeople();return;}
  if(action==='source-people'){source=id;offset=0;selected.clear();await go('audience');return;}
  if(!online())return;
  target.disabled=true;
  if(action==='add-proxy'){proxyDialog();return;}
  if(action==='edit-proxy'){const proxy=proxyData.rows.find(p=>p.id===id)||state.proxy;if(proxy?.id===id)proxyDialog(proxy);return;}
  if(action==='refresh-proxies'||action==='more-proxies'){await loadProxies(action==='more-proxies');return;}
  if(action==='delete-proxy'){showDialog(dialogTitle('Удалить прокси?')+`<p>Свободный прокси будет удалён из общего списка.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('delete-proxy-confirm','Удалить','danger',`data-id='${esc(id)}'`)}</div>`);return;}
  if(action==='delete-proxy-confirm'){await api('/api/proxies/'+encodeURIComponent(id),{method:'DELETE'});dialog.close();await loadProxies();toast('Прокси удалён.');return;}
  if(action==='scan-source'){await api(`/api/sources/${id}/masslook`,{method:'POST',body:{delay:taskFeatures()?5:15}});toast(taskFeatures()?'Парсинг запущен. Найденные истории смотрим сразу.':'Парсинг и просмотр поставлены в очередь.');await go('jobs');await sync();}
  if(action==='delete-source'){showDialog(dialogTitle('Удалить чат?')+`<p>Чат будет удалён из источников. История завершённых заданий сохранится.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('delete-source-confirm','Удалить','danger',`data-id='${esc(id)}'`)}</div>`);}
  if(action==='delete-source-confirm'){await api(`/api/sources/${id}`,{method:'DELETE'});dialog.close();await sync();toast('Чат удалён.');}
  if(action==='resume-queue'){await api(`/api/jobs/${encodeURIComponent(id)}/control`,{method:'POST',body:{action:'resume'}});await sync();toast('Очередь продолжена. Ожидание Telegram сохраняется.');}
  if(action.startsWith('job-')){await api(`/api/jobs/${id}/control`,{method:'POST',body:{action:action.slice(4)}});await sync();}
  if(['import-pause','import-resume','import-cancel'].includes(action)){await api(`/api/source-imports/${id}/control`,{method:'POST',body:{action:action.slice(7)}});await sync();}
  if(action==='more-jobs'){jobsShown+=40;render();}
  if(action==='refresh'){await sync();toast('Данные обновлены.');}
  if(action==='refresh-profile'){await refreshProfile();}
  if(action==='pin-created-channel'){await api('/api/account/profile/channel',{method:'POST',body:{ref:id}});await sync();toast('Канал закреплён в профиле.');}
  if(action==='prev-page'||action==='next-page'){offset=Math.max(0,offset+(action==='next-page'?100:-100));selected.clear();await loadPeople();}
  if(action==='export'){const exportSlot=accountSlot,exportEpoch=accountEpoch;const q=new URLSearchParams({search,source,active:String(activeOnly)});const r=await fetch('/api/people/export?'+q,{credentials:'same-origin',headers:{'X-Story-Account':String(exportSlot)}});if(exportEpoch!==accountEpoch)throw scopeChanged();if(!r.ok)throw new Error('Не удалось скачать аудиторию. Обновите страницу.');const blob=await r.blob();if(exportEpoch!==accountEpoch)throw scopeChanged();const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download='zavod-account-'+exportSlot+'-audience.csv';link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}
  if(action==='confirm-disconnect'){showDialog(dialogTitle('Отключить аккаунт?')+`<p>Все его задания будут остановлены. Подключение, сессия и собранная аудитория будут удалены из приложения.</p><div class='dialog-actions'>${button('close-dialog','Отмена','light')}${button('disconnect','Отключить','danger')}</div>`);}
  if(action==='disconnect'){target.textContent='Отключаем…';const result=await api('/api/account',{method:'DELETE'});selected.clear();dialog.close();await sync();toast(result.message);}
  if(action==='logout'){await api('/api/auth/logout',{method:'POST'});resetDashboard();authenticated=false;csrf='';state={account:null,sources:[],jobs:[],events:[],stats:{people:0,active:0,views_24h:0},view_limit_24h:200};page='overview';render();showLogin();}
 }catch(err){toast(err.message);}finally{if(target.isConnected)target.disabled=false;}
});
document.addEventListener('change',async e=>{
 try{
 if(e.target.dataset?.settingsSlot){accountSettings.change(e.target);return;}
 if(e.target.dataset?.channelGenerate){generateChannelField(e.target);return;}
 if(e.target.id==='dashboard-hour'){const value=Number(e.target.value);if(Number.isInteger(value)&&value>=0&&value<24){dashboardHour=value;render();}return;}
 if(e.target.id==='dashboard-task-picker'){const value=e.target.value;if(value&&!dashboardTasks?.tasks?.some(t=>t.kind+':'+t.id===value)&&value!==dashboardTaskKey)return;dashboardTaskKey=value;dashboardTaskData=null;dashboardUpdated=0;dashboardRequest++;if(value)await loadDashboard(true);else{dashboardLoading=false;render();}return;}
 if(e.target.id==='task-status-filter'){taskFilter=['all','active','waiting','done','failed'].includes(e.target.value)?e.target.value:'all';selectedTaskCards.clear();render();return;}
 if(e.target.id==='chat-report-sort'){await showChatReport(e.target.value);return;}
 if(e.target.id==='work-schedule-mode'){const block=document.getElementById('schedule-intervals');if(block)block.hidden=e.target.value==='always';return;}
 if(e.target.id==='account-picker'){await selectAccount(e.target.value);return;}
 if(e.target.closest('#people-file-form'))e.target.closest('form').elements.request_id.value=crypto.randomUUID();
 if(e.target.closest('#chat-file-form')){const form=e.target.closest('form');form.elements.request_id.value=crypto.randomUUID();form.querySelector('[type=submit]').textContent=form.elements.start_scans.checked?'Добавить и запустить':'Добавить чаты';}
 if(e.target.matches('#profile-photo-form input[type=file]')){const file=e.target.files[0];const error=document.getElementById('profile-photo-error');error.textContent='';if(avatarPreview){URL.revokeObjectURL(avatarPreview);avatarPreview='';}const preview=document.getElementById('avatar-preview');preview.innerHTML=profileAvatar();if(file){if(file.size>5*1024*1024){e.target.value='';throw new Error('Выберите фото размером до 5 МБ.');}avatarPreview=URL.createObjectURL(file);const image=document.createElement('img');image.src=avatarPreview;image.alt='Предпросмотр новой аватарки';preview.replaceChildren(image);}}
 if(e.target.dataset.person){e.target.checked?selected.add(e.target.dataset.person):selected.delete(e.target.dataset.person);renderSelection();}
 if(e.target.id==='select-page'){for(const p of people.filter(p=>p.stories_count)){e.target.checked?selected.add(p.user_id):selected.delete(p.user_id);}renderPeople();}
 if(e.target.id==='source-filter'){source=e.target.value;offset=0;selected.clear();await loadPeople();}
 }catch(err){toast(err.message);}
});
document.addEventListener('input',e=>{if(e.target.id==='settings-account-search'){accountSettings.search(e.target.value);return;}if(e.target.name==='username'){const form=e.target.closest('form'),result=form?.querySelector('.username-result');if(result){form.dataset.usernameProbe='';result.textContent='';result.dataset.state='';}}if(e.target.closest('#people-add-form'))e.target.closest('form').elements.request_id.value=crypto.randomUUID();if(e.target.id==='people-search'){search=e.target.value;offset=0;clearTimeout(searchTimer);searchTimer=setTimeout(()=>loadPeople().catch(err=>toast(err.message)),300);}if(e.target.closest('.profile-form')){const saved=e.target.closest('form').querySelector('.profile-saved');if(saved)saved.textContent='';}});
document.addEventListener('submit',async e=>{
 if(e.target.id!=='dashboard-task-search-form')return;e.preventDefault();
 dashboardSearch=String(new FormData(e.target).get('search')||'').trim().slice(0,80);dashboardOffset=0;dashboardTaskKey='';dashboardTaskData=null;dashboardUpdated=0;
 await loadDashboard(true);
});
document.addEventListener('submit',async e=>{
 const form=e.target;if(!['proxy-form','proxy-assignment-form'].includes(form.id))return;e.preventDefault();
 if(!online())return;
 const error=form.querySelector('.inline-error'),submit=form.querySelector('[type=submit]'),fieldset=form.querySelector('fieldset');
 const data=new FormData(form);submit.disabled=true;if(fieldset)fieldset.disabled=true;error.textContent='';
 try{
  if(form.id==='proxy-assignment-form'){
   const selection=data.get('proxy_id');
   if(selection===null)throw new Error('Не удалось прочитать выбранное подключение. Обновите список.');
   const result=await api('/api/account/proxy',{method:'POST',body:{proxy_id:selection===''?null:selection}});state.proxy=result.proxy;
   await loadProxies();toast('Подключение аккаунта сохранено. Следующий запрос использует выбранные настройки.');
  }else{
   const id=form.dataset.proxy,body={label:data.get('label'),protocol:data.get('protocol'),host:data.get('host'),port:Number(data.get('port')),allow_shared:data.get('allow_shared')==='on'};
   if(data.get('clear_auth')==='on')body.clear_auth=true;
   else{
    for(const key of ['username','password'])if(!id||data.get(key))body[key]=data.get(key)||'';
   }
   await api('/api/proxies'+(id?'/'+encodeURIComponent(id):''),{method:id?'PATCH':'POST',body});form.reset?.();dialog.close();await loadProxies();toast('Прокси сохранён. Выберите его у нужного аккаунта.');
  }
 }catch(err){if(error.isConnected)showError(error,err);else toast(err.message);}
 finally{if(submit.isConnected)submit.disabled=false;if(fieldset?.isConnected)fieldset.disabled=false;}
});
document.addEventListener('submit',async e=>{
 const form=e.target;if(!form.matches('.channel-username-form'))return;e.preventDefault();
 if(!online()||profileBusy||profileLoading)return;
 const data=new FormData(form),error=form.querySelector('.inline-error');profileBusy=true;lockProfileForms(true);error.textContent='';
 try{await api('/api/account/channels/'+encodeURIComponent(form.dataset.channel)+'/username',{method:'POST',body:{username:data.get('username')}});await sync(false);render();toast('Username канала сохранён.');}
 catch(err){if(error.isConnected)showError(error,err);else toast(err.message);}
 finally{profileBusy=false;if(['account','channels'].includes(page))lockProfileForms(page==='account'&&!state.account?.profile_loaded);}
});
document.addEventListener('submit',async e=>{
 const form=e.target;if(!form.matches('.profile-form'))return;e.preventDefault();
 if(!online()||profileBusy||profileLoading)return;
 const data=new FormData(form),kind=form.id.split('-')[1],submit=form.querySelector('[type=submit]'),original=submit.textContent,error=document.getElementById(`profile-${kind}-error`);
 error.textContent='';form.querySelector('.profile-saved').textContent='';
 profileBusy=true;lockProfileForms(true);submit.textContent='Сохраняем в Telegram…';
 try{
  let body,path;
  if(kind==='name'){body={first_name:data.get('first_name'),last_name:data.get('last_name')};path='name';}
  if(kind==='username'){body={username:data.get('username')};path='username';}
  if(kind==='about'){body={about:data.get('about')};path='about';}
  if(kind==='channel'){body={ref:data.get('ref')};path='channel';}
  if(kind==='photo'){const file=data.get('file');if(!file||!file.size||file.size>5*1024*1024)throw new Error('Выберите фото размером до 5 МБ.');body=data;path='photo';}
  const result=await api('/api/account/profile/'+path,{method:'POST',body});state.account=result.account;
  if(form.isConnected){updateProfileHeader();if(kind==='name'){form.elements.first_name.value=state.account.first_name;form.elements.last_name.value=state.account.last_name;}if(kind==='username')form.elements.username.value=state.account.username||'';if(kind==='about')form.elements.about.value=state.account.about||'';if(kind==='channel')form.elements.ref.value=state.account.personal_channel?.username?'@'+state.account.personal_channel.username:'';if(kind==='photo'){form.reset();if(avatarPreview){URL.revokeObjectURL(avatarPreview);avatarPreview='';}document.getElementById('avatar-preview').innerHTML=profileAvatar();}form.querySelector('.profile-saved').textContent='Сохранено в Telegram';}
  toast('Профиль обновлён в Telegram.');
 }catch(err){if(error.isConnected)showError(error,err);else toast(err.message);}
 finally{profileBusy=false;if(['account','channels'].includes(page))lockProfileForms(page==='account'&&!state.account?.profile_loaded);if(submit.isConnected)submit.textContent=original;}
});
document.addEventListener('submit',async e=>{
 const form=e.target;if(!['login-form','source-form','tdata-form','view-form','chat-file-form','people-add-form','people-file-form','channel-create-form','masslook-task-form','reaction-pacing-form','work-schedule-form','discovery-form'].includes(form.id))return;e.preventDefault();
 if(form.id!=='login-form'&&!online())return;
 if(form.id==='channel-create-form'&&form.dataset?.uncertain)return;
 const submit=form.querySelector('[type=submit]');const original=submit.innerHTML;submit.disabled=true;
 const errors={ 'login-form':'login-error','source-form':'source-error','tdata-form':'import-error','view-form':'view-error','chat-file-form':'chat-file-error','people-add-form':'people-add-error','people-file-form':'people-file-error','channel-create-form':'channel-create-error','masslook-task-form':'masslook-task-error','reaction-pacing-form':'reaction-pacing-error','work-schedule-form':'work-schedule-error','discovery-form':'discovery-error'};
 const errEl=document.getElementById(errors[form.id]);if(errEl)errEl.textContent='';
 try{
  const data=new FormData(form);
  if(form.id==='discovery-form'){
    if(state.discovery_version!==1)throw new Error('Дождитесь обновления бюджета поиска.');
    const values={hour_limit:Number(data.get('hour_limit')),day_limit:Number(data.get('day_limit')),cache_seconds:Number(data.get('cache_seconds'))};
    if(!Object.values(values).every(Number.isInteger)||values.hour_limit<1||values.hour_limit>3000||values.day_limit<values.hour_limit||values.day_limit>10000||values.cache_seconds<0||values.cache_seconds>600)throw new Error('Проверьте лимиты поиска и время кэша.');
    if(state.account_settings_version===1){await accountSettings.open({kind:'discovery',settings:values});return;}
    const epoch=accountEpoch,slot=accountSlot;form.querySelector('fieldset').disabled=true;submit.textContent='Сохраняем…';
    const result=await api('/api/account/discovery',{method:'POST',body:values});
    if(epoch!==accountEpoch)throw scopeChanged();state.discovery=result.discovery;await sync();toast('Бюджет поиска сохранён для аккаунта '+slot+'.');
   }
   if(form.id==='work-schedule-form'){
   if(state.work_schedule_version!==1)throw new Error('Дождитесь обновления модуля расписания.');
   const mode=data.get('mode'),starts=data.getAll('window_start'),ends=data.getAll('window_end'),epoch=accountEpoch,slot=accountSlot;
   const intervals=mode==='always'?[]:starts.map((start,i)=>({start,end:ends[i]||''}));
   if(mode==='intervals'&&(!intervals.length||intervals.length>8||intervals.some(w=>!w.start||!w.end||w.start===w.end)))throw new Error('Добавьте от 1 до 8 интервалов с разным временем начала и конца.');
   form.querySelector('fieldset').disabled=true;submit.textContent='Сохраняем…';
   const result=await api('/api/account/work-schedule',{method:'POST',body:{mode,timezone:data.get('timezone'),intervals}});
   if(epoch!==accountEpoch)throw scopeChanged();state.work_schedule=result.work_schedule;await sync();if(epoch===accountEpoch)toast('Расписание сохранено для аккаунта '+slot+'.');
  }
  if(form.id==='reaction-pacing-form'){
   if(state.reaction_pacing_version!==1)throw new Error('Дождитесь обновления модуля темпа реакций.');
   const values={minute_limit:Number(data.get('minute_limit')),hour_limit:Number(data.get('hour_limit')),interval_seconds:Number(data.get('interval_seconds'))};
   if(!Object.values(values).every(Number.isInteger)||values.minute_limit<1||values.minute_limit>30||values.hour_limit<1||values.hour_limit>777||values.interval_seconds<1||values.interval_seconds>300)throw new Error('Проверьте лимиты и интервал реакций.');
   if(state.account_settings_version===1){const mode=data.get('reactions_enabled');await accountSettings.open({kind:'reactions',settings:values,enabled:mode==='on'?true:mode==='off'?false:null});return;}
   form.querySelector('fieldset').disabled=true;submit.textContent='Сохраняем…';
   const result=await api('/api/account/safety/reaction-pacing',{method:'POST',body:values});
   state.reaction_pacing=result.reaction_pacing;await sync();toast('Темп реакций сохранён для аккаунта '+accountSlot+'.');
  }
  if(form.id==='masslook-task-form'){
   if(!taskFeatures())throw new Error('Дождитесь обновления сервера.');
   const file=data.get('file');if(!file||!file.size||file.size>512*1024)throw new Error('Выберите TXT или CSV размером до 512 КБ.');
   form.querySelector('fieldset').disabled=true;submit.textContent='Создаём задание…';
   const result=await api('/api/masslook/tasks',{method:'POST',body:data});dialog.close();page='jobs';await sync();
   toast(result.replayed?'Задание уже создано.':'Задание создано: '+number(result.total)+' чатов.'+(result.invalid_count?' Некорректных строк пропущено: '+number(result.invalid_count)+'.':''));
  }
  if(form.id==='channel-create-form'){form.querySelector('fieldset').disabled=true;submit.textContent='Создаём канал…';const result=await api('/api/account/channels',{method:'POST',body:{request_id:data.get('request_id'),title:data.get('title'),username:data.get('username'),about:data.get('about'),pin:data.get('pin')==='on',...(workspaceFeatures()?{post_links:data.get('post_links')||'',hide_author:data.get('hide_author')==='on'}:{})}});try{await sync(false);}catch{toast('Канал создан. Список обновится после восстановления связи.');}render();channelResult(result);}
  if(form.id==='people-add-form'){submit.textContent='Добавляем…';const result=await api('/api/people',{method:'POST',body:{username:data.get('username'),request_id:data.get('request_id')}});await refreshImportedPeople();toast(result.replayed?'Пользователь уже в очереди.':'Пользователь в очереди. Проверим профиль и истории.');}
  if(form.id==='people-file-form'){const file=data.get('file');if(!file||!file.size||file.size>512*1024)throw new Error('Выберите TXT или CSV размером до 512 КБ.');form.querySelector('fieldset').disabled=true;submit.textContent='Добавляем пользователей…';const result=await api('/api/people/import',{method:'POST',body:data});await refreshImportedPeople();peopleImportResult(result);}
  if(form.id==='chat-file-form'){const file=data.get('file');if(!file||!file.size||file.size>512*1024)throw new Error('Выберите TXT или CSV размером до 512 КБ.');data.set('start_scans',form.elements.start_scans.checked?'true':'false');data.set('auto_view',form.elements.auto_view?.checked?'true':'false');form.querySelector('fieldset').disabled=true;submit.textContent='Добавляем чаты…';const result=await api('/api/sources/import',{method:'POST',body:data});page='sources';try{await sync(false);}catch{toast('Файл обработан. Список чатов обновится после восстановления связи.');}render();importResult(result);}
  if(form.id==='login-form'){const d=await api('/api/auth/login',{method:'POST',body:{password:data.get('password')}});csrf=d.csrf;authenticated=true;form.reset();dialog.dataset.login='false';dialog.close();await sync();}
  if(form.id==='source-form'){await api('/api/sources',{method:'POST',body:{ref:data.get('ref'),mode:data.get('mode'),max_users:Number(data.get('max_users'))}});dialog.close();page='sources';await sync();toast('Чат добавлен. Теперь можно запустить парсинг и просмотр.');}
  if(form.id==='tdata-form'){const file=data.get('file');if(!file||file.size>20*1024*1024)throw new Error('Выберите ZIP размером до 20 МБ.');submit.textContent='Подключаем… до 90 сек.';await api('/api/account/tdata',{method:'POST',body:data});form.reset();await sync();await refreshProfile();toast('Аккаунт подключён. Добавьте первый чат.');}
  if(form.id==='view-form'){await api('/api/jobs/view',{method:'POST',body:{user_ids:[...selected],delay:Number(data.get('delay'))}});selected.clear();dialog.close();page='jobs';await sync();toast('Просмотр поставлен в очередь.');}
 }catch(err){if(form.id==='channel-create-form'&&err.code==='CHANNEL_CREATE_UNCERTAIN'){form.dataset.uncertain='true';}if(errEl&&errEl.isConnected)showError(errEl,err);else toast(err.message);}
 finally{if(submit.isConnected){submit.disabled=false;submit.innerHTML=original;if(['chat-file-form','people-file-form','channel-create-form','masslook-task-form','reaction-pacing-form','work-schedule-form','discovery-form'].includes(form.id))form.querySelector('fieldset').disabled=false;if(form.dataset?.uncertain){submit.disabled=true;submit.textContent='Проверьте канал в Telegram';}}}
});
let bootRetries=0,bootTimer=null,booting=false,bootRetryAt=0,pollTimer=null,pollRetryAt=0,connectionPending=false;
let backendWakeAttempted=false,backendWakeStartedAt=0,backendWakeFrame=null,backendWakeUrl=null,backendWakeTimer=null,backendWakeConfirmed=false;
let returnedFromWake=window.location?.hash==='#server-started';
if(returnedFromWake)window.history?.replaceState(null,'',window.location.pathname+window.location.search);
function stopBackendWake(){
 clearTimeout(backendWakeTimer);backendWakeTimer=null;
 backendWakeFrame?.remove();backendWakeFrame=null;
}
function openBackendWake(){
 if(!backendWakeUrl||backendWakeConfirmed||!connectionPending||returnedFromWake||document.visibilityState==='hidden')return;
 stopBackendWake();
 window.location.replace(backendWakeUrl.href);
}
function wakeBackendFromBrowser(){
 if(backendWakeAttempted)return;
 backendWakeAttempted=true;
 const raw=document.querySelector('meta[name="story-backend-wake"]')?.content;
 if(!raw)return;
 let url;
 try{url=new URL(raw);}catch{return;}
 if(url.protocol!=='https:'||!url.hostname.endsWith('.onrender.com')||url.port||url.username||url.password||url.pathname!=='/wake'||url.search||url.hash)return;
 backendWakeUrl=url;backendWakeStartedAt=Date.now();backendWakeConfirmed=false;
 // Navigation follows the host's cold-start document. No account data or
 // credentials are included in the URL, frame, message, or public health call.
 const frame=document.createElement('iframe');
 frame.src=url.href;frame.title='Запуск облачного сервера';frame.hidden=true;
 frame.referrerPolicy='no-referrer';frame.setAttribute('aria-hidden','true');frame.setAttribute('tabindex','-1');
 backendWakeFrame=frame;document.body.append(frame);
 backendWakeTimer=setTimeout(openBackendWake,45000);
}
window.addEventListener('message',event=>{
 if(!backendWakeFrame||event.source!==backendWakeFrame.contentWindow||event.origin!==backendWakeUrl?.origin||event.data?.type!=='story-backend-ready')return;
 backendWakeConfirmed=true;stopBackendWake();
 if(connectionPending)resumeBoot();
});
function scheduleBoot(){
 clearTimeout(bootTimer);bootTimer=null;
 if(!connectionPending||document.visibilityState==='hidden')return;
 const remaining=bootRetryAt-Date.now();
 if(remaining<=0){void boot();return;}
 bootTimer=setTimeout(resumeBoot,Math.min(remaining,2147483647));
}
function resumeBoot(){
 if(!connectionPending||document.visibilityState==='hidden')return;
 if(backendWakeStartedAt&&Date.now()-backendWakeStartedAt>=45000&&!backendWakeConfirmed&&!returnedFromWake){openBackendWake();return;}
 scheduleBoot();
}
async function reconnect(){
 dialogViewer.clear();
 if(connectionPending||booting)return;
 clearInterval(pollTimer);pollTimer=null;
 server=false;authenticated=false;connectionPending=true;bootRetryAt=0;bootRetries=0;
 stopBackendWake();backendWakeAttempted=false;backendWakeStartedAt=0;backendWakeConfirmed=false;
 await boot();
}
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='hidden'){clearTimeout(bootTimer);bootTimer=null;clearTimeout(dashboardMidnightTimer);dashboardMidnightTimer=null;}else{if(page==='overview'&&server&&authenticated){const expired=expireDashboardDay();scheduleDashboardMidnight();if(expired)void loadDashboard(true);}resumeBoot();}});
window.addEventListener('online',resumeBoot);
window.addEventListener('pageshow',event=>{if(event.persisted&&server&&authenticated)void reconnect();else resumeBoot();});
function retryDelay(response,fallback){
 const value=response.headers.get('Retry-After');
 if(value===null||!value.trim())return fallback;
 const seconds=Number(value);
 const delay=Number.isFinite(seconds)?Math.ceil(seconds*1000):Date.parse(value)-Date.now();
 return Number.isFinite(delay)&&delay>0?Math.max(1000,delay):fallback;
}
function connectionIssue(status,delay){
 clearTimeout(bootTimer);bootTimer=null;
 const signIn=status===401||status===403;
 connectionPending=!signIn;
 if(signIn)stopBackendWake();
 const waking=!signIn&&!!backendWakeUrl;
 const heading=signIn?'Нужно войти в панель':waking?'Запускаем облачную панель':'Восстанавливаем подключение';
 const message=signIn?'Откройте личную панель через вход с ChatGPT.':waking?'Подключаем автоматически. Если фоновый запуск не завершится, откроем страницу сервера и вернём вас в панель.':'Сервер пока недоступен. Подключение повторится автоматически, пока эта страница открыта.';
 const attempt=++bootRetries;
 const wait=signIn?0:delay??Math.min(60000,5000*2**Math.floor((attempt-1)/3));
 bootRetryAt=Date.now()+wait;
 app.innerHTML=`<div class='boot connection-state' data-connection-state='${signIn?'signin':waking?'waking':'unavailable'}'><span class='brand-mark'>Z</span><h1>${heading}</h1><p>${message}</p>${signIn?'':progressTrack('Ждём подключения')}${signIn?`<a class='btn primary' href='/signin-with-chatgpt?return_to=%2F' target='_top'>Войти через ChatGPT</a>`:`<p class='connection-retry' role='status'>Нажимать «Повторить» не нужно.</p>${backendWakeUrl?`<button class='btn light' type='button' data-action='wake-server'>Открыть запуск сервера</button>`:''}`}</div>`;
 scheduleBoot();
}
function hostingPause(resumeAfter){
 stopBackendWake();backendWakeAttempted=false;backendWakeStartedAt=0;backendWakeConfirmed=false;backendWakeUrl=null;
 connectionPending=true;
 bootRetryAt=Math.max(Date.now()+60000,Number(resumeAfter)*1000||0);
 app.innerHTML=`<div class='boot connection-state' data-connection-state='hosting-quota'><span class='brand-mark'>Z</span><h1>Лимит хостинга исчерпан</h1><p>Render приостановил сервер: исчерпаны 5 ГБ исходящего трафика за месяц. После обновления квоты приложение повторит подключение автоматически.</p><p class='connection-retry' role='status'>Новая автоматическая проверка: ${esc(date(bootRetryAt/1000))}.</p></div>`;
 scheduleBoot();
}
function backendUpdatePending(){
 stopBackendWake();backendWakeAttempted=false;backendWakeStartedAt=0;backendWakeConfirmed=false;backendWakeUrl=null;server=false;
 connectionPending=true;bootRetryAt=Date.now()+60000;
 app.innerHTML=`<div class='boot connection-state' data-connection-state='backend-update'><span class='brand-mark'>Z</span><h1>Ожидаем обновления сервера</h1><p>Интерфейс ZAVOD 2.1 опубликован. Новая серверная версия ещё не запущена после остановки хостинга. Проверим снова автоматически.</p></div>`;
 scheduleBoot();
}
function startPolling(){
 if(pollTimer!==null)return;
 pollTimer=setInterval(async()=>{
  if(!server||!authenticated||polling||accountWrites||profileBusy||Date.now()<pollRetryAt||document.visibilityState!=='visible'||dialog.open||document.activeElement?.matches('input,select,textarea')||document.querySelector('.schedule-card details[open],.discovery-card details[open]'))return;
  polling=true;
  try{await sync(page!=='account'&&page!=='channels');}
  catch(err){if(err.status===429){pollRetryAt=Date.now()+err.retryAfter;toast('Сервер запросил паузу. Обновление данных повторится позже.');}else if(!err.status||[502,503,504].includes(err.status)){await reconnect();}else toast(err.message);}
  finally{polling=false;}
 },5000);
}
function bootStage(text,step){
 app.innerHTML=`<div class='boot'><span class='brand-mark'>Z</span><div class="boot-stage" role="status">${stepBar(text,step,3)}</div></div>`;
}
async function boot(){
 if(booting||Date.now()<bootRetryAt||document.visibilityState==='hidden')return;
 clearTimeout(bootTimer);bootTimer=null;booting=true;connectionPending=true;
 bootStage('Подключаемся к рабочему серверу…',1);
 try{
  wakeBackendFromBrowser();
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),65000);
  let response,h;
  try{
   response=await fetch('/health',{headers:{Accept:'application/json'},credentials:'same-origin',cache:'no-store',signal:controller.signal});
   if(!response.ok){let detail;try{detail=await response.json();}catch{}if(detail?.reason==='hosting_monthly_quota'){hostingPause(detail.resume_after);return;}connectionIssue(response.status,retryDelay(response,response.status===429?30000:5000));return;}
   h=await response.json();
  }finally{clearTimeout(timeout);}
  // Preview is an explicit server mode, never a fallback for HTTP or network errors.
  if(h?.service==='story-preview'){server=false;authenticated=false;connectionPending=false;stopBackendWake();bootRetries=0;bootRetryAt=0;render();return;}
  if(h?.service!=='story-cloud'||h.ok!==true){connectionIssue('invalid');return;}
  server=true;
  if(h.ready===false){connectionIssue('waking');return;}
  try{
   bootStage('Проверяем доступ к панели',2);
   const d=await api('/api/auth/me',{authPrompt:false});
   csrf=d.csrf;
   bootStage('Загружаем аккаунты и задания',3);
   const nextState=await api('/api/state',{authPrompt:false});
   state=verifyServerState(nextState);authenticated=true;
  }catch(err){
   authenticated=false;
   if(err.code==='SERVER_UPDATE_REQUIRED'){backendUpdatePending();return;}
   if(err.status===401){connectionPending=false;stopBackendWake();render();showLogin();startPolling();return;}
   connectionIssue(err.status||0,err.status===429?err.retryAfter:undefined);return;
  }
  bootRetries=0;bootRetryAt=0;pollRetryAt=0;connectionPending=false;returnedFromWake=false;stopBackendWake();
  render();startPolling();await loadDashboard();
 }catch{connectionIssue(0);}
 finally{booting=false;}
}
boot();
