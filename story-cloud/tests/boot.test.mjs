import {test} from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFile} from 'node:fs/promises';
import {webcrypto} from 'node:crypto';

const source=await readFile(new URL('../app/static/app.js',import.meta.url),'utf8');
const healthy={ok:true,service:'story-cloud',ready:true};
const emptyState={account:null,proxy:null,accounts:[],active_account:1,max_accounts:15,module_version:2,workspace_version:1,sources:[],jobs:[],events:[],stats:{people:0,active:0,views_24h:0},view_limit_24h:200};
const json=(data,status=200,headers={})=>Response.json(data,{status,headers});

// Run the actual browser script with a small DOM boundary and a controllable clock.
// No Telegram calls, browser installation, or live credentials are involved.
async function harness(responder,wakeUrl='',returned=false,localStorage){
 let clock=Date.now(),id=0;
 const timers=new Map(),intervals=new Map(),handlers={},requests=[];
 const frames=[],navigations=[];
 const el=()=>({innerHTML:'',textContent:'',dataset:{},open:false,isConnected:true,contentWindow:{},setAttribute(){},remove(){this.removed=true;},classList:{add(){},remove(){}},replaceChildren(...children){this.innerHTML='';this.textContent=children.map(c=>c.textContent).join('');},append(child){this.textContent+=child.textContent;},addEventListener(){},showModal(){this.open=true;},close(){this.open=false;}});
 const elements={'#app':el(),'#dialog':el(),'#toast':el(),'#people-add-error':el(),'#people-file-error':el(),'#profile-about-error':el(),'#profile-channel-error':el(),'#channel-create-error':el()};
 if(wakeUrl)elements['meta[name="story-backend-wake"]']={content:wakeUrl};
 const document={body:{append(frame){frames.push(frame);}},querySelector:selector=>elements[selector]||null,getElementById:id=>elements['#'+id]||null,createElement:()=>el(),querySelectorAll:()=>[],visibilityState:'visible',activeElement:null,
  addEventListener(type,handler){(handlers[type]??=[]).push(handler);}};
 class ClockDate extends Date{static now(){return clock;}}
 class BrowserFormData extends FormData{constructor(form){super();for(const [name,value] of Object.entries(form?.fields||{}))for(const item of (Array.isArray(value)?value:[value]))this.append(name,item);}}
 const window={scrollTo(){},location:{hash:returned?'#server-started':'',pathname:'/',search:'',replace:url=>navigations.push(url)},history:{replaceState(){}},addEventListener(type,handler){(handlers['window:'+type]??=[]).push(handler);}};
 if(localStorage)window.localStorage=localStorage;
 const context=vm.createContext({console,document,window,Date:ClockDate,Intl,Set,URL,URLSearchParams,FormData:BrowserFormData,AbortController,crypto:webcrypto,
  fetch:async(path,options)=>{requests.push({path,options});return responder(path,requests.length,options);},
  setTimeout(fn,delay){const next=++id;timers.set(next,{fn,delay,due:clock+delay});return next;},clearTimeout(key){timers.delete(key);},
  setInterval(fn,delay){const next=++id;intervals.set(next,{fn,delay});return next;},clearInterval(key){intervals.delete(key);}});
 await vm.runInContext(source,context);
 async function settle(){for(let i=0;i<12;i++)await new Promise(resolve=>setImmediate(resolve));}
 await settle();
 return {elements,timers,intervals,requests,context,frames,navigations,settle,
  async submitExisting(form){for(const handler of handlers.submit||[])await handler({target:form,preventDefault(){}});await settle();},
  async changeField(id,value){for(const handler of handlers.change||[])await handler({target:{id,value,closest:()=>null}});await settle();},
  async changeElement(target){for(const handler of handlers.change||[])await handler({target});await settle();},
  async retry(){const entry=[...timers.entries()].filter(([,t])=>t.delay!==6500).sort((a,b)=>a[1].due-b[1].due)[0];assert(entry,'Expected a scheduled retry');const [key,timer]=entry;timers.delete(key);clock=Math.max(clock,timer.due);await timer.fn();await settle();},
  async message(event){for(const handler of handlers['window:message']||[])await handler(event);await settle();},
  async visibility(value){document.visibilityState=value;for(const handler of handlers.visibilitychange||[])await handler();await settle();},
  async clickRetry(){const target={dataset:{action:'retry-boot'},disabled:false,isConnected:true};for(const handler of handlers.click||[])await handler({target:{closest:()=>target},preventDefault(){}});await settle();},
  async clickAction(action,data={}){const target={dataset:{action,...data},disabled:false,isConnected:true};for(const handler of handlers.click||[])await handler({target:{closest:()=>target},preventDefault(){}});await settle();},
  async submitForm(id,fields,dataset={}){
   const submit={innerHTML:'Добавить',textContent:'Добавить',isConnected:true,disabled:false},fieldset={disabled:false},saved=el(),error=el();
   const form={id,fields,dataset,isConnected:true,elements:Object.fromEntries(Object.entries(fields).map(([k,v])=>[k,{value:v,checked:v==='on'}])),
    matches:selector=>selector==='.profile-form'?id.startsWith('profile-'):selector==='.channel-username-form'?id==='channel-username-form':false,
    querySelector:selector=>selector==='fieldset'?fieldset:selector==='.profile-saved'?saved:selector==='.inline-error'?error:submit};
   for(const handler of handlers.submit||[])await handler({target:form,preventDefault(){}});await settle();return {submit,fieldset,form,saved,error};
  },
  advance(ms){clock+=ms;},
  async poll(){assert.equal(intervals.size,1);await [...intervals.values()][0].fn();},
 };
}

function normal(path){if(path.startsWith('/api/proxies?'))return json({proxies:[],total:0,selected:null});if(path==='/health')return json(healthy);if(path==='/api/auth/me')return json({csrf:'test-csrf'});if(path==='/api/state')return json(emptyState);throw new Error('Unexpected request');}

function optimizedState(extra={}){
 const account={slot:1,user_id:'90000',name:'Synthetic owner',username:'owner',created_at:1};
 const task=(id,name,status)=>({id,name,status,filename:'groups.txt',total:2,checked:20,found:3,viewed:4,reacted:0,done:0,failed:0,cancelled:0});
 return {...emptyState,account,accounts:[account],task_version:3,task_delete_version:1,max_file_chats:500,
  task_bulk_version:1,chat_report_version:1,reaction_report_version:1,discovery_version:1,
  discovery:{settings:{hour_limit:300,day_limit:1500,cache_seconds:120},hour_used:12,day_used:100,next_available_at:0},
  reaction_reason_labels:{disabled:'Автореакции выключены',premium_rule:'Premium: не выбран правилом'},
  masslook_tasks:[task('first','Первая задача','queued'),task('second','Вторая задача','done')],...extra};
}

function dashboardFixture(scope='all',slot=1,extra={}){
 const stamp=1796760000,account={slot,user_id:'90000',name:'Dashboard owner',username:'owner',created_at:1};
 return {version:1,scope,active_account:slot,as_of:stamp,window_start:stamp-86400,window_seconds:86400,
  totals:{views:155,authors:67,reactions:22,unconfirmed_stories:3,unconfirmed_reactions:1},
  accounts:[{slot,account,status:'waiting',stats:{views:155,authors:67,reactions:22,unconfirmed_stories:3,unconfirmed_reactions:1},tasks:{running:0,waiting:1},
   view_budget:{used:158,limit:777,remaining:619,confirmed:155,unconfirmed:3},reaction_budget:{used:23,limit:777,remaining:754},
   discovery:{settings:{hour_limit:300,day_limit:1500},hour_used:21,day_used:100,next_available_at:stamp+100},
   safety:{blocked:false,reactions_enabled:false},schedule:{allowed:false,next_open_at:stamp+3600},cooldown_until:0,waits:[{pause_reason:'manual',steps:2,next_run:0}]}],
  tasks:{waiting:1},series:Array.from({length:24},(_,i)=>({start:stamp-86400+i*3600,end:stamp-86400+(i+1)*3600,views:i===23?155:0,reactions:i===23?22:0})),future_records:0,...extra};
}
function dashboardTaskFixture(id='task-one',extra={}){
 return {active_account:1,as_of:1796760000,period:'lifetime',task:{id,kind:'task',name:'Задание '+id,created_at:1796700000,status:'waiting'},
  totals:{checked:2198,found:107,viewed:159,reacted:22,unconfirmed:38,query_count:13,cache_hits:9,work_ms:180000,tracked_steps:2,checks_per_minute:72},
  steps:{done:4,waiting:1,queued:95},total_steps:100,finished_steps:4,failed_runs:1,reaction_stats:{disabled:5},current:{message:'Ожидаем расписание',next_run:0},metrics_note:'Метрики учитываются с обновления.',...extra};
}
function dashboardResponder(path,count,options){
 if(path==='/api/state')return json(optimizedState({dashboard_version:1}));
 if(path.startsWith('/api/dashboard?'))return json(dashboardFixture(new URL('https://example.test'+path).searchParams.get('scope')));
 if(path.startsWith('/api/dashboard/tasks?'))return json({active_account:1,tasks:[{id:'task-one',kind:'task',name:'Первая задача',filename:'groups.txt'}],offset:0,limit:50,total:1});
 if(path==='/api/dashboard/tasks/task/task-one')return json(dashboardTaskFixture());
 return normal(path);
}

function zavodTwoState(slot=1,extra={}){
 const accounts=[1,30].map(slot=>({slot,user_id:String(90000+slot),name:'Owner '+slot,username:'owner_'+slot,
  first_name:'Owner',last_name:String(slot),created_at:1,profile_loaded:true,about:'Описание',has_avatar:false}));
 return {...emptyState,max_accounts:30,active_account:slot,account:accounts.find(a=>a.slot===slot),accounts,
  safety_version:1,account_safety:{blocked:false},profile_generator_version:2,profile_generation:null,...extra};
}
function generatedProfile(id='synthetic-request',extra={}){
 return {id,status:'done',plan:{first_name:'Виктория ✊',last_name:'Смотри закреп',username:'alina_a1234567',about:'«Вдохновение рядом»'},
  steps:Object.fromEntries(['about','name','username','photo'].map(f=>[f,{status:'done',message:'Подтверждено Telegram.'}])),
  next_allowed_at:Math.floor(Date.now()/1000)+600,avatar_url:'/api/account/profile/generator/avatar/draw1_0123456789abcdef0123456789abcdef',message:'Профиль обновлён.',...extra};
}
function zavodTwoResponder(path,count,options){
 const slot=Number(options?.headers?.['X-Story-Account']||1);
 if(path==='/api/state')return json(zavodTwoState(slot));
 if(path==='/api/account/profile')return json({account:zavodTwoState(slot).account});
 return normal(path);
}

// Selected preference writes use fresh account identities and a separate confirmation.
function selectedSettingsState(slot=1,extra={}){
 const accounts=[1,51,75].map(slot=>({slot,user_id:String(90000+slot),name:'Owner '+slot,username:'owner_'+slot,created_at:1,profile_loaded:true}));
 return zavodTwoState(slot,{accounts,account:accounts.find(a=>a.slot===slot),max_accounts:75,queue_slots:75,
  account_settings_version:1,discovery_version:1,discovery:{settings:{hour_limit:300,day_limit:2500,cache_seconds:120}},
  reaction_pacing_version:1,reaction_pacing:{settings:{minute_limit:1,hour_limit:7,interval_seconds:10},day_limit:777,effective_interval:10},
  account_safety:{blocked:false,reactions_enabled:false},...extra});
}
function selectedSettingsResponder(overrides={}){
 return (path,count,options)=>{
  if(overrides[path])return overrides[path](options);
  const slot=Number(options?.headers?.['X-Story-Account']||1);
  if(path==='/api/state')return json(selectedSettingsState(slot));
  if(path==='/api/account/profile')return json({account:selectedSettingsState(slot).account});
  if(path==='/api/accounts/settings')return json({accounts:selectedSettingsState().accounts.map(a=>({...a,blocked:false,reactions_enabled:false})),max_accounts:75});
  if(path.startsWith('/api/accounts/settings/')){
   const rows=JSON.parse(options.body).targets;
   return json({ok:true,applied:rows.length,skipped:0,failed:0,results:rows.map(a=>({...a,status:'applied'}))});
  }
  return normal(path);
 };
}
const preferenceWrites=h=>h.requests.filter(r=>r.options?.method==='POST'&&r.path.includes('/settings/'));
const settingsCheck=(h,slot,checked)=>h.changeElement({dataset:{settingsSlot:String(slot),settingsToken:h.elements['#dialog'].dataset.settings},checked});
const confirmSettings=h=>h.clickAction('settings-apply',{token:h.elements['#dialog'].dataset.settings});

test('Budget drafts open selection without writing, default to current, and apply only chosen bound identities',async()=>{
 const h=await harness(selectedSettingsResponder());await h.clickAction('go-account');
 assert.match(h.elements['#app'].innerHTML,/Выбрать аккаунты/);
 await h.submitForm('discovery-form',{hour_limit:'125',day_limit:'750',cache_seconds:'90'});
 assert.equal(preferenceWrites(h).length,0);
 const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/125 в час, 750 в сутки/);
 assert.match(html,/data-settings-slot='1'[^>]*checked/);
 assert.doesNotMatch(html,/data-settings-slot='75'[^>]*checked/);
 await settingsCheck(h,1,false);await settingsCheck(h,75,true);
 vm.runInContext('state.discovery.settings.hour_limit=999',h.context);
 await confirmSettings(h);
 const [request]=preferenceWrites(h);assert.equal(preferenceWrites(h).length,1);
 assert.equal(request.path,'/api/accounts/settings/discovery');
 assert.deepEqual(JSON.parse(request.options.body),{targets:[{slot:75,user_id:'90075'}],settings:{hour_limit:125,day_limit:750,cache_seconds:90}});
 assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
 assert.match(h.elements['#dialog'].innerHTML,/Сохранено: 1/);
});

test('Pacing and enabling can be one write, and protected accounts cannot be selected for enabling',async()=>{
 const accounts=selectedSettingsState().accounts.map(a=>({...a,blocked:a.slot===51,reactions_enabled:false}));
 const h=await harness(selectedSettingsResponder({'/api/accounts/settings':()=>json({accounts})}));
 await h.submitForm('reaction-pacing-form',{minute_limit:'3',hour_limit:'45',interval_seconds:'20',reactions_enabled:'on'});
 assert.match(h.elements['#dialog'].innerHTML,/Автореакции включатся/);
 assert.match(h.elements['#dialog'].innerHTML,/data-settings-slot='51'[^>]*disabled/);
 await h.clickAction('settings-all',{token:h.elements['#dialog'].dataset.settings});
 await settingsCheck(h,51,true);await confirmSettings(h);
 const body=JSON.parse(preferenceWrites(h)[0].options.body);
 assert.deepEqual(body,{targets:[{slot:1,user_id:'90001'},{slot:75,user_id:'90075'}],settings:{minute_limit:3,hour_limit:45,interval_seconds:20},enabled:true});
});

test('Pacing keeps enable state by default, and explicit off can include protected accounts',async()=>{
 const h=await harness(selectedSettingsResponder());
 await h.submitForm('reaction-pacing-form',{minute_limit:'3',hour_limit:'45',interval_seconds:'20',reactions_enabled:'keep'});
 await confirmSettings(h);
 assert.equal('enabled' in JSON.parse(preferenceWrites(h)[0].options.body),false);
 const accounts=selectedSettingsState().accounts.map(a=>({...a,blocked:true,reactions_enabled:true}));
 const off=await harness(selectedSettingsResponder({'/api/accounts/settings':()=>json({accounts})}));
 await off.clickAction('safety-reactions',{enabled:'false'});
 assert.equal(preferenceWrites(off).length,0);
 await off.clickAction('settings-all',{token:off.elements['#dialog'].dataset.settings});await confirmSettings(off);
 const body=JSON.parse(preferenceWrites(off)[0].options.body);
 assert.equal(body.enabled,false);assert.equal(body.targets.length,3);assert.equal('settings' in body,false);
});

test('Empty selection, cancellation, replaced modals, and stale tokens cannot write preferences',async()=>{
 const h=await harness(selectedSettingsResponder());
 const draft={hour_limit:'125',day_limit:'750',cache_seconds:'90'};
 await h.submitForm('discovery-form',draft);const old=h.elements['#dialog'].dataset.settings;
 await h.clickAction('settings-none',{token:old});await confirmSettings(h);
 assert.equal(preferenceWrites(h).length,0);
 await h.clickAction('close-dialog');await h.clickAction('settings-apply',{token:old});
 assert.equal(preferenceWrites(h).length,0);
 await h.submitForm('discovery-form',draft);await h.clickAction('settings-apply',{token:old});
 assert.equal(preferenceWrites(h).length,0);
 await h.clickAction('help');await confirmSettings(h);
 assert.equal(preferenceWrites(h).length,0);
});

test('Changing active account invalidates a previous selection and never retargets its draft',async()=>{
 const h=await harness(selectedSettingsResponder());
 await h.submitForm('discovery-form',{hour_limit:'125',day_limit:'750',cache_seconds:'90'});
 const token=h.elements['#dialog'].dataset.settings;
 await h.changeField('account-picker','75');await h.clickAction('settings-apply',{token});
 assert.equal(preferenceWrites(h).length,0);
});

test('A closed loading picker stays closed when the fresh account list arrives',async()=>{
 let release;
 const h=await harness(selectedSettingsResponder({'/api/accounts/settings':()=>new Promise(resolve=>release=()=>resolve(json({accounts:selectedSettingsState().accounts})))}));
 const loading=h.clickAction('safety-reactions',{enabled:'true'});await h.settle();
 await h.clickAction('close-dialog');release();await loading;
 assert.equal(h.elements['#dialog'].open,false);assert.equal(preferenceWrites(h).length,0);
});

test('Search preserves explicit selections and account text is escaped',async()=>{
 const accounts=selectedSettingsState().accounts.map(a=>({...a,name:a.slot===51?'<img src=x onerror=alert(1)>':a.name}));
 const h=await harness(selectedSettingsResponder({'/api/accounts/settings':()=>json({accounts})}));
 await h.clickAction('safety-reactions',{enabled:'true'});
 assert.match(h.elements['#dialog'].innerHTML,/&lt;img src=x/);
 assert.doesNotMatch(h.elements['#dialog'].innerHTML,/<img src=x/);
 h.elements['#settings-account-list']={innerHTML:''};h.elements['#settings-selected-count']={textContent:''};
 await settingsCheck(h,75,true);vm.runInContext("accountSettings.search('75')",h.context);
 assert.match(h.elements['#settings-account-list'].innerHTML,/data-settings-slot='75'[^>]*checked/);
 assert.doesNotMatch(h.elements['#settings-account-list'].innerHTML,/data-settings-slot='1'/);
 assert.equal(h.elements['#settings-selected-count'].textContent,'Выбрано: 2 из 3');
 await confirmSettings(h);assert.deepEqual(JSON.parse(preferenceWrites(h)[0].options.body).targets.map(a=>a.slot),[1,75]);
});

