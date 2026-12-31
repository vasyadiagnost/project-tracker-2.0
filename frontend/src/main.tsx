import {createRoot} from 'react-dom/client'
import {useEffect,useState,useRef} from 'react'
import {LayoutDashboard,FolderKanban,ListTodo,UsersRound,Bell,Settings,Search,Plus,Check,ArrowLeft,ChevronRight,RefreshCw,HardDrive,PanelLeft,Archive,History,X,FolderPlus,CalendarDays} from 'lucide-react'
import {call,dateText as dt,type State,type Action,type Row} from './types'
import {Home,ProjectLine} from './Home'
import {Modal,Empty,TaskList,PreviewModal} from './ui'
import {Editor} from './Editor'
import {NoteForm,Notes} from './Notes'
import {Wizard} from './Wizard'
import {History as HistoryDialog} from './History'
import {Calendar} from './Calendar'
import {Backups} from './Backups'
import {MaxSender,MaxSettings} from './MaxSender'
import {GoogleSettings} from './GoogleCalendar'
import {YandexSettings} from './YandexCalendar'
import {Trash} from './Trash'
import {Trash2} from 'lucide-react'
import {Reports} from './Reports'
import {FileText} from 'lucide-react'
import {Kanban,Registry,Workload} from './Views'
import {Scenario} from './Scenario'
import './style.css'