test('Pending selected writes prevent duplicates and switching; losing the reply never triggers replay',async()=>{
 let release;
 const h=await harness(selectedSettingsResponder({'/api/accounts/settings/reactions':()=>new Promise(resolve=>release=()=>resolve(json({detail:'Storage unavailable'},503)))}));
 await h.clickAction('safety-reactions',{enabled:'true'});
 const writing=confirmSettings(h);await h.settle();await confirmSettings(h);await h.changeField('account-picker','75');
 assert.equal(preferenceWrites(h).length,1);assert.equal(vm.runInContext('accountSlot',h.context),1);
 release();await writing;assert.match(h.elements['#dialog'].innerHTML,/могла сохраниться/);
 await confirmSettings(h);assert.equal(preferenceWrites(h).length,1);
});

test('Partial results name skipped accounts without injecting server text into the modal',async()=>{
 const h=await harness(selectedSettingsResponder({'/api/accounts/settings/reactions':()=>json({applied:1,skipped:1,failed:0,results:[{slot:1,status:'applied'},{slot:75,status:'skipped',message:'<script>busy</script>'}]})}));
 await h.clickAction('safety-reactions',{enabled:'true'});await h.clickAction('settings-all',{token:h.elements['#dialog'].dataset.settings});await confirmSettings(h);
 assert.match(h.elements['#dialog'].innerHTML,/Сохранено: 1. Пропущено: 1/);
 assert.match(h.elements['#dialog'].innerHTML,/Аккаунт 75: &lt;script&gt;busy/);
 assert.doesNotMatch(h.elements['#dialog'].innerHTML,/<script>/);
});

test('ZAVOD 2.1 uses thirty slots and keeps the fifteen-slot backend fallback usable',async()=>{
 const h=await harness(zavodTwoResponder);await h.clickAction('go-account');
 assert.match(h.elements['#app'].innerHTML,/2 из 30 подключено/);assert.match(h.elements['#app'].innerHTML,/<option value='30'/);
 assert.match(h.elements['#app'].innerHTML,/ZAVOD <span>2\.1<\/span>/);
 await h.changeField('account-picker','30');assert.equal(vm.runInContext('accountSlot',h.context),30);
 assert.match(h.elements['#app'].innerHTML,/Аккаунт 30 · Профиль/);
 assert(h.requests.some(r=>r.path==='/api/account/profile'&&r.options.headers['X-Story-Account']==='30'));
 const old=await harness(path=>path==='/api/state'?json(optimizedState()):normal(path));
 assert.doesNotMatch(old.elements['#app'].innerHTML,/<option value='30'/);assert.equal(vm.runInContext('accountLimit()',old.context),15);
});

test('The blue generator control sits below recovery and is hidden without its capability',async()=>{
 const h=await harness(zavodTwoResponder);await h.clickAction('go-account');const html=h.elements['#app'].innerHTML;
 assert.match(html,/data-action='recovery-open'[\s\S]*id='profile-generator-controls'[\s\S]*class='btn primary' data-action='generate-profile'/);
 assert.match(html,/русское женское имя со смайликом/);
 const old=await harness((path,count,options)=>path==='/api/state'?json(zavodTwoState(1,{profile_generator_version:undefined})):zavodTwoResponder(path,count,options));
 await old.clickAction('go-account');assert.doesNotMatch(old.elements['#app'].innerHTML,/data-action='generate-profile'/);
 await old.clickAction('generate-profile');assert(!old.requests.some(r=>r.path==='/api/account/profile/generate'));
});

test('Generator sends one scoped CSRF request and locks account changes and repeated clicks',async()=>{
 let release,latest=null;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(1,{profile_generation:latest}));
  if(path==='/api/account/profile/generate')return new Promise(resolve=>release=()=>{latest=generatedProfile(JSON.parse(options.body).request_id);resolve(json({generation:latest}));});
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');const pending=h.clickAction('generate-profile');await h.settle();
 await h.changeField('account-picker','30');assert.equal(vm.runInContext('accountSlot',h.context),1);
 await h.clickAction('generate-profile');assert.equal(h.requests.filter(r=>r.path==='/api/account/profile/generate').length,1);
 release();await pending;const write=h.requests.find(r=>r.path==='/api/account/profile/generate');
 assert.equal(write.options.headers['X-Story-Account'],'1');assert.equal(write.options.headers['X-CSRF-Token'],'test-csrf');
 assert.match(JSON.parse(write.options.body).request_id,/^[a-f0-9-]{36}$/);
 assert.match(h.elements['#dialog'].innerHTML,/Виктория ✊/);assert.match(h.elements['#dialog'].innerHTML,/Смотри закреп/);
 assert.doesNotMatch(h.elements['#dialog'].innerHTML,/виртуальн/i);
 assert.match(h.elements['#dialog'].innerHTML,/draw1_[0-9a-f]{32}\?account=1/);assert.equal(vm.runInContext('profileBusy',h.context),false);
 await h.clickAction('generate-profile');assert.equal(h.requests.filter(r=>r.path==='/api/account/profile/generate').length,1);
});

test('A lost generator reply is recovered by a read without sending the four fields again',async()=>{
 let id;
 const h=await harness((path,count,options)=>{
  if(path==='/api/account/profile/generate'){id=JSON.parse(options.body).request_id;throw new Error('Synthetic lost response');}
  if(path.startsWith('/api/account/profile/generate/'))return json({generation:generatedProfile(id,{status:'uncertain',steps:{photo:{status:'uncertain',message:'Проверьте Telegram.'}}})});
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');await h.clickAction('generate-profile');
 assert.equal(h.requests.filter(r=>r.path==='/api/account/profile/generate').length,1);
 assert(h.requests.some(r=>r.path==='/api/account/profile/generate/'+id));
 assert.match(h.elements['#dialog'].innerHTML,/Не подтверждено/);assert.equal(vm.runInContext('generationPendingId',h.context),'');
});

test('Retry after a missing generator journal uses the original idempotency key',async()=>{
 let attempts=0;
 const h=await harness((path,count,options)=>{
  if(path==='/api/account/profile/generate'){attempts++;if(attempts===1)throw new Error('Synthetic interrupted request');return json({generation:generatedProfile(JSON.parse(options.body).request_id)});}
  if(path.startsWith('/api/account/profile/generate/'))return json({detail:'Not found'},404);
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');await h.clickAction('generate-profile');await h.clickAction('generate-profile');
 const writes=h.requests.filter(r=>r.path==='/api/account/profile/generate');assert.equal(writes.length,2);
 assert.equal(JSON.parse(writes[0].options.body).request_id,JSON.parse(writes[1].options.body).request_id);
});

test('Restricted accounts never send generator writes and result fields remain escaped',async()=>{
 const blocked=await harness((path,count,options)=>path==='/api/state'?json(zavodTwoState(1,{account_safety:{blocked:true,message:'Restricted'}})):zavodTwoResponder(path,count,options));
 await blocked.clickAction('go-account');await blocked.clickAction('generate-profile');assert(!blocked.requests.some(r=>r.path==='/api/account/profile/generate'));
 const h=await harness((path,count,options)=>path==='/api/account/profile/generate'?json({generation:generatedProfile('example',{plan:{first_name:'<script>bad</script>',last_name:'<img src=x>',about:'<unsafe>'},avatar_url:'https://untrusted.test/track.png'})}):zavodTwoResponder(path,count,options));
 await h.clickAction('go-account');await h.clickAction('generate-profile');
 assert.match(h.elements['#dialog'].innerHTML,/&lt;script&gt;bad/);assert.doesNotMatch(h.elements['#dialog'].innerHTML,/<script>|<img src=x>|untrusted\.test/);
});

test('Unchanged generator polling retains the existing preview and report DOM',async()=>{
 const h=await harness((path,count,options)=>path==='/api/state'?json(zavodTwoState(1,{profile_generation:generatedProfile()})):zavodTwoResponder(path,count,options));
 let replacements=0;const result={dataset:{},querySelector:()=>null};
 Object.defineProperty(result,'innerHTML',{set(){replacements++;}});h.elements['#profile-generator-status']=result;
 vm.runInContext('updateGeneratorPanel();updateGeneratorPanel()',h.context);assert.equal(replacements,1);
 vm.runInContext("state.profile_generation.message='Новый результат';updateGeneratorPanel()",h.context);assert.equal(replacements,2);
});

test('Connected account cards start folded while all thirty slots remain in the header picker',async()=>{
 const h=await harness(zavodTwoResponder);await h.clickAction('go-account');const html=h.elements['#app'].innerHTML;
 assert.match(html,/<details class='account-list' data-keep='account-list'><summary>/);
 assert.match(html,/<option value='30'/);assert.match(html,/data-action='select-account' data-slot='30'/);
});

test('Dashboard separates stories, unique authors and unknown attempts with a 24-hour chart',async()=>{
 const h=await harness(dashboardResponder);const html=h.elements['#app'].innerHTML;
 assert.match(html,/Дашборд/);assert.match(html,/Уникальных авторов/);assert.match(html,/Без повторов между аккаунтами/);
 assert.match(html,/Историй без подтверждения/);assert.match(html,/У одного автора бывает несколько историй/);
 assert.match(html,/Автореакции выключены/);assert.match(html,/Ручная пауза/);assert.match(html,/Следующий запуск/);
 assert.match(html,/dashboard-enabled/);assert.match(html,/>Обзор</);assert.match(html,/id='dashboard-hour'/);
 assert.equal(h.requests.filter(r=>r.path.startsWith('/api/dashboard?')).length,1);
 assert(!h.requests.some(r=>r.options.method&&r.options.method!=='GET'));
 await h.changeField('dashboard-hour','0');assert.match(h.elements['#app'].innerHTML,/<option value='0' selected>/);
 const old=await harness(path=>path==='/api/state'?json(optimizedState()):normal(path));
 assert(!old.requests.some(r=>r.path.startsWith('/api/dashboard')));assert.doesNotMatch(old.elements['#app'].innerHTML,/dashboard-enabled/);
});

test('Dashboard account mode and task reports are scoped and use different reporting periods',async()=>{
 const h=await harness(dashboardResponder);
 assert(!h.requests.some(r=>r.path.startsWith('/api/dashboard/tasks')));
 await h.clickAction('dashboard-mode',{mode:'account'});
 const accountRead=h.requests.find(r=>r.path==='/api/dashboard?scope=account');assert.equal(accountRead.options.headers['X-Story-Account'],'1');
 await h.clickAction('dashboard-mode',{mode:'task'});const html=h.elements['#app'].innerHTML;
 assert.match(html,/За всё время задания/);assert.match(html,/Повторные проверки в разных чатах/);assert.match(html,/Нагрузк|нагрузк/);
 assert.match(html,/Метрики учитываются с обновления/);assert.match(html,/Реакции: решения и результаты/);
 assert.doesNotMatch(html,/id='dashboard-hour'/);assert.match(html,/id='dashboard-task-picker'/);
 assert.equal(h.requests.filter(r=>r.path==='/api/dashboard/tasks/task/task-one').length,1);
});

test('Dashboard refresh is throttled and stops when the page is closed or hidden',async()=>{
 const h=await harness(dashboardResponder);const reads=()=>h.requests.filter(r=>r.path.startsWith('/api/dashboard?')).length;
 await h.poll();h.advance(29999);await h.poll();assert.equal(reads(),1);
 h.advance(1);await h.poll();assert.equal(reads(),2);
 await h.visibility('hidden');h.advance(60000);await h.poll();assert.equal(reads(),2);
 await h.visibility('visible');await h.clickAction('go-jobs');h.advance(60000);await h.poll();assert.equal(reads(),2);
 await vm.runInContext("go('overview')",h.context);assert.equal(reads(),3);
});

test('Dashboard ETags keep cached data private and a newer mode rejects a late response',async()=>{
 let release,slow=false;
 const h=await harness((path,count,options)=>{
  if(path==='/api/dashboard?scope=all'){
   if(slow)return new Promise(resolve=>release=resolve);
   return options.headers['If-None-Match']?new Response(null,{status:304}):json(dashboardFixture(),200,{ETag:'"dashboard-one"'});
  }
  return dashboardResponder(path,count,options);
 });
 await h.clickAction('dashboard-refresh');const reads=h.requests.filter(r=>r.path==='/api/dashboard?scope=all');
 assert.equal(reads[1].options.headers['If-None-Match'],'"dashboard-one"');assert.equal(reads[1].options.cache,'no-store');
 slow=true;const refresh=h.clickAction('dashboard-refresh');await h.settle();
 await h.clickAction('dashboard-mode',{mode:'account'});release(json(dashboardFixture('all',1,{totals:{views:999999}})));await refresh;
 assert.equal(vm.runInContext('dashboardData.scope',h.context),'account');assert.doesNotMatch(h.elements['#app'].innerHTML,/999.?999/);
});

test('Switching account discards an old dashboard response and clears the task selection',async()=>{
 let release;
 const first=optimizedState({dashboard_version:1}),second={...first.account,slot:2,user_id:'90002',name:'Second dashboard'};
 const h=await harness((path,count,options)=>{
  const slot=Number(options?.headers?.['X-Story-Account']||1);
  if(path==='/api/state')return json({...first,accounts:[first.account,second],active_account:slot,account:slot===2?second:first.account});
  if(path==='/api/dashboard?scope=account'&&slot===1)return new Promise(resolve=>release=resolve);
  if(path.startsWith('/api/dashboard?'))return json(dashboardFixture(new URL('https://example.test'+path).searchParams.get('scope'),slot));
  return normal(path);
 });
 const opening=h.clickAction('dashboard-mode',{mode:'account'});await h.settle();
 await vm.runInContext('selectAccount(2)',h.context);release(json(dashboardFixture('account',1)));await opening;
 assert.equal(vm.runInContext('dashboardData.active_account',h.context),2);assert.equal(vm.runInContext('dashboardTaskKey',h.context),'');
 assert.equal(vm.runInContext('dashboardLoading',h.context),false);
});

test('Task picker pagination and search do not expose hidden cards or stale task details',async()=>{
 let release;
 const h=await harness((path,count,options)=>{
  if(path.startsWith('/api/dashboard/tasks?')){
   const q=new URL('https://example.test'+path).searchParams;
   const suffix=q.get('offset')==='50'?'two':'one';
   return json({active_account:1,tasks:[{id:'task-'+suffix,kind:'task',name:q.get('search')||'Visible '+suffix}],offset:Number(q.get('offset')),limit:50,total:q.get('search')?1:51});
  }
  if(path==='/api/dashboard/tasks/task/task-two')return json(dashboardTaskFixture('task-two'));
  if(path==='/api/dashboard/tasks/task/task-one'&&release!==undefined)return new Promise(resolve=>release=resolve);
  return dashboardResponder(path,count,options);
 });
 await h.clickAction('dashboard-mode',{mode:'task'});await h.clickAction('dashboard-tasks-next');
 assert.match(h.elements['#app'].innerHTML,/Visible two/);assert.equal(vm.runInContext('dashboardOffset',h.context),50);
 await h.changeField('dashboard-task-picker','task:task-two');assert.match(h.elements['#app'].innerHTML,/Задание task-two/);
 release=null;const search=h.submitForm('dashboard-task-search-form',{search:'<unsafe>'});await h.settle();
 await h.clickAction('dashboard-mode',{mode:'account'});release(json(dashboardTaskFixture('task-one',{task:{name:'Stale task'}})));await search;
 assert.equal(vm.runInContext('dashboardMode',h.context),'account');assert.doesNotMatch(h.elements['#app'].innerHTML,/Stale task|<unsafe>/);
});

test('Dashboard errors retain the actual timestamp, honor Retry-After and recover on request',async()=>{
 let limited=true;
 const h=await harness((path,count,options)=>path.startsWith('/api/dashboard?')&&limited?json({detail:'Подождите'},429,{'Retry-After':'90'}):dashboardResponder(path,count,options));
 assert.match(h.elements['#app'].innerHTML,/Подождите/);assert.doesNotMatch(h.elements['#app'].innerHTML,/Обновлено /);
 const reads=()=>h.requests.filter(r=>r.path.startsWith('/api/dashboard?')).length;
 await h.clickAction('dashboard-refresh');h.advance(60000);await h.poll();assert.equal(reads(),1);
 limited=false;h.advance(30000);await h.clickAction('dashboard-refresh');assert.equal(reads(),2);assert.match(h.elements['#app'].innerHTML,/Обновлено /);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Подождите/);
});

test('Deleted task reports are removed and dashboard names remain escaped',async()=>{
 let deleted=false;
 const h=await harness((path,count,options)=>{
  if(path==='/api/dashboard/tasks/task/task-one')return deleted?json({detail:'Задание не найдено.'},404):json(dashboardTaskFixture('task-one',{task:{id:'task-one',kind:'task',name:'<script>bad</script>',status:'done',created_at:1}}));
  if(path==='/api/dashboard?scope=all')return json(dashboardFixture('all',1,{accounts:[{...dashboardFixture().accounts[0],account:{name:'<img src=x onerror=bad>',username:'<unsafe>'}}]}));
  return dashboardResponder(path,count,options);
 });
 assert.match(h.elements['#app'].innerHTML,/&lt;img src=x/);assert.doesNotMatch(h.elements['#app'].innerHTML,/<img src=x/);
 await h.clickAction('dashboard-mode',{mode:'task'});assert.match(h.elements['#app'].innerHTML,/&lt;script&gt;bad/);
 deleted=true;await h.clickAction('dashboard-refresh');assert.equal(vm.runInContext('dashboardTaskData',h.context),null);
 assert.match(h.elements['#app'].innerHTML,/Задание не найдено/);assert.doesNotMatch(h.elements['#app'].innerHTML,/bad&lt;\/script/);
});

test('Discovery controls save per-account budgets without exposing them on old backends',async()=>{
 let current=optimizedState();const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(current);
  if(path==='/api/account/discovery'){current={...current,discovery:{...current.discovery,settings:JSON.parse(options.body)}};return json({ok:true,discovery:current.discovery});}
  return normal(path);
 });
 await h.clickAction('go-jobs');assert.match(h.elements['#app'].innerHTML,/Бюджет поиска/);
 await h.submitForm('discovery-form',{hour_limit:'50',day_limit:'200',cache_seconds:'120'});
 const write=h.requests.find(r=>r.path==='/api/account/discovery');
 assert.deepEqual(JSON.parse(write.options.body),{hour_limit:50,day_limit:200,cache_seconds:120});
 assert.equal(write.options.headers['X-CSRF-Token'],'test-csrf');assert.equal(write.options.headers['X-Story-Account'],'1');
 await h.submitForm('discovery-form',{hour_limit:'500',day_limit:'100',cache_seconds:'120'});
 assert.equal(h.requests.filter(r=>r.path==='/api/account/discovery').length,1);
 const old=await harness(path=>path==='/api/state'?json(optimizedState({discovery_version:undefined,task_bulk_version:undefined,chat_report_version:undefined})):normal(path));
 await old.clickAction('go-jobs');assert.doesNotMatch(old.elements['#app'].innerHTML,/id='discovery-form'|data-action='bulk-delete'|data-action='chat-report'/);
});

test('Bulk deletion requires confirmation and sends the exact scoped selection',async()=>{
 let current=optimizedState();const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(current);
  if(path==='/api/tasks/bulk'){current={...current,masslook_tasks:[]};return json({ok:true,affected:2});}
  return normal(path);
 });
 await h.clickAction('go-jobs');await h.clickAction('toggle-task',{key:'task:first'});await h.clickAction('toggle-task',{key:'task:second'});
 await h.clickAction('bulk-delete');assert.match(h.elements['#dialog'].innerHTML,/Учёт просмотров/);
 assert(!h.requests.some(r=>r.path==='/api/tasks/bulk'));
 await h.clickAction('confirm-bulk',{token:h.elements['#dialog'].dataset.bulkToken});
 const write=h.requests.find(r=>r.path==='/api/tasks/bulk');
 assert.deepEqual(JSON.parse(write.options.body),{action:'delete',items:[{kind:'task',id:'first'},{kind:'task',id:'second'}]});
 assert.equal(write.options.headers['X-Story-Account'],'1');assert.equal(write.options.headers['X-CSRF-Token'],'test-csrf');
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Первая задача|Вторая задача/);
});

test('Task filters clear hidden selections and polling retains a valid visible selection',async()=>{
 const h=await harness(path=>path==='/api/state'?json(optimizedState()):normal(path));
 await h.clickAction('go-jobs');await h.clickAction('toggle-task',{key:'task:first'});await h.poll();
 assert.equal(vm.runInContext('selectedTaskCards.size',h.context),1);
 await h.changeField('task-status-filter','done');
 assert.match(h.elements['#app'].innerHTML,/Вторая задача/);assert.doesNotMatch(h.elements['#app'].innerHTML,/Первая задача/);
 assert.equal(vm.runInContext('selectedTaskCards.size',h.context),0);
 await h.clickAction('select-visible-tasks');
 assert.deepEqual(Array.from(vm.runInContext('selectedTaskCards',h.context)),['task:second']);
});

test('A bulk confirmation from a previous account cannot mutate the newly selected account',async()=>{
 const first=optimizedState();const second={...first.account,slot:2,user_id:'90002',name:'Second owner'};
 const all=[first.account,second];
 const h=await harness((path,count,options)=>path==='/api/state'?json(options?.headers?.['X-Story-Account']==='2'?optimizedState({account:second,accounts:all,active_account:2,masslook_tasks:[]}):{...first,accounts:all}):normal(path));
 await h.clickAction('go-jobs');await h.clickAction('toggle-task',{key:'task:first'});await h.clickAction('bulk-delete');
 const token=h.elements['#dialog'].dataset.bulkToken;
 await vm.runInContext('selectAccount(2)',h.context);await h.settle();
 await h.clickAction('confirm-bulk',{token});
 assert(!h.requests.some(r=>r.path==='/api/tasks/bulk'));
 assert.equal(vm.runInContext('selectedTaskCards.size',h.context),0);
});

test('Reaction reasons are escaped and do not fabricate missing historical decisions',async()=>{
 const current=optimizedState();current.masslook_tasks[0].reaction_stats={disabled:5,premium_rule:2,unrecognized:999};
 current.reaction_reason_labels.disabled='<img src=x onerror=bad>';
 const h=await harness(path=>path==='/api/state'?json(current):normal(path));
 await h.clickAction('go-jobs');const html=h.elements['#app'].innerHTML;
 assert.match(html,/&lt;img src=x/);assert.doesNotMatch(html,/<img src=x|unrecognized/);
 assert.match(html,/Старые решения не восстанавливаются задним числом/);
});

test('Chat comparison is fetched only on demand and renders escaped per-chat metrics',async()=>{
 const h=await harness(path=>{
  if(path==='/api/state')return json(optimizedState());
  if(path.startsWith('/api/reports/chats?'))return json({rows:[{ref:'@<unsafe>',runs:2,checked:100,found:10,story_percent:10,errors:0,tracked_runs:1,query_count:7,cache_hits:20,work_ms:60000}],total:1,metrics_note:'Учёт с обновления'});
  return normal(path);
 });
 await h.clickAction('go-jobs');assert(!h.requests.some(r=>r.path.startsWith('/api/reports')));
 await h.clickAction('chat-report');assert.match(h.elements['#dialog'].innerHTML,/@&lt;unsafe&gt;/);
 assert.match(h.elements['#dialog'].innerHTML,/Поисковых запросов: 7/);assert.doesNotMatch(h.elements['#dialog'].innerHTML,/@<unsafe>/);
 const read=h.requests.find(r=>r.path.startsWith('/api/reports'));
 assert.equal(read.options.headers['X-Story-Account'],'1');
});

test('An older report response cannot replace a newer dialog',async()=>{
 let release;
 const h=await harness(path=>{
  if(path==='/api/state')return json(optimizedState());
  if(path.startsWith('/api/reports/chats?'))return new Promise(resolve=>release=resolve);
  return normal(path);
 });
 const opening=h.clickAction('chat-report');await h.settle();
 await h.clickAction('new-task');assert.match(h.elements['#dialog'].innerHTML,/masslook-task-form/);
 release(json({rows:[],total:0,metrics_note:'old report'}));await opening;
 assert.match(h.elements['#dialog'].innerHTML,/masslook-task-form/);assert.doesNotMatch(h.elements['#dialog'].innerHTML,/old report/);
});
function noPreview(h){assert.doesNotMatch(h.elements['#app'].innerHTML,/Предпросмотр интерфейса|Сервер Telegram ещё не запущен/);assert.equal(h.elements['#dialog'].open,false);}
test('An older backend cannot expose multiaccount controls or modify the wrong account',async()=>{
 const h=await harness(path=>path==='/api/state'?json({...emptyState,max_accounts:undefined,accounts:undefined}):normal(path),'https://our-app.onrender.com/wake');
 assert.match(h.elements['#app'].innerHTML,/Ожидаем обновления сервера/);assert.doesNotMatch(h.elements['#app'].innerHTML,/account-picker/);
 assert.equal(h.intervals.size,0);assert.equal(h.frames[0].removed,true);assert.equal(h.navigations.length,0);
});
test('An explicit monthly quota pause stops the cold-start loop and retries after the pause',async()=>{
 const resumeAfter=Math.floor(Date.now()/1000)+86400;let calls=0;
 const h=await harness(path=>path==='/health'&&calls++===0?json({ok:false,service:'story-cloud',ready:false,reason:'hosting_monthly_quota',resume_after:resumeAfter},503):normal(path),'https://our-app.onrender.com/wake');
 assert.match(h.elements['#app'].innerHTML,/Лимит хостинга исчерпан/);assert.equal(h.frames[0].removed,true);
 assert.equal(h.navigations.length,0);assert.equal(h.requests.length,1);
 assert([...h.timers.values()][0].delay>86300000);
 await h.retry();assert.match(h.elements['#app'].innerHTML,/Всё под контролем/);assert.equal(h.navigations.length,0);
});

test('429 with an HTML response waits for Retry-After without entering preview',async()=>{
 const h=await harness(()=>new Response('<h1>Too many requests</h1>',{status:429,headers:{'Retry-After':'120','Content-Type':'text/html'}}));
 noPreview(h);
 assert.match(h.elements['#app'].innerHTML,/Подключение повторится автоматически/);
 assert.equal([...h.timers.values()][0].delay,120000);
 await h.clickRetry();
 assert.equal(h.requests.length,1,'Manual retry must also respect Retry-After');
 assert.equal(h.intervals.size,0);
});

for(const status of [404,500,502,503])test(`HTTP ${status} shows connection status instead of preview`,async()=>{
 const h=await harness(()=>new Response('Unavailable',{status}));
 noPreview(h);assert.match(h.elements['#app'].innerHTML,/data-connection-state=/);assert.equal(h.intervals.size,0);
});

for(const status of [401,403])test(`HTTP ${status} offers Site sign-in without a password-panel prompt`,async()=>{
 const h=await harness(()=>json({detail:'Sign in required'},status));
 noPreview(h);assert.match(h.elements['#app'].innerHTML,/signin-with-chatgpt/);assert.equal(h.timers.size,0);
});

test('Unexpected success payload and HTML do not activate preview',async()=>{
 for(const response of [json({status:'ok'}),new Response('<html>Login page</html>',{headers:{'Content-Type':'text/html'}})]){
  const h=await harness(()=>response);noPreview(h);assert.equal(h.intervals.size,0);
 }
});

test('Only an explicit story-preview response activates the demo',async()=>{
 const h=await harness(()=>json({service:'story-preview',ok:false,ready:false}));
 assert.match(h.elements['#app'].innerHTML,/Предпросмотр интерфейса/);
 assert.equal(h.timers.size,0);assert.equal(h.intervals.size,0);
});

test('A retry recovers into the live workspace and installs polling once',async()=>{
 let healthCalls=0;
 const h=await harness(path=>path==='/health'&&healthCalls++===0?new Response('Wait',{status:429,headers:{'Retry-After':'1'}}):normal(path));
 noPreview(h);await h.retry();
 assert.match(h.elements['#app'].innerHTML,/Всё под контролем/);
 assert.equal(h.intervals.size,1);
 assert.equal(h.timers.size,0);
 await vm.runInContext('boot()',h.context);
 assert.equal(h.intervals.size,1);
});

test('Readiness false waits before authenticating and recovers automatically',async()=>{
 let healthCalls=0;
 const h=await harness(path=>path==='/health'&&healthCalls++===0?json({...healthy,ready:false}):normal(path));
 noPreview(h);assert.equal(h.requests.length,1);assert.match(h.elements['#app'].innerHTML,/автоматически/);
 await h.retry();assert.equal(h.intervals.size,1);
});

for(const path of ['/api/auth/me','/api/state'])test(`An HTML 429 during ${path} retains its retry status`,async()=>{
 const h=await harness(url=>url===path?new Response('Rate limited',{status:429,headers:{'Retry-After':'70'}}):normal(url));
 noPreview(h);assert.equal([...h.timers.values()][0].delay,70000);assert.equal(h.intervals.size,0);
});

test('Retry-After HTTP dates are observed',async()=>{
 const date=new Date(Date.now()+120000).toUTCString();
 const h=await harness(()=>new Response('Wait',{status:429,headers:{'Retry-After':date}}));
 const delay=[...h.timers.values()][0].delay;
 assert(delay>118000&&delay<=120000);
});

test('Password-panel login keeps a poller ready for successful authentication',async()=>{
 const h=await harness(path=>path==='/api/auth/me'?json({detail:'Войдите в панель.'},401):normal(path));
 assert.equal(h.elements['#dialog'].open,true);
 assert.match(h.elements['#dialog'].innerHTML,/Пароль панели/);
 assert.equal(h.intervals.size,1);
 const count=h.requests.length;await h.poll();assert.equal(h.requests.length,count);
});

test('Connection keeps retrying automatically on an active page without an arbitrary attempt cutoff',async()=>{
 const h=await harness(()=>{throw new TypeError('Network failure');});
 for(let i=0;i<15;i++){noPreview(h);await h.retry();}
 assert.equal(h.requests.length,16);assert.equal(h.timers.size,1);
 assert.match(h.elements['#app'].innerHTML,/Нажимать «Повторить» не нужно/);
});

test('A background 429 pauses reads rather than polling every five seconds',async()=>{
 let stateCalls=0;
 const h=await harness(path=>path==='/api/state'&&stateCalls++>0?new Response('Wait',{status:429,headers:{'Retry-After':'90'}}):normal(path));
 await h.poll();const count=h.requests.length;
 h.advance(5000);await h.poll();assert.equal(h.requests.length,count);
 h.advance(85000);await h.poll();assert.equal(h.requests.length,count+1);
});

test('File import form supports phone files and preconfiguration before account login',async()=>{
 const h=await harness(normal);
 await h.clickAction('import-chats');
 const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/TXT или CSV, до 200/);
 assert.match(html,/accept='.txt,.csv,text\/plain,text\/csv'/);
 assert.match(html,/name='start_scans' disabled/);
 assert.match(html,/name='request_id' value='[a-f0-9-]{36}'/);
});

test('Import results escape invalid file rows and describe partial success',async()=>{
 const h=await harness(normal);
 vm.runInContext(`importResult({added:2,existing:1,queued:2,busy:1,duplicates:3,invalid_count:1,invalid_rows:[{line:5,value:'<img src=x onerror=alert(1)>',message:'Неверная запись'}],replayed:false})`,h.context);
 const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/Новых чатов: 2/);assert.match(html,/Неверных записей: 1/);
 assert.match(html,/&lt;img/);assert.doesNotMatch(html,/<img src=x/);
 assert.match(html,/Открыть очередь/);
});

test('A 200-chat queue is summarized and additional jobs can be shown',async()=>{
 const jobs=Array.from({length:200},(_,i)=>({id:String(i),kind:'scan',status:'queued',created_at:1800000000,source_id:null,total:0,collected:0,checked:0,found:0,phase:'gather'}));
 const data={...emptyState,jobs,job_counts:{queued:200},source_imports:[{id:'test-batch',created_at:1800000000,total:200,queued:200}]};
 const h=await harness(path=>path==='/api/state'?json(data):normal(path));
 vm.runInContext("page='jobs';render()",h.context);
 let html=h.elements['#app'].innerHTML;
 assert.match(html,/Сбор из файла · 200 чатов/);
 assert.match(html,/Пауза всего импорта/);
 assert.equal((html.match(/class='job-card'/g)||[]).length,40);
 await h.clickAction('more-jobs');html=h.elements['#app'].innerHTML;
 assert.equal((html.match(/class='job-card'/g)||[]).length,80);
});

test('Readiness navigation wakes once, verifies its sender and recovers through the private proxy',async()=>{
 const wake='https://our-app.onrender.com/wake';let awake=false;
 const h=await harness(path=>path==='/health'&&!awake?new Response('backend asleep',{status:429,headers:{'Retry-After':'30'}}):normal(path),wake);
 assert.equal(h.frames.length,1);assert.equal(h.frames[0].src,wake);
 assert.equal(h.frames[0].referrerPolicy,'no-referrer');
 assert.equal(h.requests.some(r=>r.path.startsWith('http')),false);
 assert.match(h.elements['#app'].innerHTML,/Запускаем облачную панель/);
 const initial=h.requests.length;
 await h.message({source:h.frames[0].contentWindow,origin:'https://evil.example',data:{type:'story-backend-ready'}});
 assert.equal(vm.runInContext('backendWakeConfirmed',h.context),false);
 awake=true;
 await h.message({source:h.frames[0].contentWindow,origin:'https://our-app.onrender.com',data:{type:'story-backend-ready'}});
 assert.equal(h.requests.length,initial,'A frame message cannot override the proxy Retry-After');
 await h.retry();
 assert.match(h.elements['#app'].innerHTML,/Всё под контролем/);
 assert.equal(h.frames.length,1);assert.equal(h.frames[0].removed,true);assert.equal(h.intervals.size,1);
 assert.equal(h.navigations.length,0);
});

test('A failed background frame automatically opens the normal startup page instead of waiting forever',async()=>{
 const wake='https://our-app.onrender.com/wake';
 const h=await harness(()=>new Response('Wait',{status:429,headers:{'Retry-After':'30'}}),wake);
 await h.retry();assert.equal(h.navigations.length,0);
 await h.retry();assert.deepEqual(h.navigations,[wake]);
 assert.equal(h.frames[0].removed,true);
});

test('The startup return marker prevents an automatic navigation loop',async()=>{
 const h=await harness(()=>new Response('Wait',{status:429,headers:{'Retry-After':'30'}}),'https://our-app.onrender.com/wake',true);
 for(let i=0;i<6;i++)await h.retry();
 assert.equal(h.navigations.length,0);assert(h.requests.length>=5);
});

test('Returning from a suspended phone tab reconnects automatically and hidden tabs do not poll',async()=>{
 let attempts=0;
 const h=await harness(path=>path==='/health'&&attempts++===0?new Response('Wait',{status:503,headers:{'Retry-After':'30'}}):normal(path));
 await h.visibility('hidden');const count=h.requests.length;h.advance(60000);
 assert.equal(h.timers.size,0);assert.equal(h.requests.length,count);
 await h.visibility('visible');
 assert.match(h.elements['#app'].innerHTML,/Всё под контролем/);assert.equal(h.intervals.size,1);
});

test('A connection loss after startup restarts the connection flow and installs polling only once',async()=>{
 let reads=0;
 const h=await harness(path=>path==='/api/state'&&reads++===1?json({detail:'Server restoring'},503):normal(path));
 await h.poll();assert.match(h.elements['#app'].innerHTML,/Всё под контролем/);assert.equal(h.intervals.size,1);
 assert.equal(h.requests.filter(r=>r.path==='/health').length,2);
});

test('Browser readiness navigation rejects arbitrary and credential-bearing destinations',async()=>{
 for(const wake of ['https://evil.example/wake','https://user:password@our-app.onrender.com/wake','https://our-app.onrender.com/wake?secret=value','http://our-app.onrender.com/wake']){
  const h=await harness(normal,wake);assert.equal(h.frames.length,0);assert.equal(h.navigations.length,0);
 }
});

test('Audience offers username entry, phone file upload and a manual audience filter',async()=>{
 const h=await harness(normal);
 vm.runInContext("state.account={name:'Test user'};page='audience';render()",h.context);
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/id='people-add-form'/);
 assert.match(html,/name='username' placeholder='@username'/);
 assert.match(html,/data-action='import-people'/);
 assert.match(html,/Добавленные по юзернейму/);
 await h.clickAction('import-people');
 const dialog=h.elements['#dialog'].innerHTML;
 assert.match(dialog,/до 200 уникальных пользователей/);
 assert.match(dialog,/accept='.txt,.csv,text\/plain,text\/csv'/);
 assert.match(dialog,/name='request_id' value='[a-f0-9-]{36}'/);
 assert.match(dialog,/Просмотр историй запускается отдельно/);
});

test('Single username posts with CSRF and opens all audience including users without stories',async()=>{
 const h=await harness(path=>{
  if(path==='/api/people')return json({ok:true,valid:1,job_id:'users-job'});
  if(path.startsWith('/api/people?'))return json({people:[],total:0});
  return normal(path);
 });
 vm.runInContext("state.account={name:'Test user'};activeOnly=true;source='old-chat';search='old search'",h.context);
 await h.submitForm('people-add-form',{username:'@user_one',request_id:'stable-request-id'});
 const request=h.requests.find(r=>r.path==='/api/people');
 assert.equal(request.options.method,'POST');
 assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
 assert.deepEqual(JSON.parse(request.options.body),{username:'@user_one',request_id:'stable-request-id'});
 const query=h.requests.find(r=>r.path.startsWith('/api/people?')).path;
 assert.equal(new URLSearchParams(query.split('?')[1]).get('active'),'false');
 assert.equal(new URLSearchParams(query.split('?')[1]).get('source'),'');
 assert.match(h.elements['#app'].innerHTML,/Аудитория/);
});