const pages=[['home','Главная',LayoutDashboard],['projects','Проекты',FolderKanban],['tasks','Задачи и заметки',ListTodo],['calendar','Календарь',CalendarDays],['contacts','Ответственные',UsersRound],['inbox','Уведомления',Bell],['reports','Отчёты',FileText],['settings','Настройки',Settings]] as const
type Page=typeof pages[number][0]
const labels:Record<string,string>={wizard:'Мастер планирования',notes:'Новая заметка',projects:'Новый проект',tasks:'Новая задача',stages:'Новая фаза',contacts:'Новый контакт',settings:'Настройки'}
function App(){
 const [tab,tabTo]=useState('list'),[recovery,setRecovery]=useState(false)
 const [state,set]=useState<State>(),[page,navigate]=useState<Page>('home'),[pid,projectId]=useState(''),[query,search]=useState(''),[scope,filter]=useState('all'),[compact,collapse]=useState(false)
 const [form,edit]=useState<{table:string,initial:Row,version:number}|null>(null),[error,fail]=useState(''),[busy,lock]=useState(false)
 const [review,show]=useState<{action:Action,data:Row}|null>(null),[history,hist]=useState<Row[]|null>(null)
 const input=useRef<HTMLInputElement>(null),sequence=useRef(0)
 const report=(e:unknown)=>{
  let text=e instanceof Error?e.message:'Ошибка чтения'
  if(state){
   text=text.replace(/[a-f0-9]{32}/g,id=>state.tasks.find(t=>t.id===id)?.title||id.slice(0,6))
  }
  fail(text)
 }
 async function reload(){
  const id=++sequence.current
  try{const s=await call<State>({op:'read'}); if(id===sequence.current)set(s)}catch(e){report(e)}
 }
 useEffect(()=>{
  window.addEventListener('pywebviewready',reload);window.addEventListener('trackerchange',reload)
  if(window.pywebview?.api)reload()
  return ()=>{window.removeEventListener('pywebviewready',reload);window.removeEventListener('trackerchange',reload)}
 },[])
 useEffect(()=>{
  function hot(e:KeyboardEvent){
   if(!(e.metaKey||e.ctrlKey)||document.querySelector('dialog[open]'))return
   if(e.code==='KeyK'){e.preventDefault();input.current?.focus()}
   if(e.code==='KeyN'){e.preventDefault();open('tasks',pid?{project_id:pid}:{})}
  }
  window.addEventListener('keydown',hot);return ()=>window.removeEventListener('keydown',hot)
 })
 function go(p:Page,id='',f='all'){
  document.querySelector('main')?.scrollTo(0,0)
  tabTo('list');setRecovery(false);navigate(p);projectId(id);search('');filter(f);fail('')
 }
 function settings(section:string){go('settings');tabTo(section)}
 function open(table:string,initial:Row={}){fail('');if(state)edit({table,initial,version:state.version})}
 async function preview(action:Action){
  fail('')
  try {const data=await call({op:'preview',action});show({action,data})}
  catch(e){report(e)}
 }
 async function confirm(){
  if(!review||busy)return
  lock(true)
  try{
   const {action,data}=review
   const result=await call({op:'confirm',action,token:data.token})
   edit(null);show(null);fail('');await reload()
   if(form?.initial.maxSetup)return
   if(['approve','discard','recovery'].includes(action.kind))setRecovery(action.kind==='recovery')
   if(action.kind==='trash'){if(action.table==='projects')go('projects');return}
   if(action.kind==='restore'||action.kind==='complete'||action.kind==='google_due'||action.kind==='yandex_due')return
   if(action.kind==='wizard'||(action.table==='projects'&&!action.data?.id))go('projects',result.id||data.id)
   else if(action.table==='contacts')go('contacts')
   else if(action.table==='notes')go('tasks','','notes')
   else if(action.kind==='convert'||(action.table==='tasks'&&!pid))go('tasks')
  }catch(e){report(e)}finally{lock(false)}
 }
 async function seen(ev:Row){
  try{await call({op:'seen',id:ev.id,seen:!ev.seen});await reload()}catch(e){report(e)}
 }
 const message=error&&<div className="error" role="alert">{error}<button className="icon" aria-label="Закрыть ошибку" onClick={()=>fail('')}><X/></button></div>
 if(!state)return <center className="loading">{error||'Открываем локальный профиль…'}</center>
 const s=state, project=s.projects.find(p=>p.id===pid), unread=s.events.filter(e=>!e.seen).length
 const match=(r:Row)=>[r.title,r.name,r.description,r.text,r.next_step].join(' ').toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
 const route=(subject:string)=>{
  const [table,id]=subject.split('/')
  if(table==='dashboard')go('home')
  else if(table==='projects')go('projects',id)
  else if(table==='tasks'){const row=s.tasks.find(t=>t.id===id);if(row)open(table,row)}
 }
 const title=project?.title||pages.find(([key])=>key===page)?.[1]
 const tasks=s.tasks.filter(t=>match(t)&&(!pid||t.project_id===pid)&&(scope==='archive'?t.archived:!t.archived&&(scope==='all'||(scope==='single'&&!t.project_id)||t[scope])))
 const day=new Intl.DateTimeFormat('ru',{weekday:'long',day:'numeric',month:'long',year:'numeric'}).format(new Date(s.today+'T12:00:00'))
 const newTable=page==='contacts'?'contacts':(page==='projects'&&!pid?'projects':'tasks')
 const plan=s.plans[pid]
 const formClose=()=>{edit(null);fail('')}
 const isSearch=!!query.trim()
 return <div data-theme={s.settings.theme||'light'} className={'shell '+(compact?'compact':'')}>
 <aside><div className="brand"><svg width="35" height="35" viewBox="0 0 36 36" aria-hidden="true"><rect width="36" height="36" rx="11" fill="#44dcc1"/><path d="M9 11h12M15 18h12M9 25h9" stroke="#112632" strokeWidth="4" strokeLinecap="round"/></svg><b>Project Tracker</b></div>
 <nav>{pages.map(([key,label,Icon])=><button key={key} title={label} aria-label={label} className={page===key?'chosen':''} onClick={()=>go(key)}><Icon size={19}/><span>{label}</span>{key==='inbox'&&!!unread&&<em>{unread}</em>}</button>)}</nav>
 <section className="recent"><small>ПРОЕКТЫ</small>{s.projects.filter(p=>!p.archived).slice(-6).reverse().map(p=><button key={p.id} onClick={()=>go('projects',p.id)}><i/>{p.title}</button>)}<button onClick={()=>open('projects')}><Plus size={15}/>Добавить проект</button></section>
 <button className="local ma-link" aria-label="Открыть настройки автоотправки MAX" title={s.max_auto?.reason||'Настройки MAX Sender'} onClick={()=>settings('max')}>
  <HardDrive size={18}/><div>Локальный профиль<small>{s.max_auto?.paused?'MAX · на паузе':s.max_auto?.running?'MAX · идёт рассылка':s.max_auto?.enabled?'MAX · при запуске':'MAX · вручную'}</small>
   {!s.max_auto?.running&&s.max_auto?.reason&&<small>{s.max_auto.reason}</small>}</div></button>
 </aside>
 <main>
 <header className="top"><button className="icon" aria-label="Свернуть меню" onClick={()=>collapse(!compact)}><PanelLeft/></button>
 <label className="search"><Search size={17}/><input ref={input} type="search" placeholder="Найти задачу, проект или контакт" aria-label="Поиск" value={query} onChange={e=>search(e.target.value)}/><kbd>Ctrl K</kbd></label>
 <button className="icon bell" aria-label="Открыть уведомления" onClick={()=>go('inbox')}><Bell/>{!!unread&&<i/>}</button><div className="avatar">Я</div></header>
 <div className="content">
 {s.max_auto?.running&&!(page==='settings'&&tab==='max')&&<div className="ma-progress" role="status">
   <span>Идёт автоотправка в MAX</span>
   <button className="btn" onClick={async()=>{try{await call({op:'max_auto_stop'});await reload()}catch(e){report(e)}}}>Остановить рассылку</button>
 </div>}
 {s.diagnostics.backup_error&&<div className="notice">{s.diagnostics.backup_error}</div>}
 {s.diagnostics.error&&<div className="notice">{s.diagnostics.error}</div>}
 {!form&&!review&&message}
 {project&&!isSearch&&<button className="link" onClick={()=>go('projects')}><ArrowLeft size={15}/>Все проекты</button>}
 <div className="title-row"><div><h1>{isSearch?'Результаты поиска':title}</h1><p>{project&&!isSearch?project.goal||project.description:day}</p></div>
 {!isSearch&&page!=='inbox'&&page!=='settings'&&page!=='reports'&&<div className="actions">{page==='contacts'&&<button className="btn" onClick={()=>tabTo(tab==='workload'?'list':'workload')}>{tab==='workload'?'Справочник':'Загрузка'}</button>}{page==='projects'&&!pid&&<button className="btn" onClick={()=>open('wizard')}><FolderPlus/>Создать с мастером</button>}{page==='tasks'&&<button className="btn" onClick={()=>open('notes')}><Plus/>Новая заметка</button>}{project&&<button className="btn" onClick={()=>open('projects',project)}><Settings/>Проект</button>}<button className="primary" onClick={()=>open(newTable,pid?{project_id:pid}:{})}><Plus/>{labels[newTable]}</button></div>}</div>
 {isSearch?<section className="panel">
 {s.projects.filter(match).map(p=><ProjectLine key={p.id} p={p} go={()=>go('projects',p.id)}/>)}
 {s.contacts.filter(match).map(c=><button className="list-row" key={c.id} onClick={()=>open('contacts',c)}>{c.name}<ChevronRight/></button>)}
 <TaskList tasks={s.tasks.filter(match)} open={open} state={s} preview={preview}/>
 {s.notes.filter(match).map(n=><button className="list-row" key={n.id} onClick={()=>open('notes',n)}>{n.title||n.text.slice(0,80)}<ChevronRight/></button>)}
 {![...s.tasks,...s.contacts,...s.projects,...s.notes].some(match)&&<Empty title="Совпадений нет"/>}
 </section>:<>
 {page==='home'&&<Home state={s} open={open} project={id=>go('projects',id)} select={f=>go('tasks','',f)}/>}
 {page==='projects'&&!pid&&<>
 <div className="actions trash-links"><button className="link" onClick={()=>filter(scope==='archive'?'all':'archive')}><Archive size={16}/>{scope==='archive'?'К текущим':'Архив проектов'}</button>
 <button className="link" onClick={()=>filter(scope==='trash'?'all':'trash')}><Trash2 size={16}/>{scope==='trash'?'К проектам':'Корзина · '+s.trash.length}</button></div>
 {scope==='trash'?<Trash state={s} preview={preview}/>:<>
 <div className="project-grid">{s.projects.filter(p=>!!p.archived===(scope==='archive')).map(p=><section className="panel" key={p.id}>
 <div className="panel-head"><span className="status">{p.status}</span><div className="actions"><button className="icon" title="Удалить проект" aria-label="Удалить проект" onClick={()=>preview({kind:'trash',table:'projects',id:p.id,version:s.version})}><Trash2 size={17}/></button><button className="icon" aria-label="Изменить проект" onClick={()=>open('projects',p)}><Settings/></button></div></div>
 <ProjectLine p={p} go={()=>go('projects',p.id)}/></section>)}</div>
 {!s.projects.some(p=>!!p.archived===(scope==='archive'))&&<Empty title="Здесь пока нет проектов" action={()=>open('projects')} label="Создать проект"/>}</>}</>}
 {project&&<><section className="panel project-info">
 {['Целевой срок','Первоначальный','Актуальный','Прогноз'].map((label,i)=><div key={label}><small>{label}</small><b>{i===1&&!plan?.baseline?'Не зафиксирован':dt([project.target_date,project.baseline_finish,project.finish,project.forecast_finish][i],true)}</b></div>)}
 {project.gap!=null&&<div className="comparison"><small>{project.actual_end?'Итог':'Прогноз'} к исходному плану</small><b className={project.gap>0?'danger':''}>{project.gap===0?'В срок':(project.gap>0?'+':'')+project.gap+' дн.'}</b></div>}
 <button className="btn" onClick={()=>preview({kind:'baseline',project_id:pid})}><Check/>Зафиксировать план</button></section>
 {project.incomplete&&<p className="notice">План неполный. Проверьте даты и связи.</p>}
 <div className="phases">{s.stages.filter(t=>t.project_id===pid).map(t=><button key={t.id} className="btn" onClick={()=>open('stages',t)}>{t.title} · {t.progress}%</button>)}
 <button className="link" onClick={()=>open('stages',{project_id:pid})}><Plus size={16}/>Добавить фазу</button></div></>}
 {page==='tasks'&&<div className="phases">{[['all','Все задачи'],['single','Отдельные задачи'],['notes','Заметки'],['oldnotes','Архив заметок'],['trash','Корзина']].map(([k,v])=><button key={k} className={scope===k?'primary':'btn'} onClick={()=>filter(k)}>{v}</button>)}</div>}
 {page==='tasks'&&scope==='trash'&&<Trash state={s} preview={preview}/>}
 {page==='tasks'&&scope.endsWith('notes')&&<Notes open={open} items={s.notes.filter(n=>!!n.archived===(scope==='oldnotes'))}/>}
 {project&&<div className="views">{[['list','Реестр'],['gantt','Гант'],['board','Канбан']].map(([id,label])=><button className={tab===id?'selected':''} key={id} onClick={()=>tabTo(id)}>{label}</button>)}</div>}
 {project&&tab==='gantt'&&<Scenario error={error} key={pid} state={s} pid={pid} preview={preview} open={open} recovery={recovery} setRecovery={setRecovery} report={report}/>}
 {((page==='tasks'&&scope!=='trash'&&!scope.endsWith('notes'))||(!!project&&tab==='list'))&&<Registry key={pid+'-'+s.version} state={s} open={open} preview={preview} tasks={tasks} pid={pid} scope={scope} filter={filter}/>}
 {project&&tab==='board'&&<Kanban tasks={tasks} state={s} pid={pid} open={open} preview={preview}/>}
 {page==='calendar'&&<Calendar state={s} open={open} preview={preview}
   configureGoogle={()=>settings('google')} configureYandex={()=>settings('yandex')}/>}
 {page==='contacts'&&tab==='workload'&&<Workload state={s} open={open}/>}
  {page==='contacts'&&tab!=='workload'&&<section className="panel">{s.contacts.map(c=><button key={c.id} className="list-row" onClick={()=>open('contacts',c)}>
 <span className="avatar">{c.name[0]}</span><span className="grow"><b>{c.name}</b><small>{[c.position,c.organization].filter(Boolean).join(' · ')}</small></span><span>{c.active?'Активен':'В архиве'}</span><small>{c.chat_id?'MAX · указан':'MAX · не настроено'}</small><ChevronRight size={16}/></button>)}</section>}
 {page==='inbox'&&<div className="views">
 <button className={tab==='list'?'selected':''} onClick={()=>tabTo('list')}>Входящие</button>
 <button className={tab==='max'?'selected':''} onClick={()=>tabTo('max')}>MAX Sender</button>
 </div>}
 {page==='inbox'&&tab==='max'&&<MaxSender state={s} open={open} settings={()=>settings('max')}/>}
 {page==='inbox'&&tab==='list'&&<section className="panel">{s.events.length?s.events.map(e=><div key={e.id} className="list-row"><button className="grow text-left inbox-text" onClick={()=>route(e.subject)}>{e.seen?<span>{e.message}</span>:<b>{e.message}</b>}<small>{new Date(e.stamp).toLocaleString('ru')}</small></button>
 <button className="link" onClick={()=>seen(e)}>{e.seen?'Вернуть в новые':'Прочитано'}</button></div>):<Empty title="Уведомлений пока нет"/>}</section>}
 {page==='reports'&&<Reports state={s}/>}
 {page==='settings'&&<div className="views service-tabs">
  {[['list','Общие'],['max','MAX Sender'],['yandex','Яндекс Календарь'],['google','Google Календарь']].map(([key,label])=>
    <button key={key} className={tab===key?'selected':''} aria-pressed={tab===key} onClick={()=>settings(key)}>{label}</button>)}
 </div>}
 {page==='settings'&&tab==='yandex'&&<YandexSettings state={s}/>}
 {page==='settings'&&tab==='google'&&<GoogleSettings state={s}/>}
 {page==='settings'&&tab==='max'&&<MaxSettings state={s} open={open} messages={()=>{go('inbox');tabTo('max')}}/>}
 {page==='settings'&&tab==='list'&&<section className="panel settings"><h2>Параметры профиля</h2><p>{s.profile}</p><p>Часовой пояс · {s.settings.zone||'Системный'}</p>
 <button className="btn" onClick={()=>open('settings',s.settings)}><Settings/>Изменить настройки</button>
 <hr/><h2>Аккаунты и сервисы</h2>
 <div className="actions"><button className="btn" onClick={()=>settings('max')}>Вход и чаты MAX</button>
 <button className="btn" onClick={()=>settings('yandex')}><CalendarDays/>Настроить Яндекс Календарь</button>
 <button className="btn" onClick={()=>settings('google')}><CalendarDays/>Настроить Google Календарь</button></div>
 <hr/>
 <h2>Фоновый пересчёт</h2><p>Последний срез · {s.diagnostics.last_date} · {new Date(s.diagnostics.last_success).toLocaleString('ru')}</p>
 <p>Следующая проверка · {s.diagnostics.next_check?new Date(s.diagnostics.next_check).toLocaleString('ru'):'—'}</p>
 <button className="btn" onClick={()=>call({op:'refresh'}).then(reload).catch(report)}><RefreshCw/>Пересчитать сейчас</button></section>}
 {page==='settings'&&tab==='list'&&<Backups state={s} reload={reload}/>}
 </>}
 </div></main>
 {form&&<Modal label={labels[form.table]||'Редактирование'} close={formClose}>
 {!review&&message}
 {form.initial.id&&<button className="history link" onClick={()=>call<Row[]>({op:'history',id:form.initial.id,table:form.table}).then(hist).catch(report)}><History size={15}/>История</button>}
 {form.table==='wizard'?<Wizard state={s} preview={preview} close={formClose}/>:form.table==='notes'?<NoteForm key={form.initial.id} initial={form.initial} state={s} preview={preview} close={formClose} open={open}/>:<Editor table={form.table} initial={form.initial} state={s} preview={preview} close={formClose}/>} 
 </Modal>}
 {history&&<HistoryDialog state={s} items={history} close={()=>hist(null)}/>} 
 {review&&<PreviewModal state={s} data={{...review.data,error,action:review.action,summary:review.action.kind==='batch'?'Массовое изменение · '+review.action.data.length+' задач':review.action.project?.title||review.action.data?.title||review.action.data?.name||form?.initial.title||form?.initial.name||labels[review.action.table]||'Изменения плана',titles:{...review.data.titles,[review.data.id]:review.action.data?.title??review.data.titles?.[review.data.id]}}} close={()=>{show(null);fail('')}} busy={busy} confirm={confirm}/>}
 </div>
}
createRoot(document.getElementById('root')!).render(<App/>)