test('User file submission retains retry identity and shows accepted plus rejected rows',async()=>{
 let attempts=0;
 const h=await harness(path=>{
  if(path==='/api/people/import')return ++attempts===1?json({detail:'Временно недоступно.'},503):json({valid:2,duplicates:1,invalid_count:1,invalid_rows:[{line:4,value:'<svg onload=alert(1)>',message:'Неверный username'}],replayed:true});
  if(path.startsWith('/api/people?'))return json({people:[],total:0});
  return normal(path);
 });
 const fields={request_id:'stable-user-upload-id',file:new Blob(['@user_one\n@user_two'])};
 const first=await h.submitForm('people-file-form',fields);
 assert.equal(first.fieldset.disabled,false);
 assert.match(h.elements['#people-file-error'].innerHTML||h.elements['#people-file-error'].textContent,/Временно недоступно/);
 await h.submitForm('people-file-form',fields);
 const requests=h.requests.filter(r=>r.path==='/api/people/import');
 assert.equal(requests.length,2);
 assert(requests.every(r=>r.options.body.get('request_id')==='stable-user-upload-id'));
 assert(requests.every(r=>!r.options.headers['Content-Type']),'Browser must add the multipart boundary');
 const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/Юзернеймов на проверку: 2/);
 assert.match(html,/Повторное задание не создано/);
 assert.match(html,/&lt;svg/);assert.doesNotMatch(html,/<svg onload/);
});

test('User import queue shows its progress and escaped per-user failures',async()=>{
 const h=await harness(normal);
 const html=vm.runInContext(`jobCard({id:'import-job',kind:'people_import',status:'paused',total:200,processed:40,collected:32,checked:32,found:12,added:20,rejected:7,duplicate_users:1,created_at:1800000000,import_errors:[{ref:'@missing_user',message:'<script>bad</script>'}]})`,h.context);
 assert.match(html,/Добавление пользователей/);assert.match(html,/Обработано 40 из 200/);
 assert.match(html,/С историями: 12/);assert.match(html,/max="200" value="40"/);assert.match(html,/>20%<\/strong>/);
 assert.match(html,/Причины пропуска \(7\)/);assert.match(html,/&lt;script&gt;/);
 assert.doesNotMatch(html,/<script>/);assert.match(html,/data-action='job-resume'/);
});

const owner=(name,user_id)=>({name,user_id,first_name:name,last_name:'',username:'owner_'+user_id,profile_loaded:true,about:'',is_premium:false,created_at:1800000000});
function scopedState(slot){
 const accounts=[{...owner('Первый','101'),slot:1},{...owner('Второй','202'),slot:2}];
 return {...emptyState,accounts,active_account:slot,max_accounts:15,module_version:2,account:accounts.find(a=>a.slot===slot)||null,channels:[]};
}
function scopedNormal(path,options){
 if(path==='/api/state')return json(scopedState(Number(options.headers['X-Story-Account'])));
 if(path==='/api/account/profile')return json({account:scopedState(Number(options.headers['X-Story-Account'])).account});
 if(path.startsWith('/api/people?'))return json({people:[],total:0});
 return normal(path);
}

test('ZAVOD separates channels and renders five mobile tabs with fifteen account slots',async()=>{
 const h=await harness((p,_,o)=>scopedNormal(p,o));
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/ZAVOD/);assert.doesNotMatch(html,/лупа|stories workspace|hero-card|Первые шаги/);
 assert.match(html,/id='account-picker'/);
 assert.equal((html.match(/<option value='(?:[1-9]|1[0-5])'/g)||[]).length,15);
 const mobile=html.slice(html.indexOf("class='mobile-nav'"));
 assert.equal((mobile.match(/data-tab=/g)||[]).length,5);
 assert.match(html,/Premium/);
 await h.clickAction('go-account');
 const profile=h.elements['#app'].innerHTML;
 assert.match(profile,/2 из 15 подключено/);
 assert.match(profile,/id='profile-about-form'/);
 assert.match(profile,/id='profile-channel-form'/);
 assert.doesNotMatch(profile,/id='channel-create-form'/);
 await h.clickAction('go-channels');assert.match(h.elements['#app'].innerHTML,/id='channel-create-form'/);
});

test('Account switching clears selection and filters and scopes subsequent writes',async()=>{
 const h=await harness((p,_,o)=>p==='/api/people'?json({ok:true}):scopedNormal(p,o));
 vm.runInContext("selected.add('101');source='old-chat';search='old';people=[{user_id:'101'}]",h.context);
 await h.clickAction('select-account',{slot:'2'});
 assert.equal(vm.runInContext('accountSlot',h.context),2);
 assert.equal(vm.runInContext('state.account.name',h.context),'Второй');
 assert.equal(vm.runInContext("selected.size+':'+source+':'+search+':'+people.length",h.context),'0:::0');
 await h.submitForm('people-add-form',{username:'@user_two',request_id:'scope-user-request'});
 const post=h.requests.find(r=>r.path==='/api/people');
 assert.equal(post.options.headers['X-Story-Account'],'2');
 assert.equal(post.options.headers['X-CSRF-Token'],'test-csrf');
 const avatar=vm.runInContext("state.account.has_avatar=true;state.account.photo_revision=8;profileAvatar()",h.context);
 assert.match(avatar,/account=2&/);
});

test('A late response from a previous account cannot replace the active state',async()=>{
 let delayed=false,release;
 const h=await harness((p,_,o)=>{
  if(delayed&&p==='/api/state'&&o.headers['X-Story-Account']==='1')return new Promise(resolve=>release=resolve);
  return scopedNormal(p,o);
 });
 delayed=true;const old=vm.runInContext('sync()',h.context);
 const rejected=assert.rejects(old,err=>err.code==='ACCOUNT_CHANGED');
 await h.settle();assert.equal(typeof release,'function');
 await h.clickAction('select-account',{slot:'2'});
 release(json({...scopedState(1),stats:{people:999}}));await rejected;
 assert.equal(vm.runInContext('state.account.name',h.context),'Второй');
 assert.equal(vm.runInContext('state.stats.people',h.context),0);
});

test('An old JSON body arriving after account selection is rejected',async()=>{
 let delayed=false,release;
 const h=await harness((p,_,o)=>{
  if(delayed&&p==='/api/state'&&o.headers['X-Story-Account']==='1')return {ok:true,status:200,json:()=>new Promise(resolve=>release=resolve)};
  return scopedNormal(p,o);
 });
 delayed=true;const old=vm.runInContext('sync()',h.context);
 const rejected=assert.rejects(old,err=>err.code==='ACCOUNT_CHANGED');
 await h.settle();await h.clickAction('select-account',{slot:'2'});
 release(scopedState(1));await rejected;
 assert.equal(vm.runInContext('state.account.name',h.context),'Второй');
});

test('An account mutation holds the selection until its result is received',async()=>{
 let release;
 const h=await harness((p,_,o)=>p==='/api/account/profile/about'?new Promise(resolve=>release=resolve):scopedNormal(p,o));
 const pending=vm.runInContext("api('/api/account/profile/about',{method:'POST',body:{about:'Описание'}})",h.context);
 await h.settle();await h.clickAction('select-account',{slot:'2'});
 assert.equal(vm.runInContext('accountSlot',h.context),1);
 release(json({account:owner('Первый','101')}));await pending;
 await h.clickAction('select-account',{slot:'2'});
 assert.equal(vm.runInContext('accountSlot',h.context),2);
});

test('Fifteen occupied slots prevent opening a sixteenth account',async()=>{
 const h=await harness(normal);
 vm.runInContext("state.accounts=Array.from({length:15},(_,i)=>({slot:i+1,name:'Аккаунт '+(i+1)}));page='account';render()",h.context);
 assert.match(h.elements['#app'].innerHTML,/15 из 15 подключено/);
 assert.match(h.elements['#app'].innerHTML,/data-action='add-account' disabled/);
 const before=h.requests.length;await h.clickAction('add-account');
 assert.equal(h.requests.length,before);
 assert.match(h.elements['#toast'].textContent,/до 15 аккаунтов/);
});

test('Bio and personal channel forms save to the selected account and show canonical values',async()=>{
 const h=await harness((p,_,o)=>{
  if(p==='/api/account/profile/about')return json({account:{...owner('Второй','202'),about:'Каноническое био'}});
  if(p==='/api/account/profile/channel')return json({account:{...owner('Второй','202'),personal_channel:{id:'42',title:'Канал',username:'my_channel'}}});
  return scopedNormal(p,o);
 });
 await h.clickAction('select-account',{slot:'2'});
 const bio=await h.submitForm('profile-about-form',{about:'Новое био'});
 assert.equal(bio.form.elements.about.value,'Каноническое био');assert.match(bio.saved.textContent,/Сохранено/);
 const channel=await h.submitForm('profile-channel-form',{ref:'@my_channel'});
 assert.equal(channel.form.elements.ref.value,'@my_channel');
 for(const p of ['/api/account/profile/about','/api/account/profile/channel']){
  const req=h.requests.find(r=>r.path===p);
  assert.equal(req.options.headers['X-Story-Account'],'2');assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
 }
});

test('Channel retry keeps the creation identity and partial success is escaped',async()=>{
 let attempts=0;
 const h=await harness((p,_,o)=>{
  if(p==='/api/account/channels')return ++attempts===1?json({detail:'Занято'},409):json({channel:{id:'42',title:'<script>Канал</script>',username:'my_channel'},pinned:false,warning:'<img src=x> закрепите отдельно',replayed:true});
  return scopedNormal(p,o);
 });
 const fields={request_id:'channel-request-stable-123',title:'Канал',username:'@my_channel',about:'Описание',pin:'on'};
 await h.submitForm('channel-create-form',fields);await h.submitForm('channel-create-form',fields);
 const posts=h.requests.filter(r=>r.path==='/api/account/channels');assert.equal(posts.length,2);
 assert(posts.every(r=>JSON.parse(r.options.body).request_id===fields.request_id));assert.equal(JSON.parse(posts[1].options.body).pin,true);
 const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/&lt;script&gt;/);assert.match(html,/&lt;img/);assert.doesNotMatch(html,/<script>|<img src=x>/);assert.match(html,/Повторный канал не создан/);
});

test('Channel creation offers separate automatic title and username checkboxes',async()=>{
 const h=await harness((path,_,options)=>scopedNormal(path,options));
 await h.clickAction('select-account',{slot:'2'});
 await h.clickAction('go-channels');
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/name='auto_title' type='checkbox' data-channel-generate='title'/);
 assert.match(html,/Сгенерировать автоматически название/);
 assert.match(html,/name='auto_username' type='checkbox' data-channel-generate='username'/);
 assert.match(html,/Сгенерировать автоматически юзернейм/);
 assert.doesNotMatch(html,/name='auto_(?:title|username)'[^>]*checked/);
 assert.ok(!h.requests.some(request=>request.path==='/api/account/channels'));
});

test('Generated channel titles have ten alternating emojis and usernames match the profile format',async()=>{
 const h=await harness(normal);
 for(let i=0;i<50;i++){
  const title=vm.runInContext("generatedChannelValue('title')",h.context),emojis=Array.from(title);
  assert.equal(emojis.length,10);
  assert.notEqual(emojis[0],emojis[1]);
  assert.ok(emojis.every((emoji,index)=>emoji===emojis[index%2]));
  assert.ok(emojis.every(emoji=>/\p{Extended_Pictographic}/u.test(emoji)));
  const username=vm.runInContext("generatedChannelValue('username')",h.context);
  assert.match(username,/^[a-z]+_[0-9a-f]{8}$/);
  assert.ok(username.length>=5&&username.length<=32);
 }
});

test('Channel generation fills fields locally, permits manual editing and retains the draft on retry',async()=>{
 let attempts=0;
 const h=await harness((path,count,options)=>path==='/api/account/channels'?
  ++attempts===1?json({detail:'Проверьте username'},409):json({channel:{id:'42',title:'Канал',username:'new_channel'},pinned:false}):scopedNormal(path,options));
 await h.clickAction('select-account',{slot:'2'});
 const submit={innerHTML:'Создать канал',isConnected:true,disabled:false},fieldset={disabled:false};
 const result={textContent:'Ранее проверен',dataset:{state:'available'}};
 const form={id:'channel-create-form',dataset:{usernameProbe:'old-probe'},isConnected:true,matches:()=>false,
  elements:{request_id:{value:'generated-channel-request'},title:{value:'Ручное название'},username:{value:'manual_channel'},about:{value:'Описание'},pin:{value:'on'}},
  get fields(){return Object.fromEntries(Object.entries(this.elements).map(([name,field])=>[name,field.value]));},
  querySelector:selector=>selector==='fieldset'?fieldset:selector==='.username-result'?result:submit};
 const toggle=(name,checked)=>({dataset:{channelGenerate:name},checked,closest:selector=>selector==='#channel-create-form'?form:null});
 const before=h.requests.length;
 await h.changeElement(toggle('title',true));
 const title=form.elements.title.value;
 assert.equal(Array.from(title).length,10);
 assert.equal(form.elements.title.readOnly,true);
 assert.equal(form.elements.username.value,'manual_channel');
 await h.changeElement(toggle('username',true));
 const username=form.elements.username.value;
 assert.match(username,/^[a-z]+_[0-9a-f]{8}$/);
 assert.equal(form.elements.username.readOnly,true);
 assert.equal(result.textContent,'');assert.equal(result.dataset.state,undefined);
 assert.equal(form.dataset.usernameProbe,undefined);
 assert.equal(h.requests.length,before);
 await h.changeElement(toggle('title',false));
 assert.equal(form.elements.title.readOnly,false);assert.equal(form.elements.title.value,title);
 await h.submitExisting(form);await h.submitExisting(form);
 const requests=h.requests.filter(request=>request.path==='/api/account/channels');
 assert.equal(requests.length,2);
 for(const request of requests){
  const body=JSON.parse(request.options.body);
  assert.equal(body.title,title);assert.equal(body.username,username);
  assert.equal(body.request_id,'generated-channel-request');
  assert.equal(request.options.headers['X-Story-Account'],'2');
 }
 await h.changeElement(toggle('username',false));
 assert.equal(form.elements.username.readOnly,false);assert.equal(form.elements.username.value,username);
});

test('An uncertain channel creation disables resubmitting the same form',async()=>{
 const h=await harness((p,_,o)=>p==='/api/account/channels'?json({detail:'Результат не подтверждён',code:'CHANNEL_CREATE_UNCERTAIN'},409):scopedNormal(p,o));
 const first=await h.submitForm('channel-create-form',{request_id:'channel-uncertain-123',title:'Канал',username:'my_channel',about:''});
 assert.equal(first.form.dataset.uncertain,'true');assert.equal(first.submit.disabled,true);
 await h.submitExisting(first.form);assert.equal(h.requests.filter(r=>r.path==='/api/account/channels').length,1);
});

test('Channel username edits use the selected account and stored channel ID',async()=>{
 const h=await harness((p,_,o)=>p==='/api/account/channels/42/username'?json({account:owner('Второй','202')}):scopedNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});
 await h.submitForm('channel-username-form',{username:'new_channel'},{channel:'42'});
 const req=h.requests.find(r=>r.path==='/api/account/channels/42/username');
 assert.equal(req.options.headers['X-Story-Account'],'2');assert.deepEqual(JSON.parse(req.options.body),{username:'new_channel'});
});

test('View confirmation describes Premium policy and jobs show acknowledged reaction totals',async()=>{
 const h=await harness(normal);vm.runInContext("selected.add('123');viewDialog()",h.context);
 assert.match(h.elements['#dialog'].innerHTML,/Premium/);assert.match(h.elements['#dialog'].innerHTML,/👍/);
 const html=vm.runInContext("jobCard({id:'v',kind:'view',status:'done',viewed:3,reacted:2,checked:3,total:3})",h.context);
 assert.match(html,/Подтверждено просмотров: 3/);assert.match(html,/Реакций: 2/);
});

test('Batch mode uses an explicit view endpoint and file import can keep collection only',async()=>{
 const h=await harness((p,_,o)=>p==='/api/sources/chat-one/masslook'?json({id:'batch-job'}):scopedNormal(p,o));
 await h.clickAction('scan-source',{id:'chat-one'});
 const req=h.requests.find(r=>r.path==='/api/sources/chat-one/masslook');
 assert.equal(req.options.method,'POST');assert.deepEqual(JSON.parse(req.options.body),{delay:15});
 assert.equal(h.requests.some(r=>r.path.endsWith('/scan')),false);
 await h.clickAction('import-chats');const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/name='auto_view' checked/);assert.match(html,/Сразу смотреть найденные истории/);
 assert.match(html,/только сбор и проверка историй без просмотра/);
});

test('Legacy scan labels and uncertain statistics never imply successful views',async()=>{
 const h=await harness(normal);
 const old=vm.runInContext("jobCard({id:'old',kind:'scan',status:'done',found:55,checked:4600,total:4600})",h.context);
 assert.match(old,/Только сбор и проверка/);assert.match(old,/Просмотр в нём не запускался/);
 const batch=vm.runInContext("jobCard({id:'batch',kind:'masslook',status:'paused',found:55,viewed:0,viewed_users:0,unconfirmed:2,batch_pending:5})",h.context);
 assert.match(batch,/Подтверждено просмотров: 0/);assert.match(batch,/Попыток без подтверждения: 2/);assert.match(batch,/В пачке: 5 \/ 5/);
});

test('The previous five-account module stays behind the backend update guard',async()=>{
 const h=await harness(p=>p==='/api/state'?json({...emptyState,max_accounts:5,module_version:undefined}):normal(p));
 assert.match(h.elements['#app'].innerHTML,/Ожидаем обновления сервера/);assert.equal(h.intervals.size,0);
});

test('Proxy controls work before tdata import and keep sharing an explicit choice',async()=>{
 const h=await harness(normal);await h.clickAction('go-account');
 await h.clickAction('account-pane',{pane:'proxy'});
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/proxy-assignment-form/);assert.match(html,/1 прокси = 1 аккаунт/);
 await h.clickAction('add-proxy');const form=h.elements['#dialog'].innerHTML;
 assert.match(form,/SOCKS5/);assert.match(form,/HTTP CONNECT/);assert.match(form,/type='password'/);
 assert.doesNotMatch(form,/name='allow_shared' checked/);
 assert.match(form,/Добавление в список не назначает прокси аккаунтам/);
});

test('Proxy editing sends new credentials only and account assignment is scoped',async()=>{
 const h=await harness((p,_,o)=>p==='/api/proxies/proxy-one'?json({proxy:{id:'proxy-one'}}):p==='/api/account/proxy'?json({proxy:null}):scopedNormal(p,o));
 await h.clickAction('select-account',{slot:'15'});
 await h.submitForm('proxy-form',{label:'Test',host:'8.8.8.8',port:'1080',protocol:'socks5',username:'',password:''},{proxy:'proxy-one'});
 const patch=h.requests.find(r=>r.path==='/api/proxies/proxy-one'),body=JSON.parse(patch.options.body);
 assert.equal(patch.options.method,'PATCH');assert.equal(body.allow_shared,false);
 assert.equal(Object.hasOwn(body,'password'),false);assert.equal(Object.hasOwn(body,'username'),false);
 await h.submitForm('proxy-assignment-form',{proxy_id:'proxy-one'});
 const assign=h.requests.find(r=>r.path==='/api/account/proxy');
 assert.equal(assign.options.headers['X-Story-Account'],'15');assert.deepEqual(JSON.parse(assign.options.body),{proxy_id:'proxy-one'});
});

test('Proxy form discards autofill on removal and ignores incomplete assignments',async()=>{
 const h=await harness((p,_,o)=>p==='/api/proxies/existing'?json({proxy:{id:'existing'}}):scopedNormal(p,o));
 await h.submitForm('proxy-form',{label:'Test',host:'synthetic.example',port:'3128',protocol:'http',clear_auth:'on',username:'autofill',password:'autofill'},{proxy:'existing'});
 const data=JSON.parse(h.requests.find(r=>r.path==='/api/proxies/existing').options.body);
 assert.equal(data.clear_auth,true);
 assert.ok(!('username' in data)&&!('password' in data));
 await h.submitForm('proxy-assignment-form',{});
 assert.equal(h.requests.filter(r=>r.path==='/api/account/proxy').length,0);
 await h.submitForm('proxy-assignment-form',{proxy_id:''});
 assert.equal(JSON.parse(h.requests.find(r=>r.path==='/api/account/proxy').options.body).proxy_id,null);
});

test('A late proxy list cannot overwrite another account connection',async()=>{
 let delayed=false,release;
 const h=await harness((p,_,o)=>delayed&&p.startsWith('/api/proxies?')&&o.headers['X-Story-Account']==='1'?new Promise(resolve=>release=resolve):scopedNormal(p,o));
 delayed=true;const old=vm.runInContext('loadProxies()',h.context);const rejected=assert.rejects(old,err=>err.code==='ACCOUNT_CHANGED');
 await h.settle();await h.clickAction('select-account',{slot:'2'});
 release(json({proxies:[{id:'stale',label:'Old'}],total:1,selected:{id:'stale'}}));await rejected;
 assert.equal(vm.runInContext('state.proxy',h.context),null);assert.equal(vm.runInContext('proxyData.rows.length',h.context),0);
});

test('An unchanged panel uses its private ETag and returns an unmodified copy',async()=>{
 const tag='W/"state-test"';let validations=0;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'){
   if(o.headers['If-None-Match']===tag){validations++;return new Response(null,{status:304,headers:{ETag:tag}});}
   return json(emptyState,200,{ETag:tag});
  }
  return normal(p);
 });
 vm.runInContext('state.stats.people=999',h.context);
 await vm.runInContext('sync()',h.context);
 assert.equal(validations,1);assert.equal(vm.runInContext('state.stats.people',h.context),0);
 const req=h.requests.filter(r=>r.path==='/api/state').at(-1);
 assert.equal(req.options.headers['If-None-Match'],tag);assert.equal(req.options.cache,'no-store');
});

test('Panel cache is cleared by writes and account switches',async()=>{
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json(scopedState(Number(o.headers['X-Story-Account'])),200,{ETag:'W/"slot-'+o.headers['X-Story-Account']+'"'});
  if(p==='/api/sources'&&o.method==='POST')return json({id:'test'});
  return scopedNormal(p,o);
 });
 await vm.runInContext("api('/api/sources',{method:'POST',body:{ref:'@new_group'}});",h.context);
 await vm.runInContext('sync()',h.context);
 assert.equal(h.requests.filter(r=>r.path==='/api/state').at(-1).options.headers['If-None-Match'],undefined);
 await h.clickAction('select-account',{slot:'2'});
 assert.equal(h.requests.filter(r=>r.path==='/api/state').at(-1).options.headers['If-None-Match'],undefined);
 await h.clickAction('select-account',{slot:'1'});
 assert.equal(h.requests.filter(r=>r.path==='/api/state').at(-1).options.headers['If-None-Match'],undefined);
});

test('A response started before a write cannot restore obsolete panel data',async()=>{
 let pending=false,release;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return pending?new Promise(resolve=>release=resolve):json(emptyState,200,{ETag:'W/"initial"'});
  if(p==='/api/sources')return json({id:'created'});
  return normal(p);
 });
 pending=true;const old=vm.runInContext('sync()',h.context);
 const rejected=assert.rejects(old,err=>err.code==='READ_SUPERSEDED');await h.settle();
 await vm.runInContext("api('/api/sources',{method:'POST',body:{ref:'@new_group'}})",h.context);
 release(json({...emptyState,stats:{people:999}},200,{ETag:'W/"stale"'}));await rejected;
 assert.equal(vm.runInContext('state.stats.people',h.context),0);
 assert.equal(vm.runInContext('readCache.size',h.context),0);
});

test('A cache validation never hides a server error or invents a missing response body',async()=>{
 let failed=false;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return failed?json({detail:'Server unavailable'},503):json(emptyState,200,{ETag:'W/"initial"'});
  if(p.startsWith('/api/people?'))return new Response(null,{status:304});
  return normal(p);
 });
 failed=true;await assert.rejects(vm.runInContext('sync()',h.context),err=>err.status===503);
 await assert.rejects(vm.runInContext("api('/api/people?active=false')",h.context),err=>err.status===502);
});

test('Changing audience filters keeps the read cache bounded in memory',async()=>{
 const h=await harness((p,_,o)=>p.startsWith('/api/people?')?json({people:[],total:0},200,{ETag:'W/"'+p.split('=')[1]+'"'}):normal(p));
 for(let i=0;i<20;i++)await vm.runInContext("api('/api/people?search="+i+"')",h.context);
 assert(vm.runInContext('readCache.size',h.context)<=12);
});

test('The blocked chat queue explains its pause and resumes only the selected account',async()=>{
 let resumed=false;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'){
   const s=scopedState(Number(o.headers['X-Story-Account']));
   return json({...s,queue_pause:s.active_account===2&&!resumed?{id:'paused-head',message:'<script>never run</script>',waiting_count:199}:null});
  }
  if(p==='/api/jobs/paused-head/control'){resumed=true;return json({ok:true});}
  return scopedNormal(p,o);
 });
 await h.clickAction('select-account',{slot:'2'});
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/Очередь чатов на паузе/);assert.match(html,/Следующих чатов в очереди: 199/);
 assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>never/);
 await h.clickAction('resume-queue',{id:'paused-head'});
 const req=h.requests.find(r=>r.path==='/api/jobs/paused-head/control');
 assert.equal(req.options.headers['X-Story-Account'],'2');assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
 assert.deepEqual(JSON.parse(req.options.body),{action:'resume'});
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Очередь чатов на паузе/);
});

test('Channel creation includes post links and explicit author mode for the selected account',async()=>{
 const h=await harness((p,_,o)=>p==='/api/account/channels'?json({channel:{title:'Канал',username:'new_channel'},posts_job_id:'post-job',posts_total:2}):scopedNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('go-channels');
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/name='post_links'/);assert.match(html,/name='hide_author' type='checkbox'>/);assert.match(html,/data-action='check-username'/);
 await h.submitForm('channel-create-form',{request_id:'posts-request-stable',title:'Канал',username:'new_channel',post_links:'https://t.me/source/1\nhttps://t.me/source/2',hide_author:'on'});
 const req=h.requests.find(r=>r.path==='/api/account/channels'),body=JSON.parse(req.options.body);
 assert.equal(body.hide_author,true);assert.equal(body.post_links.split('\n').length,2);
 assert.equal(req.options.headers['X-Story-Account'],'2');assert.match(h.elements['#dialog'].innerHTML,/Открыть перенос постов/);
});

test('Username availability is read separately and cannot apply an outdated result',async()=>{
 let release;
 const h=await harness((p,_,o)=>p==='/api/account/username/check'?new Promise(resolve=>release=resolve):scopedNormal(p,o));
 const result={textContent:'',dataset:{}},field={value:'@old_candidate'};
 const form={dataset:{channel:'70001'},elements:{username:field},isConnected:true,querySelector:()=>result};
 const target={dataset:{scope:'channel'},disabled:false,isConnected:true,closest:()=>form};
 h.context.usernameTestTarget=target;
 const pending=vm.runInContext('checkUsername(usernameTestTarget)',h.context);await h.settle();
 const req=h.requests.find(r=>r.path==='/api/account/username/check');
 assert.deepEqual(JSON.parse(req.options.body),{username:'@old_candidate',scope:'channel',channel_id:'70001'});
 assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
 field.value='@new_candidate';result.textContent='';form.dataset.usernameProbe='';
 release(json({username_check:{available:true,status:'available',message:'Old name available'}}));await pending;
 assert.equal(result.textContent,'');assert.equal(target.disabled,false);
});

test('Username checks display unavailable and purchase results without changing the profile',async()=>{
 const h=await harness((p,_,o)=>p==='/api/account/username/check'?json({username_check:{available:false,status:'purchase_required',message:'Только для покупки'}}):scopedNormal(p,o));
 const result={textContent:'',dataset:{}},form={dataset:{},elements:{username:{value:'paid_name'}},isConnected:true,querySelector:()=>result};
 h.context.usernameTestTarget={dataset:{scope:'profile'},disabled:false,isConnected:true,closest:()=>form};
 await vm.runInContext('checkUsername(usernameTestTarget)',h.context);
 assert.equal(result.dataset.state,'purchase_required');assert.match(result.textContent,/покупки/);
 assert(!h.requests.some(r=>r.path==='/api/account/profile/username'));
});

test('Channel forms retain drafts when background state is refreshed',async()=>{
 const h=await harness((p,_,o)=>scopedNormal(p,o));await h.clickAction('go-channels');
 h.elements['#app'].innerHTML+='DRAFT_MARKER';const before=h.elements['#app'].innerHTML;
 await h.poll();assert.equal(h.elements['#app'].innerHTML,before);
});

test('Post job cards separate published posts from story view counters and escape outcomes',async()=>{
 const h=await harness(normal);
 const html=vm.runInContext(`jobCard({id:'posts',kind:'channel_posts',status:'paused',channel_title:'<script>',total:2,checked:1,published:1,published_messages:3,rejected:0,unconfirmed:0,uncertain_post:true,post_results:[{link:'<img src=x>',status:'forwarded',message:'<script>bad</script>'}]})`,h.context);
 assert.match(html,/Публикации канала/);assert.match(html,/Перенесено: 1/);assert.match(html,/Сообщений: 3/);
 assert.match(html,/пропущен без повторной пересылки/);assert.doesNotMatch(html,/Подтверждено просмотров|<script>|<img src=x>/);
});


test('An earlier fifteen-account server remains usable while new server controls are pending',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...scopedState(Number(o.headers['X-Story-Account'])),workspace_version:undefined}):scopedNormal(p,o));
 await h.clickAction('go-channels');
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/id='channel-create-form'/);assert.match(html,/после обновления сервера/);
 assert.doesNotMatch(html,/name='post_links'|data-action='check-username'/);
 assert.equal(h.intervals.size,1);
});

function taskState(slot=1){return {...scopedState(slot),task_version:3,masslook_tasks:[{id:'task-'+slot,name:'Список '+slot,filename:'own-'+slot+'.txt',total:200,status:'queued',queued:200,done:0,checked:123,found:2,viewed:1,reacted:1,unconfirmed:1,current_chat:'@own_group_'+slot}]};}
function taskNormal(p,o){if(p==='/api/state')return json(taskState(Number(o.headers['X-Story-Account'])));return scopedNormal(p,o);}

test('Task workspace shows each file separately and the creation form is phone friendly',async()=>{
 const h=await harness((p,_,o)=>taskNormal(p,o));
 assert.match(h.elements['#app'].innerHTML,/Список 1/);assert.match(h.elements['#app'].innerHTML,/own-1\.txt/);
 await h.clickAction('go-jobs');
 assert.match(h.elements['#app'].innerHTML,/Создать задание/);assert.match(h.elements['#app'].innerHTML,/Поиск без искусственной задержки/);
 await h.clickAction('new-task');const form=h.elements['#dialog'].innerHTML;
 assert.match(form,/id='masslook-task-form'/);assert.match(form,/name='name'/);assert.match(form,/name='file'/);
 assert.match(form,/name='delay' value='5'/);assert.match(form,/name='max_users' value='5000'/);
 assert.match(form,/Создать и запустить/);assert.doesNotMatch(form,/пачками по 5/);
 const before=h.elements['#dialog'].innerHTML;await h.poll();assert.equal(h.elements['#dialog'].innerHTML,before);
});

test('Task creation sends its file and retry identity with the selected account and CSRF',async()=>{
 const h=await harness((p,_,o)=>p==='/api/masslook/tasks'?json({ok:true,id:'new-task',total:2}):taskNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('new-task');
 const file=new File(['@first_group\n@second_group'],'own.txt',{type:'text/plain'});
 await h.submitForm('masslook-task-form',{name:'Мой список',request_id:'a'.repeat(32),file,mode:'members',max_users:'5000',delay:'5'});
 const req=h.requests.find(r=>r.path==='/api/masslook/tasks');assert(req);
 assert.equal(req.options.method,'POST');assert.equal(req.options.headers['X-Story-Account'],'2');assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
 assert.equal(req.options.body.get('name'),'Мой список');assert.equal(req.options.body.get('file').name,'own.txt');
 assert.equal(req.options.body.get('request_id'),'a'.repeat(32));assert.equal(req.options.body.get('delay'),'5');
 assert.equal(h.elements['#dialog'].open,false);
});

test('Task controls target only their task and active account',async()=>{
 const h=await harness((p,_,o)=>p==='/api/masslook/tasks/task-2/control'?json({ok:true}):taskNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('task-pause',{id:'task-2'});
 const req=h.requests.find(r=>r.path==='/api/masslook/tasks/task-2/control');
 assert.equal(req.options.headers['X-Story-Account'],'2');assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
 assert.deepEqual(JSON.parse(req.options.body),{action:'pause'});
 assert.equal(h.requests.some(r=>r.path==='/api/source-imports/task-2/control'),false);
});

test('Task chat details paginate and escape file references and error messages',async()=>{
 const h=await harness((p,_,o)=>p.startsWith('/api/masslook/tasks/task-1?')?json({chats:[{ref:'<img onerror=bad>',status:'failed',checked:9,found:1,viewed:0,message:'<script>bad</script>'}],total:200}):taskNormal(p,o));
 await h.clickAction('task-chats',{id:'task-1',offset:'50'});
 assert(h.requests.some(r=>r.path==='/api/masslook/tasks/task-1?offset=50&limit=50'));
 const html=h.elements['#dialog'].innerHTML;assert.match(html,/&lt;img/);assert.match(html,/&lt;script&gt;/);
 assert.doesNotMatch(html,/<img onerror|<script>bad/);assert.match(html,/data-offset='100'/);
});

test('A late task detail response cannot replace a newly opened upload form',async()=>{
 let resolve;const pending=new Promise(r=>resolve=r);
 const h=await harness((p,_,o)=>p.startsWith('/api/masslook/tasks/task-1?')?pending:taskNormal(p,o));
 const request=h.clickAction('task-chats',{id:'task-1'});await h.settle();await h.clickAction('new-task');
 const form=h.elements['#dialog'].innerHTML;
 resolve(json({chats:[],total:0}));await request;
 assert.equal(h.elements['#dialog'].innerHTML,form);assert.match(form,/masslook-task-form/);
});

test('Task features wait for the compatible backend without sending a missing-route request',async()=>{
 const h=await harness((p,_,o)=>scopedNormal(p,o));
 await h.clickAction('new-task');assert.match(h.elements['#toast'].textContent,/обновления сервера/);
 assert.equal(h.requests.some(r=>r.path.startsWith('/api/masslook/tasks')),false);
});

test('Task workspace and filenames are cleared when switching account',async()=>{
 const h=await harness((p,_,o)=>taskNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('go-jobs');
 assert.match(h.elements['#app'].innerHTML,/own-2\.txt/);assert.doesNotMatch(h.elements['#app'].innerHTML,/own-1\.txt/);
});

test('Task cards expose the safe RPC diagnosis and distinguish previous unknown skips',async()=>{
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'){
   const s=taskState(Number(o.headers['X-Story-Account']));
   s.masslook_tasks[0]={...s.masslook_tasks[0],skipped_seen:3,skipped_unknown:2,last_view_error:{code:'RPC_RESPONSE_DECODE',exception_type:'TypeNotFoundError',stage:'view_rpc',diagnostic_id:'abc123abc123',at:1}};
   return json(s);
  }
  return taskNormal(p,o);
 });
 await h.clickAction('go-jobs');const html=h.elements['#app'].innerHTML;
 assert.match(html,/RPC_RESPONSE_DECODE/);assert.match(html,/TypeNotFoundError/);assert.match(html,/abc123abc123/);
 assert.match(html,/Уже просмотрено ранее: 3/);assert.match(html,/Пропущено после прежней потери ответа: 2/);
 assert.match(html,/не засчитана и не отправляется повторно/);
});

test('RPC diagnostic fields are escaped when rendering chat results',async()=>{
 const h=await harness((p,_,o)=>p.startsWith('/api/masslook/tasks/task-1?')?json({chats:[{ref:'@test_group',status:'waiting',checked:1,found:1,viewed:0,message:'Waiting',last_view_error:{code:'<img onerror=bad>',exception_type:'<script>bad</script>',diagnostic_id:'<svg onload=bad>'}}],total:1}):taskNormal(p,o));
 await h.clickAction('task-chats',{id:'task-1'});const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/&lt;img/);assert.match(html,/&lt;script&gt;/);assert.match(html,/&lt;svg/);
 assert.doesNotMatch(html,/<img onerror|<script>bad|<svg onload/);
});

test('Quota card explains account-wide unknown stories separately from a task total',async()=>{
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json({...taskState(1),view_limit_24h:777,reaction_policy_version:2,stats:{people:1970,active:86,views_24h:111},view_budget:{scope:'account',limit:777,confirmed:111,unconfirmed:89,used:200,remaining:577}});
  return taskNormal(p,o);
 });
 assert.match(h.elements['#app'].innerHTML,/200<small> \/ 777/);
 assert.match(h.elements['#app'].innerHTML,/каждому второму|Каждому второму/);
 await h.clickAction('go-jobs');const html=h.elements['#app'].innerHTML;
 assert.match(html,/Квота аккаунта за 24 часа/);assert.match(html,/200 \/ 777/);
 assert.match(html,/Подтверждено: <b>111/);assert.match(html,/Историй без подтверждения: <b>89/);
 assert.match(html,/Осталось: <b>577/);assert.match(html,/Карточки ниже показывают результаты отдельных заданий/);
});

test('Policy v3 describes every third Premium author and always reacting to non-Premium authors',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),reaction_policy_version:3}):taskNormal(p,o));
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/Без Premium — реакция всегда/);assert.match(html,/33%/);
 assert.match(html,/каждому третьему Premium-автору/);assert.match(html,/Счётчик Premium отдельный для каждого аккаунта/);
 assert.doesNotMatch(html,/Каждому второму/);
});

function pacingState(){return {settings:{minute_limit:6,hour_limit:60,interval_seconds:10},minute_used:2,hour_used:12,
 day_used:22,day_limit:777,effective_interval:10,adaptive_multiplier:1,next_available_at:0,author_window_seconds:86400};}

test('Reaction controls are visible in tasks with an explicit opt-in and account-wide pacing',async()=>{
 let safety={status:'active',blocked:false,reactions_enabled:true};
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),safety_version:1,account_safety:safety,
  reaction_policy_version:4,reaction_pacing_version:1,reaction_pacing:pacingState()}):p==='/api/account/safety/reactions'?
  (safety={...safety,reactions_enabled:false},json({ok:true,safety})):taskNormal(p,o));
 await h.clickAction('go-jobs');let html=h.elements['#app'].innerHTML;
 assert.match(html,/Автореакции · аккаунт 1/);assert.match(html,/не более одной|Не более одной|одна реакция/);
 assert.match(html,/2 \/ 6/);assert.match(html,/12 \/ 60/);assert.match(html,/22 \/ 777/);
 assert.match(html,/не гарантированные безопасные нормы|не гарантированные/);
 assert.equal(h.requests.some(r=>r.path==='/api/account/safety/reactions'),false);
 await h.clickAction('safety-reactions',{enabled:'false'});
 const request=h.requests.find(r=>r.path==='/api/account/safety/reactions');
 assert.deepEqual(JSON.parse(request.options.body),{enabled:false});
 assert.equal(request.options.headers['X-Story-Account'],'1');assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
 assert.match(h.elements['#app'].innerHTML,/Выключены/);
});

test('Pacing settings save explicit numeric limits with CSRF to the selected account',async()=>{
 let pacing=pacingState();
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json({...scopedState(Number(o?.headers?.['X-Story-Account']||1)),safety_version:1,
   account_safety:{blocked:false,reactions_enabled:true},reaction_policy_version:4,reaction_pacing_version:1,reaction_pacing:pacing});
  if(p==='/api/account/safety/reaction-pacing'){pacing={...pacing,settings:JSON.parse(o.body)};return json({ok:true,reaction_pacing:pacing});}
  return scopedNormal(p,o);
 });
 await h.clickAction('select-account',{slot:'2'});
 await h.submitForm('reaction-pacing-form',{minute_limit:'4',hour_limit:'40',interval_seconds:'15'});
 const request=h.requests.find(r=>r.path==='/api/account/safety/reaction-pacing');
 assert.deepEqual(JSON.parse(request.options.body),{minute_limit:4,hour_limit:40,interval_seconds:15});
 assert.equal(request.options.headers['X-Story-Account'],'2');assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
});

test('Automatic pacing waits show a deadline and gradual recovery instead of an unexplained pause',async()=>{
 const pacing={...pacingState(),next_available_at:1900000000,reason:'hour',adaptive_multiplier:4,
  effective_interval:40,adaptive_until:1900001000};
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),safety_version:1,
  account_safety:{reactions_enabled:true,blocked:false},reaction_policy_version:4,
  reaction_pacing_version:1,reaction_pacing:pacing}):taskNormal(p,o));
 await h.clickAction('go-jobs');const html=h.elements['#app'].innerHTML;
 assert.match(html,/Автоматическое продолжение после/);assert.match(html,/интервал увеличен в 4 раза/);
 assert.match(html,/ступенями по 15 минут/);assert.match(html,/40 сек/);
});

test('Older backends cannot expose unsupported pacing writes',async()=>{
 const h=await harness((p,_,o)=>taskNormal(p,o));
 await h.clickAction('go-jobs');assert.doesNotMatch(h.elements['#app'].innerHTML,/reaction-pacing-form/);
 await h.submitForm('reaction-pacing-form',{minute_limit:'4',hour_limit:'40',interval_seconds:'15'});
 assert.equal(h.requests.some(r=>r.path==='/api/account/safety/reaction-pacing'),false);
});

test('Account setup provides the official phone instructions and keeps API Hash a password field',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),account:null,telegram_api_mode:'public',telegram_api_configured:true}):taskNormal(p,o));
 await h.clickAction('go-account');const html=h.elements['#app'].innerHTML;
 assert.match(html,/инструкция для телефона/);assert.match(html,/API development tools/);
 assert.match(html,/https:\/\/my.telegram.org/);assert.match(html,/name='api_hash' type='password'/);
 assert.match(html,/Параметры вводятся в форме ZAVOD/);assert.match(html,/Текущие сессии автоматически не меняются/);
});

test('A quota from the previous account disappears while another account is loading',async()=>{
 let resolve;const pending=new Promise(r=>resolve=r);
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'){
   const slot=Number(o.headers['X-Story-Account']);
   return slot===2?pending:json({...taskState(1),view_limit_24h:777,view_budget:{limit:777,confirmed:111,unconfirmed:89,used:200,remaining:577}});
  }
  return taskNormal(p,o);
 });
 assert.match(h.elements['#app'].innerHTML,/Осталось: <b>577/);
 const switching=h.clickAction('select-account',{slot:'2'});await h.settle();
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Осталось: <b>577/);
 resolve(json({...taskState(2),view_limit_24h:777,view_budget:{limit:777,confirmed:52,unconfirmed:148,used:200,remaining:577}}));
 await switching;
 assert.match(h.elements['#app'].innerHTML,/Подтверждено: <b>52/);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Подтверждено: <b>111/);
});

test('Compatible UI keeps the old policy and actual budget until the backend upgrade',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json(taskState(1)):taskNormal(p,o));
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/Premium — только просмотр/);assert.doesNotMatch(html,/Каждому второму/);
 assert.match(html,/<small> \/ 200/);assert.doesNotMatch(html,/\/ 777/);
});

test('Recovery opens the official appeal even before the safety backend upgrade',async()=>{
 const h=await harness((p,_,o)=>taskNormal(p,o));
 await h.clickAction('recovery-open');const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/Разморозка/);assert.match(html,/https:\/\/t.me\/SpamBot/);
 assert.match(html,/после обновления серверного модуля/);
 assert.equal(h.requests.some(r=>r.path.includes('/recovery/')),false);
});

test('Recovery status is account scoped, escaped and never claims automatic appeal submission',async()=>{
 let safety={status:'frozen',blocked:true,can_resume:false,message:'<script>bad</script>',appeal_url:'javascript:bad()',delete_at:1900000000,reactions_enabled:false};
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json({...taskState(1),safety_version:1,account_safety:safety});
  if(p==='/api/account/recovery/check'){safety={...safety,status:'recovered',can_resume:true,message:'Проверено'};return json({ok:true,safety});}
  return taskNormal(p,o);
 });
 assert.match(h.elements['#app'].innerHTML,/Действия аккаунта остановлены/);
 await h.clickAction('recovery-open');let html=h.elements['#dialog'].innerHTML;
 assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/href='javascript:|<script>/);
 assert.match(html,/Это не дата автоматической разморозки/);assert.match(html,/без отправки сообщений/);
 await h.clickAction('recovery-check');html=h.elements['#dialog'].innerHTML;
 assert.match(html,/Продолжить без автореакций/);
 const req=h.requests.find(r=>r.path==='/api/account/recovery/check');
 assert.equal(req.options.method,'POST');assert.equal(req.options.headers['X-Story-Account'],'1');assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');
});

test('Recovery observation and reaction settings send explicit opt-ins only',async()=>{
 const safety={status:'active',blocked:false,reactions_enabled:false};
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),safety_version:1,account_safety:safety}):p.includes('/recovery/watch')||p.includes('/safety/reactions')?json({ok:true,safety}):taskNormal(p,o));
 await h.clickAction('recovery-open');assert.match(h.elements['#dialog'].innerHTML,/раз в 15 минут в течение 24 часов/);
 assert.equal(h.requests.some(r=>r.path.includes('/recovery/')),false);
 await h.clickAction('recovery-watch',{enabled:'true'});await h.clickAction('safety-reactions',{enabled:'true'});
 for(const path of ['/api/account/recovery/watch','/api/account/safety/reactions']){
  assert.deepEqual(JSON.parse(h.requests.find(r=>r.path===path).options.body),{enabled:true});
 }
});

test('A late recovery check cannot replace a newly opened task form',async()=>{
 let resolve;const pending=new Promise(r=>resolve=r),safety={status:'frozen',blocked:true,reactions_enabled:false};
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),safety_version:1,account_safety:safety}):p==='/api/account/recovery/check'?pending:taskNormal(p,o));
 await h.clickAction('recovery-open');const checking=h.clickAction('recovery-check');await h.settle();
 await h.clickAction('new-task');const form=h.elements['#dialog'].innerHTML;
 resolve(json({ok:true,safety}));await checking;
 assert.equal(h.elements['#dialog'].innerHTML,form);
});

test('An appeal starts only on an explicit click and uses the selected account and CSRF',async()=>{
 const safety={status:'frozen',code:'ACCOUNT_FROZEN',blocked:true,reactions_enabled:false};let appeal=null;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json({...taskState(1),safety_version:1,account_safety:safety,appeal_version:1,account_appeal:appeal});
  if(p==='/api/account/recovery/appeal'){appeal={status:'queued',running:true,message:'Подготовка'};return json({ok:true,safety,appeal});}
  return taskNormal(p,o);
 });
 await h.clickAction('recovery-open');assert.match(h.elements['#dialog'].innerHTML,/Запустить апелляцию/);
 assert.equal(h.requests.some(r=>r.path==='/api/account/recovery/appeal'),false);
 await h.clickAction('recovery-appeal');
 const request=h.requests.find(r=>r.path==='/api/account/recovery/appeal');
 assert.equal(request.options.method,'POST');assert.equal(request.options.headers['X-Story-Account'],'1');
 assert.equal(request.options.headers['X-CSRF-Token'],'test-csrf');
 assert.match(h.elements['#dialog'].innerHTML,/Подготовка/);assert.doesNotMatch(h.elements['#dialog'].innerHTML,/Запустить апелляцию/);
 await h.clickAction('recovery-open');assert.equal(h.requests.filter(r=>r.path==='/api/account/recovery/appeal').length,1);
});

test('Bot replies are escaped and personal steps clearly require owner participation',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),safety_version:1,
  account_safety:{status:'frozen',code:'ACCOUNT_FROZEN',blocked:true},appeal_version:1,
  account_appeal:{status:'needs_input',message:'Нужно участие',needed:'CAPTCHA',bot_reply:'<img src=x onerror=bad()>',running:false}}):taskNormal(p,o));
 await h.clickAction('recovery-open');const html=h.elements['#dialog'].innerHTML;
 assert.match(html,/Нужно ваше участие/);assert.match(html,/CAPTCHA/);assert.match(html,/&lt;img/);
 assert.doesNotMatch(html,/<img|Запустить апелляцию|Остановить обращение/);
});

test('Channel synchronization reads the selected account without replaying a create request',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...scopedState(Number(o?.headers?.['X-Story-Account']||1)),channel_management_version:2}):p==='/api/account/channels/sync'?json({ok:true,channels_sync:{synced:1}}):scopedNormal(p,o));
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('channel-sync');
 const req=h.requests.find(r=>r.path==='/api/account/channels/sync');
 assert.equal(req.options.method,'POST');assert.equal(req.options.headers['X-Story-Account'],'2');
 assert.equal(h.requests.some(r=>r.path==='/api/account/channels'),false);
});

function workState(mode='always'){return {settings:{mode,timezone:'Europe/Moscow',intervals:mode==='intervals'?[{start:'11:00',end:'15:00'},{start:'19:00',end:'23:30'}]:[]},allowed:mode==='always',next_open_at:mode==='intervals'?1900000000:0,closes_at:0,invalid:false};}
test('Work schedule is available in tasks and accounts with explicit timezone and overnight help',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),free_mode:true,work_schedule_version:1,work_schedule:workState()}):taskNormal(p,o));
 await h.clickAction('go-jobs');let html=h.elements['#app'].innerHTML;
 assert.match(html,/Время работы · аккаунт 1/);assert.match(html,/Круглосуточно/);assert.match(html,/Europe\/Moscow/);
 assert.match(html,/11:00/);assert.match(html,/23:30/);assert.match(html,/переход через полночь/);assert.match(html,/пропущенные интервалы не догоняются/);
 assert.equal(h.requests.some(r=>r.path==='/api/account/work-schedule'),false);
 await h.clickAction('go-account');assert.match(h.elements['#app'].innerHTML,/work-schedule-form/);
});
test('Multiple work windows save as an account-scoped CSRF-protected request',async()=>{
 let schedule=workState();
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json({...scopedState(Number(o?.headers?.['X-Story-Account']||1)),work_schedule_version:1,work_schedule:schedule});
  if(p==='/api/account/work-schedule'){schedule={...schedule,settings:JSON.parse(o.body)};return json({ok:true,work_schedule:schedule});}
  return scopedNormal(p,o);
 });
 await h.clickAction('select-account',{slot:'2'});
 await h.submitForm('work-schedule-form',{mode:'intervals',timezone:'Europe/Moscow',window_start:['11:00','19:00'],window_end:['15:00','23:30']});
 const r=h.requests.find(r=>r.path==='/api/account/work-schedule');
 assert.deepEqual(JSON.parse(r.options.body),{mode:'intervals',timezone:'Europe/Moscow',intervals:[{start:'11:00',end:'15:00'},{start:'19:00',end:'23:30'}]});
 assert.equal(r.options.headers['X-Story-Account'],'2');assert.equal(r.options.headers['X-CSRF-Token'],'test-csrf');
});
test('Round-the-clock selection explicitly clears the old intervals',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),work_schedule_version:1,work_schedule:workState('intervals')}):p==='/api/account/work-schedule'?json({ok:true,work_schedule:workState()}):taskNormal(p,o));
 await h.submitForm('work-schedule-form',{mode:'always',timezone:'UTC',window_start:['11:00'],window_end:['15:00']});
 const r=h.requests.find(r=>r.path==='/api/account/work-schedule');assert.deepEqual(JSON.parse(r.options.body),{mode:'always',timezone:'UTC',intervals:[]});
});
test('Unsupported backends and invalid local windows never receive a schedule write',async()=>{
 const old=await harness((p,_,o)=>taskNormal(p,o));await old.clickAction('go-jobs');assert.doesNotMatch(old.elements['#app'].innerHTML,/work-schedule-form/);
 await old.submitForm('work-schedule-form',{mode:'always',timezone:'UTC'});assert.equal(old.requests.some(r=>r.path==='/api/account/work-schedule'),false);
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),work_schedule_version:1,work_schedule:workState()}):taskNormal(p,o));
 await h.submitForm('work-schedule-form',{mode:'intervals',timezone:'UTC',window_start:['11:00'],window_end:['11:00']});
 assert.equal(h.requests.some(r=>r.path==='/api/account/work-schedule'),false);
});
test('Closed work window shows automatic next start and preserves other stops',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),work_schedule_version:1,work_schedule:workState('intervals')}):taskNormal(p,o));
 await h.clickAction('go-jobs');const html=h.elements['#app'].innerHTML;
 assert.match(html,/Вне рабочего времени. Следующее окно:/);assert.match(html,/Ручные паузы, ограничения аккаунта и ожидания Telegram сохраняются/);
 assert.match(html,/поданная апелляция работают отдельно/);
});

test('A 500-chat backend advertises the new file cap without changing the people-file cap',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),max_file_chats:500,task_delete_version:1}):taskNormal(p,o));
 await h.clickAction('new-task');assert.match(h.elements['#dialog'].innerHTML,/До 500 чатов/);
 await h.clickAction('import-chats');assert.match(h.elements['#dialog'].innerHTML,/до 500 уникальных чатов/);
 await h.clickAction('import-people');assert.match(h.elements['#dialog'].innerHTML,/до 200 уникальных пользователей/);
});
test('Deleting a task requires an explicit scoped confirmation and removes its card',async()=>{
 let removed=false;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'){const s=taskState(Number(o.headers['X-Story-Account']));return json({...s,max_file_chats:500,task_delete_version:1,masslook_tasks:removed?[]:s.masslook_tasks});}
  if(p==='/api/masslook/tasks/task-2'&&o.method==='DELETE'){removed=true;return json({ok:true});}
  return scopedNormal(p,o);
 });
 await h.clickAction('select-account',{slot:'2'});await h.clickAction('go-jobs');
 assert.match(h.elements['#app'].innerHTML,/data-action='task-delete'/);
 await h.clickAction('task-delete',{id:'task-2'});
 assert.match(h.elements['#dialog'].innerHTML,/уже отправленный запрос сможет завершиться/);
 assert.equal(h.requests.some(r=>r.options?.method==='DELETE'),false);
 await h.clickAction('confirm-task-delete',{id:'task-2',kind:'task',slot:'2',epoch:'1'});
 const r=h.requests.find(r=>r.path==='/api/masslook/tasks/task-2');
 assert.equal(r.options.method,'DELETE');assert.equal(r.options.headers['X-Story-Account'],'2');assert.equal(r.options.headers['X-CSRF-Token'],'test-csrf');
 assert.equal(h.elements['#dialog'].open,false);assert.doesNotMatch(h.elements['#app'].innerHTML,/Список 2/);
});
test('Completed ordinary jobs have a delete action and keep using the ordinary job endpoint',async()=>{
 let removed=false;
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(1),task_delete_version:1,jobs:removed?[]:[{id:'finished-job',kind:'view',status:'done',viewed:3,total:3}]}):p==='/api/jobs/finished-job'&&o.method==='DELETE'?(removed=true,json({ok:true})):taskNormal(p,o));
 await h.clickAction('go-jobs');assert.match(h.elements['#app'].innerHTML,/data-action='job-delete'/);
 await h.clickAction('job-delete',{id:'finished-job'});await h.clickAction('confirm-task-delete',{id:'finished-job',kind:'job',slot:'1',epoch:'0'});
 assert(h.requests.some(r=>r.path==='/api/jobs/finished-job'&&r.options.method==='DELETE'));
 assert.doesNotMatch(h.elements['#app'].innerHTML,/finished-job/);
});
test('Older backends retain the 200-chat hint and cannot receive unsupported delete requests',async()=>{
 const h=await harness((p,_,o)=>taskNormal(p,o));await h.clickAction('go-jobs');
 assert.doesNotMatch(h.elements['#app'].innerHTML,/data-action='task-delete'/);
 await h.clickAction('new-task');assert.match(h.elements['#dialog'].innerHTML,/До 200 чатов/);
 await h.clickAction('confirm-task-delete',{id:'task-1',kind:'task',slot:'1',epoch:'0'});
 assert.equal(h.requests.some(r=>r.options?.method==='DELETE'),false);
});
test('A confirmation from a previously selected account cannot delete the current account task',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'?json({...taskState(Number(o.headers['X-Story-Account'])),task_delete_version:1}):taskNormal(p,o));
 await h.clickAction('task-delete',{id:'task-1'});await h.clickAction('select-account',{slot:'2'});
 await h.clickAction('confirm-task-delete',{id:'task-1',kind:'task',slot:'1',epoch:'0'});
 assert.equal(h.requests.some(r=>r.options?.method==='DELETE'),false);
});


function dayDashboardFixture(stamp,count=155,extra={}){
 const start=Math.floor((stamp+10800)/86400)*86400-10800;
 const data=dashboardFixture();
 const stats={views:count,authors:count?67:0,reactions:count?22:0,unconfirmed_stories:count?3:0,unconfirmed_reactions:0};
 return {...data,version:2,period:'day',timezone:'Europe/Moscow',as_of:stamp,window_start:start,window_end:start+86400,reset_at:start+86400,
  totals:stats,accounts:[{...data.accounts[0],account:{...data.accounts[0].account,phone:'+19995550101'},stats}],
  series:Array.from({length:24},(_,i)=>({start:start+i*3600,end:start+(i+1)*3600,views:i===Math.floor((stamp-start)/3600)?count:0,reactions:0})),...extra};
}
function dayDashboardState(path){return path==='/api/state'?json(optimizedState({dashboard_version:2})):normal(path);}

test('Daily account cards show the phone under username, four metrics and a compact action footer',async()=>{
 const boundary=Date.UTC(2026,11,15,21)/1000;
 const h=await harness(path=>path.startsWith('/api/dashboard?')?json(dayDashboardFixture(boundary-3600)):dayDashboardState(path));
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/@owner<\/p><p class='dashboard-phone'[^>]*>\+19995550101<\/p>/);
 assert.match(html,/Статистика за сегодня с 00:00 по Москве/);assert.match(html,/Активность сегодня/);
 const metrics=html.match(/<dl class='dashboard-account-stats'[^>]*>([\s\S]*?)<\/dl>/)[1];
 assert.equal((metrics.match(/<dd>/g)||[]).length,4);assert.match(metrics,/Без подтв\./);
 assert.match(html,/<div class='dashboard-card-footer'><details[\s\S]*data-action='dashboard-account'/);
 const bad=dayDashboardFixture(boundary-3600);bad.accounts[0].account.phone='<img src=x onerror=bad>';
 const escaped=await harness(path=>path.startsWith('/api/dashboard?')?json(bad):dayDashboardState(path));
 assert.doesNotMatch(escaped.elements['#app'].innerHTML,/<img src=x/);assert.match(escaped.elements['#app'].innerHTML,/&lt;img src=x/);
});

test('Moscow midnight clears yesterday and fetches a fresh day before the thirty-second refresh',async()=>{
 const end=Date.UTC(2026,11,14,21)/1000;let reads=0,release;
 const h=await harness((path,count,options)=>{
  if(path.startsWith('/api/dashboard?')){
   reads++;if(reads===1)return json(dayDashboardFixture(end-2),200,{ETag:'"yesterday"'});
   assert.equal(options.headers['If-None-Match'],undefined);
   return new Promise(resolve=>release=()=>resolve(json(dayDashboardFixture(end,0),200,{ETag:'"today"'})));
  }return dayDashboardState(path);
 });
 h.advance(2000);await h.retry();assert.equal(reads,2);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/>155</);release();await h.settle();
 assert.equal(vm.runInContext('dashboardData.totals.views',h.context),0);
 assert.equal(vm.runInContext('dashboardData.window_start',h.context),end);
 assert.equal(vm.runInContext('dashboardHour',h.context),0);
});

test('Returning from a hidden tab after midnight invalidates yesterday without background requests',async()=>{
 const end=Date.UTC(2026,11,14,21)/1000;let reads=0;
 const h=await harness(path=>path.startsWith('/api/dashboard?')?json(dayDashboardFixture(reads++===0?end-1:end+60,reads===1?155:0)):dayDashboardState(path));
 await h.visibility('hidden');h.advance(61000);await h.poll();assert.equal(reads,1);
 await h.visibility('visible');assert.equal(reads,2);assert.equal(vm.runInContext('dashboardData.totals.views',h.context),0);
});

test('Midnight refresh respects Retry-After and does not show yesterday while waiting',async()=>{
 const end=Date.UTC(2026,11,14,21)/1000;let reads=0;
 const h=await harness(path=>{
  if(path.startsWith('/api/dashboard?')){reads++;if(reads===1)return json(dayDashboardFixture(end-1));if(reads===2)return json({detail:'Wait'},429,{'Retry-After':'90'});return json(dayDashboardFixture(end+90,0));}
  return dayDashboardState(path);
 });
 await h.clickAction('dashboard-refresh');assert.equal(reads,2);
 h.advance(1000);await h.retry();assert.equal(reads,2);assert.doesNotMatch(h.elements['#app'].innerHTML,/>155</);
 h.advance(88000);await h.poll();assert.equal(reads,2);
 h.advance(1000);await h.poll();assert.equal(reads,3);assert.equal(vm.runInContext('dashboardData.totals.views',h.context),0);
});

test('A late response from yesterday cannot replace or recache the new day',async()=>{
 const end=Date.UTC(2026,11,14,21)/1000;let reads=0,release;
 const h=await harness(path=>{
  if(path.startsWith('/api/dashboard?')){reads++;if(reads===1)return json(dayDashboardFixture(end-2),200,{ETag:'"old"'});if(reads===2)return new Promise(resolve=>release=resolve);return json(dayDashboardFixture(end,0),200,{ETag:'"new"'});}
  return dayDashboardState(path);
 });
 const refresh=h.clickAction('dashboard-refresh');await h.settle();h.advance(2000);await h.retry();
 release(json(dayDashboardFixture(end-1),200,{ETag:'"late"'}));await refresh;
 assert.equal(vm.runInContext('dashboardData.totals.views',h.context),0);
 assert.equal(vm.runInContext('readCache.get("1:/api/dashboard?scope=all").etag',h.context),'"new"');
});


test('Midnight also honors a server pause returned by the shared state poll',async()=>{
 const end=Date.UTC(2026,11,14,21)/1000;let reads=0,limited=false;
 const h=await harness(path=>{
  if(path==='/api/state'&&limited)return json({detail:'Server pause'},429,{'Retry-After':'60'});
  if(path.startsWith('/api/dashboard?')){reads++;return json(dayDashboardFixture(reads===1?end-1:end+60,reads===1?155:0));}
  return dayDashboardState(path);
 });
 limited=true;await h.poll();h.advance(1000);await h.retry();assert.equal(reads,1);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/>155</);
 limited=false;h.advance(59000);await h.poll();assert.equal(reads,2);
 assert.equal(vm.runInContext('dashboardData.totals.views',h.context),0);
});


test('A legacy backend shows an explicit phone capability notice instead of a failed refresh instruction',async()=>{
 const h=await harness(dashboardResponder);
 assert.match(h.elements['#app'].innerHTML,/Телефон: после обновления/);
 assert.match(h.elements['#app'].innerHTML,/Номер телефона появится после обновления серверного модуля/);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Если номер ещё не загружен, откройте профиль/);
 assert.match(h.elements['#app'].innerHTML,/Подтверждённая активность за последние 24 часа/);
});

test('Import starting during account selection does not show a false account load error',async()=>{
 let release;
 const h=await harness((p,_,o)=>{
  if(p==='/api/state'&&o.headers['X-Story-Account']==='2')return new Promise(resolve=>release=resolve);
  if(p==='/api/account/tdata'&&o.method==='POST')return json({ok:true});
  return normal(p);
 });
 const switching=vm.runInContext('selectAccount(2)',h.context);await h.settle();assert(release);
 await vm.runInContext("api('/api/account/tdata',{method:'POST',body:new FormData()})",h.context);
 release(json({...emptyState,active_account:2}));await switching;await h.settle();
 assert.doesNotMatch(h.elements['#toast'].textContent,/Не удалось загрузить аккаунт/);
 assert.equal(h.requests.filter(r=>r.path==='/api/account/tdata').length,1);
 assert.equal(vm.runInContext('accountSlot',h.context),2);
});

test('An actual account selection error is still visible',async()=>{
 const h=await harness((p,_,o)=>p==='/api/state'&&o.headers['X-Story-Account']==='2'
  ?json({detail:'Сохранение временно недоступно.'},503):normal(p));
 await vm.runInContext('selectAccount(2)',h.context);
 assert.equal(h.elements['#toast'].textContent,'Сохранение временно недоступно.');
});

function withDialogs(handle){
 return (path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(Number(options.headers['X-Story-Account']),{dialogs_version:1,anime_version:1}));
  if(path.startsWith('/api/account/dialogs/'))return handle(path.split('/').pop(),options);
  return zavodTwoResponder(path,count,options);
 };
}
const dmPage=(items=[],next='',active_account=1)=>json({ok:true,page:{active_account,items,next}});
const dmSample={title:'Анна <img src=x>',preview:'<script>private-preview</script>',key:'chat-1',ref:'x'.repeat(32),unread:2,at:1700000000};

test('Profile viewer requires server support and stays idle until opened, with read-only scope and no cached chat content',async()=>{
 const old=await harness(zavodTwoResponder);await old.clickAction('go-account');
 assert.doesNotMatch(old.elements['#app'].innerHTML,/dm-open/);
 const h=await harness(withDialogs((kind,options)=>{
  if(kind==='inbox')return dmPage([dmSample]);
  return dmPage([{id:1,text:'<img onerror=alert()>',at:1700000000,out:false,sender:'<b>Имя</b>'},
    {id:2,text:'Свой текст',at:1700000010,out:true,media:'Фото',reply_to:1}],'n'.repeat(32));
 }));
 await h.clickAction('go-account');
 const panel=h.elements['#app'].innerHTML;
 assert.match(panel,/data-action='dm-open'/);assert.match(panel,/Аниме|аниме-портрет/);
 assert.match(panel,/без кавычек и ссылок/);
 assert(!h.requests.some(r=>r.path.includes('/dialogs/')));
 const dialog=h.elements['#dialog'];
 await h.clickAction('dm-open');
 assert.match(dialog.innerHTML,/Анна &lt;img/);assert.doesNotMatch(dialog.innerHTML,/<script>|<img/);
 assert.match(dialog.innerHTML,/Непрочитанных 2/);assert.match(dialog.innerHTML,/Архив/);
 await h.clickAction('dm-chat',{id:'0'});
 const req=h.requests.at(-1);
 assert.equal(req.path,'/api/account/dialogs/history');assert.equal(req.options.method,undefined);
 assert.equal(req.options.headers['X-Story-Account'],'1');assert.equal(req.options.headers['X-Story-Dialog-Owner'],'90001');
 assert.equal(req.options.headers['X-CSRF-Token'],'test-csrf');assert.equal(req.options.headers['X-Story-Dialog'],dmSample.ref);
 assert.equal(req.options.cache,'no-store');assert.equal(req.options.body,undefined);
 assert.match(dialog.innerHTML,/dm-mine/);assert.match(dialog.innerHTML,/Свой текст/);
 assert.match(dialog.innerHTML,/&lt;b&gt;Имя&lt;\/b&gt;/);assert.match(dialog.innerHTML,/Предыдущие сообщения/);
 assert.match(dialog.innerHTML,/blockquote/);assert.doesNotMatch(dialog.innerHTML,/<img|<script|<textarea/);
 assert(!vm.runInContext('[...readCache.keys()].some(k=>k.includes("dialogs"))',h.context));
 const n=h.requests.length;await h.poll();assert.equal(h.requests.length,n);
 await h.clickAction('dm-back');assert.match(dialog.innerHTML,/private-preview/);assert.doesNotMatch(dialog.innerHTML,/Свой текст/);
 await h.clickAction('dm-close');assert.equal(dialog.innerHTML,'');assert(!dialog.open);
});

test('Inbox, archive, pagination, expired cursor recovery and tab hiding',async()=>{
 const h=await harness(withDialogs((kind,{headers})=>{
  const cursor=headers['X-Story-Dialog'];
  if(kind==='inbox')return dmPage([]);
  if(kind==='archive')return cursor?dmPage([dmSample,{...dmSample,key:'other',title:'Архивный чат'}]):dmPage([dmSample],'a'.repeat(32));
  if(cursor==='o'.repeat(32))return dmPage([{id:2,text:'Старое'}]);
  if(cursor==='e'.repeat(32))return json({detail:'Откройте список диалогов заново.',code:'DIALOG_EXPIRED'},400);
  return dmPage([{id:3,text:'Новое'}],'o'.repeat(32));
 }));
 await h.clickAction('go-account');await h.clickAction('dm-open');const dialog=h.elements['#dialog'];
 assert.match(dialog.innerHTML,/Нет доступных/);
 await h.clickAction('dm-folder',{id:'archive'});await h.clickAction('dm-more');
 assert.match(dialog.innerHTML,/Архивный чат/);assert.equal(dialog.innerHTML.match(/private-preview/g).length,2);
 await h.clickAction('dm-chat',{id:'1'});await h.clickAction('dm-more');
 assert.match(dialog.innerHTML,/Старое[\s\S]*Новое/);assert.doesNotMatch(dialog.innerHTML,/Предыдущие сообщения/);
 await h.visibility('hidden');assert.equal(dialog.innerHTML,'');assert(!dialog.open);
 const expired=await harness(withDialogs(kind=>kind==='history'?json({detail:'Откройте заново',code:'DIALOG_EXPIRED'},400):dmPage([dmSample])));
 await expired.clickAction('go-account');await expired.clickAction('dm-open');await expired.clickAction('dm-chat',{id:'0'});
 assert.match(expired.elements['#dialog'].innerHTML,/К списку/);await expired.clickAction('dm-retry');
 assert.equal(expired.requests.at(-1).path,'/api/account/dialogs/inbox');
});

test('A late private response cannot appear on another account, or after returning to list',async()=>{
 let release;
 const h=await harness(withDialogs(kind=>kind==='inbox'?dmPage([dmSample]):new Promise(resolve=>{release=resolve;})));
 await h.clickAction('go-account');await h.clickAction('dm-open');
 const late=h.clickAction('dm-chat',{id:'0'});await h.settle();
 await h.clickAction('dm-back');release(dmPage([{id:9,text:'secret-late'}]));await late;
 assert.doesNotMatch(h.elements['#dialog'].innerHTML,/secret-late/);
 const switching=h.clickAction('dm-chat',{id:'0'});await h.settle();
 await h.changeField('account-picker','30');release(dmPage([{id:12,text:'secret-after-switch'}]));await switching;
 assert.equal(h.elements['#dialog'].innerHTML,'');assert.equal(vm.runInContext('accountSlot',h.context),30);
 const other=await harness(withDialogs(()=>dmPage([dmSample],'',30)));await other.clickAction('go-account');await other.clickAction('dm-open');
 assert.doesNotMatch(other.elements['#dialog'].innerHTML,/private-preview/);
 assert.match(other.elements['#dialog'].innerHTML,/Обновите список/);
});

test('Only known anime and legacy preview paths are used for generated profile images',async()=>{
 const h=await harness(zavodTwoResponder);
 const preview='/api/account/profile/generator/avatar/anime1_1'+'a'.repeat(31);
 const html=vm.runInContext('generatorReport('+JSON.stringify(generatedProfile('test',{avatar_url:preview}))+')',h.context);
 assert(html.includes(preview+'?account=1'));
 const foreign=vm.runInContext('generatorReport('+JSON.stringify(generatedProfile('test',{avatar_url:'https://example.test'+preview}))+')',h.context);
 assert.doesNotMatch(foreign,/<img/);
});

test('Progress reads stay on one operation, update a real step and end after a single POST',async()=>{
 let release;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(1,{progress_version:1}));
  if(path==='/api/account/profile/generate')return new Promise(resolve=>release=()=>resolve(json({generation:generatedProfile()})));
  if(path==='/api/account/progress')return json({active_account:1,progress:{position:4,total:9,label:'Свободный username <b>тест</b>'}});
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');
 const node=h.elements['#generator-progress']={innerHTML:'',isConnected:true};
 const work=h.clickAction('generate-profile');await h.settle();
 assert.match(h.elements['#dialog'].innerHTML,/generator-progress[\s\S]*<progress/);
 const post=h.requests.find(q=>q.path==='/api/account/profile/generate');
 const key=post.options.headers['X-Story-Operation'];assert.match(key,/^[a-f0-9]{32}$/);
 await h.retry();
 const read=h.requests.find(q=>q.path==='/api/account/progress');
 assert.equal(read.options.headers['X-Story-Operation'],key);
 assert.equal(read.options.headers['X-Story-Account'],'1');assert.equal(read.options.cache,'no-store');
 assert.match(node.innerHTML,/Этап 4 из 9/);assert.match(node.innerHTML,/max="9" value="3"/);
 assert.match(node.innerHTML,/&lt;b&gt;/);assert.doesNotMatch(node.innerHTML,/<b>/);
 release();await work;
 assert.match(h.elements['#dialog'].innerHTML,/Подтверждено изменений[\s\S]*4 из 4/);
 assert.equal(h.requests.filter(q=>q.options.method==='POST').length,1);
 assert.equal([...h.timers.values()].filter(t=>[550,1400,6000].includes(t.delay)).length,0);
});

test('A closed generator never replaces the next dialog and partial success is not a full bar',async()=>{
 let release,late;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(1,{progress_version:1}));
  if(path==='/api/account/profile/generate')return new Promise(resolve=>release=()=>resolve(json({generation:generatedProfile()})));
  if(path==='/api/account/progress')return new Promise(resolve=>late=()=>resolve(json({active_account:1,progress:{label:'Поздно',position:3,total:9}})));
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');
 const node=h.elements['#generator-progress']={innerHTML:'',isConnected:true};
 const work=h.clickAction('generate-profile');await h.settle();
 const pending=h.retry();await h.settle();
 vm.runInContext("showDialog('Другое окно')",h.context);
 release();await work;late();await pending;
 assert.doesNotMatch(node.innerHTML,/Поздно/);assert.match(h.elements['#dialog'].innerHTML,/Другое окно/);
 const html=vm.runInContext("generatorReport({status:'partial',steps:{about:{status:'done'},name:{status:'uncertain'}}})",h.context);
 assert.match(html,/max="4" value="1"/);assert.match(html,/1 из 4/);
});

test('Budget meters use the server values, cap overflow and do not estimate unknown work',async()=>{
 const h=await harness(normal);
 const snapshot=optimizedState({discovery:{settings:{hour_limit:300,day_limit:2500,cache_seconds:120},hour_used:163,day_used:1500},
  account_safety:{reactions_enabled:true},reaction_pacing_version:1,reaction_pacing:{settings:{minute_limit:1,hour_limit:7},hour_used:8,minute_used:0,day_used:17,day_limit:777,effective_interval:10}});
 const html=vm.runInContext('state='+JSON.stringify(snapshot)+';discoveryPanel()+reactionPacingPanel()',h.context);
 for(const [max,val] of [[300,163],[2500,1500],[1,0],[7,7],[777,17]])assert(html.includes('max="'+max+'" value="'+val+'"'));
 assert.match(html,/quota-meter full/);
 const busy=vm.runInContext("activityBar('Ждём ответ')",h.context);
 assert.match(busy,/<progress/);assert.doesNotMatch(busy,/value=|%/);
 assert.equal(vm.runInContext("jobProgress('Стоп',0,0,'paused')",h.context),'');
});

test('A slow import reports its own account step, hides the bar on failure and never retries the import',async()=>{
 let stop,notice;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(1,{progress_version:1}));
  if(path==='/api/account/tdata')return new Promise(resolve=>stop=()=>resolve(json({detail:'Проверка остановлена'},409)));
  if(path==='/api/account/progress')return json({active_account:1,progress:{position:3,total:8,label:'Проверяем содержимое архива'}});
  return zavodTwoResponder(path,count,options);
 });
 h.context.document.body.appendChild=el=>notice=el;
 const promise=vm.runInContext("api('/api/account/tdata',{method:'POST',body:new FormData()}).catch(e=>e.message)",h.context);
 await h.retry();
 assert.match(notice.innerHTML,/Этап 3 из 8/);
 stop();assert.equal(await promise,'Проверка остановлена');
 assert(notice.removed);assert.equal(h.requests.filter(q=>q.path==='/api/account/tdata').length,1);
 assert.equal(vm.runInContext('accountWrites',h.context),0);
});

test('Start all is offered with an open gate and refreshes the paused account cards immediately',async()=>{
 let guard={held:false,jobs_paused:false,revision:7,attention:4,
  job_queues:{enabled:0,resumable:26,blocked:4,review:0,idle:0}};
 let reads=0;
 const writes=[];
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json(optimizedState({dashboard_version:1,fleet_safety:guard}));
  if(p.startsWith('/api/dashboard?')){
   reads++;
   const d=dashboardFixture();
   const active=guard.job_queues.enabled>0;
   Object.assign(d.accounts[0],{status:active?'queued':'paused',tasks:active?{queued:1}:{paused:1},
    waits:active?[]:[{pause_reason:'storage_error',steps:1}]});
   return json(d);
  }
  if(p==='/api/safety/jobs'){
   const action=JSON.parse(o.body);writes.push(action);
   guard={...guard,jobs_paused:action.paused,revision:guard.revision+1,
    job_queues:{...guard.job_queues,enabled:26,resumable:0}};
   return json(guard);
  }
  return normal(p);
 });
 const html=()=>h.elements['#app'].innerHTML;
 assert.match(html(),/job-switch resume/);
 assert.match(html(),/Сбой сохранения/);
 const initial=reads;
 await h.clickAction('fleet-jobs',{revision:'7',pause:'0'});
 assert.equal(reads,initial+1);
 assert.match(html(),/job-switch pause/);
 assert.doesNotMatch(html(),/Сбой сохранения/);
 assert.match(h.elements['#toast'].textContent,/Включено очередей — 26.*ограничено аккаунтов — 4/);
 await h.clickAction('fleet-jobs',{revision:'8',pause:'1'});
 assert.match(html(),/job-switch resume/);
 assert.match(html(),/включая ручные паузы/);
 await h.clickAction('fleet-jobs',{revision:'9',pause:'0'});
 assert.deepEqual(writes,[{paused:false,revision:7,resume_all:true},
  {paused:true,revision:8},{paused:false,revision:9,resume_all:true}]);
 assert.ok(!h.requests.some(r=>r.path.includes('/control')||r.path.includes('/review')||r.path.includes('/recovery/')));
});

test('Mixed accounts can start remaining queues without pausing working accounts',async()=>{
 let guard={held:false,jobs_paused:false,revision:12,attention:0,
  job_queues:{enabled:1,resumable:2,blocked:0,review:0,idle:1}};
 const writes=[];
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json(optimizedState({fleet_safety:guard}));
  if(p==='/api/safety/jobs'){
   writes.push(JSON.parse(o.body));
   guard={...guard,revision:13,job_queues:{...guard.job_queues,enabled:3,resumable:0}};
   return json(guard);
  }
  return normal(p);
 });
 assert.match(h.elements['#app'].innerHTML,/job-switch pause/);
 assert.match(h.elements['#app'].innerHTML,/Продолжить остальные/);
 await h.clickAction('fleet-jobs',{revision:'12',pause:'0',remaining:'1'});
 assert.deepEqual(writes,[{paused:false,revision:12,resume_all:true}]);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Продолжить остальные/);
});

test('Sticky switch pauses and continues the entire scheduler with one request per press',async()=>{
 let guard={held:false,jobs_paused:false,revision:0,attention:0};
 const writes=[];
 const h=await harness((p,_,o)=>{
  if(p==='/api/state')return json(optimizedState({fleet_safety:guard}));
  if(p==='/api/safety/jobs'){
   const body=JSON.parse(o.body);
   assert.equal(o.headers['X-CSRF-Token'],'test-csrf');
   assert.equal(o.method,'POST');
   writes.push(body);
   guard={...guard,jobs_paused:body.paused,revision:guard.revision+1};
   return json(guard);
  }
  return normal(p);
 });
 const html=()=>h.elements['#app'].innerHTML;
 assert.match(html(),/mobile-brand.*ZAVOD.*job-switch-host.*job-switch pause/);
 assert.doesNotMatch(html(),/data-action=['"]fleet-pause/);
 await h.clickAction('fleet-jobs',{revision:'0',pause:'1'});
 assert.match(html(),/job-switch resume/);
 assert.match(html(),/Задания на паузе во всех аккаунтах/);
 assert.match(html(),/Общая пауза/);
 assert.match(html(),/Завершено/);
 assert.equal(vm.runInContext("dashboardQueue({running:1,queued:2,waiting:3,paused:4}).includes('<b>10</b> на паузе')",h.context),true);
 assert.equal(vm.runInContext("verifyServerState({...state,fleet_safety:{revision:0,jobs_paused:false}}).fleet_safety.jobs_paused",h.context),true);
 await h.clickAction('fleet-jobs',{revision:'0',pause:'1'});
 await h.clickAction('fleet-jobs',{revision:'1',pause:'0'});
 assert.match(html(),/job-switch pause/);
 assert.doesNotMatch(html(),/Задания на паузе во всех аккаунтах/);
 assert.deepEqual(writes,[{paused:true,revision:0},{paused:false,revision:1}]);
 assert.ok(!h.requests.some(r=>r.path.includes('/control')||r.path.includes('/recovery/')||r.path.includes('/review')));
});

test('Switch resists double clicks, refuses stale resumes and defers to the safety lock',async()=>{
 let guard={held:false,jobs_paused:true,revision:9};
 let release,writes=0;
 const h=await harness(async p=>{
  if(p==='/api/state')return json(optimizedState({fleet_safety:guard}));
  if(p==='/api/safety/jobs'){
   writes++;
   await new Promise(resolve=>release=resolve);
   guard={...guard,held:true,reason:'automatic',revision:10};
   return json({detail:'Сработала защита.'},409);
  }
  return normal(p);
 });
 const press=()=>h.clickAction('fleet-jobs',{revision:'9',pause:'0'});
 const first=press();
 await h.settle();
 assert.match(vm.runInContext('jobSwitch()',h.context),/aria-busy="true" disabled/);
 await press();
 release();await first;
 assert.equal(writes,1);
 assert.match(h.elements['#app'].innerHTML,/job-switch held/);
 assert.doesNotMatch(h.elements['#app'].innerHTML,/data-action="fleet-jobs"/);
 await press();
 assert.equal(writes,1);
 assert.match(h.elements['#toast'].textContent,/Сработала защита/);
});

test('Unconfirmed switch request does not retry, resume tasks or claim success',async()=>{
 const h=await harness(p=>{
  if(p==='/api/state')return json(optimizedState({fleet_safety:{held:false,jobs_paused:true,revision:3}}));
  if(p==='/api/safety/jobs')return json({detail:'Хранилище недоступно.'},503);
  return normal(p);
 });
 await h.clickAction('fleet-jobs',{revision:'3',pause:'0'});
 assert.match(h.elements['#toast'].textContent,/Хранилище недоступно/);
 assert.match(h.elements['#app'].innerHTML,/job-switch resume/);
 assert.equal(h.requests.filter(q=>q.options.method==='POST').length,1);
});

test('Fleet hold is explicit, persisted and lifting it never resumes tasks',async()=>{
 let guard={held:false,revision:0,attention:0},writes=[];
 const h=await harness((p,_,options)=>{
  if(p==='/api/state')return json(optimizedState({safety_version:1,fleet_safety:guard}));
  if(p==='/api/safety')return json({...guard,accounts:[{slot:1,status:'frozen',code:'ACCOUNT_FROZEN',delete_at:1798300800}],events:[{at:1798300000,slot:1,code:'ACCOUNT_FROZEN',operation:'view'}]});
  if(p.startsWith('/api/safety/')){
   writes.push([p,options.headers['X-CSRF-Token'],options.body]);
   guard={held:p.endsWith('pause'),revision:guard.revision+1,reason:'manual',attention:1,delete_at:1798300800,deadline_slot:1};
   return json(guard);
  }
  return normal(p);
 });
 assert.match(h.elements['#app'].innerHTML,/Пауза для всех/);
 await h.clickAction('fleet-pause');
 assert.match(h.elements['#app'].innerHTML,/Все задания на паузе/);
 assert.match(h.elements['#app'].innerHTML,/риск удаления/);
 await h.clickAction('fleet-report');
 assert.match(h.elements['#dialog'].innerHTML,/Возможно удаление/);
 assert.match(h.elements['#dialog'].innerHTML,/Заморозка/);
 assert.match(h.elements['#dialog'].innerHTML,/просмотр/);
 await h.clickAction('fleet-review',{revision:'1'});
 assert.equal(writes.length,1);
 await h.clickAction('fleet-confirm',{revision:'1'});
 assert.deepEqual(writes.map(w=>w[0]),['/api/safety/pause','/api/safety/review']);
 assert.ok(writes.every(w=>w[1]==='test-csrf'));
 assert.deepEqual(JSON.parse(writes[1][2]),{revision:1,reviewed:true});
 assert.ok(!h.requests.some(r=>r.path.includes('/control')||r.path.includes('/recovery/')));
});

test('Fleet report never runs Telegram checks on open or reports success after failed persistence',async()=>{
 const h=await harness(p=>{
  if(p==='/api/state')return json(optimizedState({safety_version:1,fleet_safety:{held:false,revision:0}}));
  if(p==='/api/safety/pause')return json({detail:'Не удалось сохранить паузу.'},503);
  if(p==='/api/safety')return json({held:false,revision:0,accounts:[{slot:1,status:'active'}],events:[]});
  return normal(p);
 });
 await h.clickAction('fleet-report');
 await h.clickAction('fleet-pause');
 assert.doesNotMatch(h.elements['#app'].innerHTML,/Все задания на паузе/);
 assert.ok(!h.requests.some(r=>r.path.includes('/recovery/')||r.path.includes('/profile')));
 const legacy=await harness(normal);
 assert.doesNotMatch(legacy.elements['#app'].innerHTML,/Пауза для всех/);
});

test('Local limits warn at exactly 80 percent without interpreting them as a Telegram score',async()=>{
 const h=await harness(normal);
 const row={account:{slot:1},view_budget:{used:79,limit:100,confirmed:55},discovery:{settings:{hour_limit:300}}};
 const render=()=>vm.runInContext('limitSummary('+JSON.stringify(row)+',100,true)',h.context);
 assert.equal(render(),'');
 row.view_budget.used=80;
 assert.match(render(),/ZAVOD.*Просмотры.*80 из 100.*осталось 20/);
 row.view_budget.used=100;
 assert.match(render(),/лимит исчерпан/);
 row.view_budget.used=104;
 assert.match(render(),/лимит превышен/);
 const details=vm.runInContext('limitDetails('+JSON.stringify(row)+')',h.context);
 assert.match(details,/Превышение на 4/);
 assert.match(details,/max="100" value="100"/);
 assert.doesNotMatch(details,/NaN|undefined|осталось -/i);
 row.view_budget.limit=0;
 assert.equal(render(),'');
});

test('A Telegram stop takes precedence over local alerts, expires at the reported time and stays account-local',async()=>{
 const h=await harness(normal);
 const row={account:{slot:1},cooldown_until:200,discovery:{settings:{hour_limit:50},hour_used:45}};
 const render=t=>vm.runInContext('limitSummary('+JSON.stringify(row)+','+t+',true)',h.context);
 assert.match(render(199),/FLOOD_WAIT.*МСК/);
 assert.doesNotMatch(render(199),/Поиск|автоматически/);
 assert.match(render(200),/Поиск.*осталось 5/);
 row.safety={blocked:true,code:'SPAM_RESTRICTED',message:'PEER_FLOOD <img src=x>'};
 assert.match(render(300),/PEER_FLOOD.*ручная проверка/);
 assert.doesNotMatch(render(300),/FLOOD_WAIT|Поиск|<img/);
 const cleared=vm.runInContext("state={account:null,active_account:1,cooldown_until:Date.now()/1000+3600};selectedLimitNotice()",h.context);
 assert.equal(cleared,'');
});

test('All-account cards use recorded attempts and rolling limits without issuing new requests',async()=>{
 const data=dayDashboardFixture(Date.UTC(2026,11,26,10)/1000);
 const row=data.accounts[0];
 row.reaction_pacing={settings:{hour_limit:7,minute_limit:1},hour_used:6,minute_used:0};
 const h=await harness(path=>path.startsWith('/api/dashboard?')?json(data):dayDashboardState(path));
 const html=h.elements['#app'].innerHTML;
 assert.match(html,/Реакции · 1 ч · 6 из 7 · осталось 1/);
 assert.match(html,/Лимиты ZAVOD/);
 assert.equal(h.requests.filter(r=>r.path.startsWith('/api/dashboard?')).length,1);
 assert.ok(!h.requests.some(r=>r.options.method&&r.options.method!=='GET'));
});

test('Fifty slots keep the last profile separate from background jobs and report storage',async()=>{
 const h=await harness((path,count,options)=>{
  const slot=Number(options?.headers?.['X-Story-Account']||1);
  if(path==='/api/state')return json(zavodTwoState(slot,{max_accounts:50,queue_slots:30,
   storage_capacity:{database_bytes:13*1048576,database_limit:32*1048576}}));
  return zavodTwoResponder(path,count,options);
 });
 await h.clickAction('go-account');
 const account=()=>h.elements['#app'].innerHTML;
 assert.match(account(),/<option value='50'/);
 assert.doesNotMatch(account(),/<option value='51'/);
 assert.match(account(),/База аккаунтов/);
 assert.match(account(),/Свободно 19 МиБ/);
 await h.changeField('account-picker','50');
 assert.equal(vm.runInContext('accountSlot',h.context),50);
 assert.match(account(),/Слот 50 · Управление профилем/);
 assert.doesNotMatch(account(),/Бюджет поиска|Автореакции ·/);
 await h.changeField('account-picker','51');
 assert.equal(vm.runInContext('accountSlot',h.context),50);
 await h.changeField('account-picker','1');
 assert.doesNotMatch(account(),/Фоновые задания здесь/);
});

test('All fifty account slots can open background job pages when the backend enables them',async()=>{
 for(const queueSlots of [50,undefined]){
  const accounts=[1,31,50].map(slot=>({slot,user_id:String(90000+slot),name:'Owner '+slot,
   username:'owner_'+slot,created_at:1,profile_loaded:true}));
  const h=await harness((path,count,options)=>{
   const slot=Number(options?.headers?.['X-Story-Account']||1);
   if(path==='/api/state')return json(zavodTwoState(slot,{max_accounts:50,queue_slots:queueSlots,
    account:accounts.find(account=>account.slot===slot),accounts}));
   if(path==='/api/account/profile')return json({account:accounts.find(account=>account.slot===slot)});
   return zavodTwoResponder(path,count,options);
  });
  for(const slot of [31,50]){
   await h.clickAction('go-account');
   await h.changeField('account-picker',String(slot));
   assert.equal(vm.runInContext('accountSlot',h.context),slot);
   assert.doesNotMatch(h.elements['#app'].innerHTML,/Управление профилем\. Фоновые задания/);
   await h.clickAction('go-jobs');
   assert.equal(vm.runInContext('page',h.context),'jobs');
   await h.clickAction('go-sources');
   assert.equal(vm.runInContext('page',h.context),'sources');
  }
 }
});

test('Chat cleanup asks for confirmation above Dialogs and sends the selected account once',async()=>{
 let cleanup=null,writes=0;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(1,{chat_cleanup_version:1,dialogs_version:1}));
  if(path==='/api/account/chat-cleanup'){
   if(options.method==='POST'){
    writes++;const input=JSON.parse(options.body);assert.equal(input.account_id,'90001');
    cleanup={id:input.request_id,status:'queued',phase:'scan',message:'Собираем группы',scanned:0};
   }
   return json({active_account:1,cleanup});
  }
  return normal(path);
 });
 await h.clickAction('go-account');
 const html=h.elements['#app'].innerHTML;
 assert.ok(html.indexOf("data-action='cleanup-open'")>=0&&html.indexOf("data-action='cleanup-open'")<html.indexOf("data-action='dm-open'"));
 await h.clickAction('cleanup-open');
 assert.equal(writes,0);
 const content=h.elements['#dialog'].innerHTML;
 assert.match(content,/администратор или владелец/);assert.match(content,/личные переписки/);
 const id=content.match(/data-id='([^']+)'/)[1];
 await h.clickAction('cleanup-start',{id,account:'90001',epoch:'0'});
 assert.equal(writes,1);assert.match(h.elements['#dialog'].innerHTML,/Очистка чатов/);
 await h.clickAction('close-dialog');
 assert.equal(writes,1);
});

test('Chat cleanup hides until supported and rejects confirmation after selecting another account',async()=>{
 let version=0,writes=0;
 const h=await harness((path,count,options)=>{
  if(path==='/api/state')return json(zavodTwoState(Number(options.headers['X-Story-Account']||1),{chat_cleanup_version:version}));
  if(path==='/api/account/chat-cleanup'){
   if(options.method==='POST')writes++;
   return json({cleanup:null});
  }
  return normal(path);
 });
 await h.clickAction('go-account');assert.doesNotMatch(h.elements['#app'].innerHTML,/data-action=['"]cleanup-open['"]/);
 version=1;await h.poll();await h.clickAction('cleanup-open');
 await h.clickAction('select-account',{slot:'30'});
 await h.clickAction('cleanup-start',{id:'synthetic-cleanup-request',account:'90001',epoch:'0'});
 assert.equal(writes,0);
});

test('Seventy-five accounts keep slot 75 selectable with background tasks and remember it on reload',async()=>{
 const accounts=[1,50,51,75].map(slot=>({slot,user_id:String(90000+slot),name:'Owner '+slot,
  username:'owner_'+slot,created_at:1,profile_loaded:true}));
 const memory=new Map([['zavod.active_account','75']]);
 const h=await harness((path,count,options)=>{
  const slot=Number(options?.headers?.['X-Story-Account']||1);
  if(path==='/api/state')return json(zavodTwoState(slot,{max_accounts:75,queue_slots:75,
   account:accounts.find(account=>account.slot===slot),accounts}));
  if(path==='/api/account/profile')return json({account:accounts.find(account=>account.slot===slot)});
  return zavodTwoResponder(path,count,options);
 },'',false,{getItem:key=>memory.get(key),setItem:(key,value)=>memory.set(key,value)});
 assert.equal(vm.runInContext('accountSlot',h.context),75);
 for(const slot of [50,51,75]){
  await h.clickAction('go-account');await h.changeField('account-picker',String(slot));
  const html=h.elements['#app'].innerHTML;
  assert.equal(vm.runInContext('accountSlot',h.context),slot);
  assert.match(html,/<option value='75'/);assert.doesNotMatch(html,/<option value='76'/);
  assert.match(html,/data-tab='jobs'/);assert.doesNotMatch(html,/Управление профилями|Задания доступны в слотах 1–30/);
 }
 assert.equal(memory.get('zavod.active_account'),'75');
 await h.changeField('account-picker','76');assert.equal(vm.runInContext('accountSlot',h.context),75);
});
