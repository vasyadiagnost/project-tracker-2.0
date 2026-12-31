import {useEffect, useRef, useState} from 'react'
import {MessageCircle,LogIn,X,Send,Save,Settings,Trash2,ArrowRight,ShieldCheck,Pause,Play} from 'lucide-react'
import {call,nameOf,type State,type Row,dateText,type Open} from './types'
import {Modal} from './ui'
import {MaxStartup} from './MaxStartup'
import './max.css'

const labels:Record<string,string>={
 closed:'Вход не сохранён',opened:'Окно MAX открыто',loading:'Ожидаем MAX…',login:'Ожидаем вход в MAX',
 ready:'Вход выполнен',signed:'Вход выполнен',fault:'Сбой запуска'
}
type Session={status:string,saved:boolean}
type Command='login'|'save'|'close'|'forget'|'status'
const resultText:Record<string,string>={
 vault_locked:'Связка ключей macOS недоступна. Разблокируйте её и проверьте доступ приложения к сохранённому входу.',
 browser_missing:'Не найден Google Chrome в /Applications. Проверьте установку браузера на Mac.',
 unreadable:'Не удалось прочитать сохранённый вход. Проверьте доступ к защищённому хранилищу и при необходимости войдите заново.',
 editor_found:'Чат открыт в фоне. Найдено свободное поле сообщения. Ввода и отправки не было.',
 guard_failed:'Запуск браузера заблокирован проверкой защитных параметров. Проверьте комплект приложения.',
 navigation_failed:'Не удалось загрузить MAX Web. Проверьте соединение и доступ к сайту.',
 route_changed:'MAX открыл другой адрес. Проверьте ID чата через настройки получателя.',
 editor_missing:'В чате не найдено поле сообщения. Проверьте, доступна ли отправка в MAX Web.',
 editor_ambiguous:'В чате найдено несколько полей. Закройте дополнительные формы в MAX.',
 focus_failed:'Не удалось поставить курсор в поле сообщения. Ввода не было.',
 insert_unverified:'Не удалось проверить введённый текст. Сверьте черновик в MAX. Повтора не будет.',
 send_unavailable:'Текст введён, но отправка недоступна. Проверьте черновик в MAX. Повтора не будет.',
 not_cleared:'После команды поле не очистилось. Сверьте чат и черновик. Повтора не будет.',
 start_failed:'Не удалось запустить MAX с сохранённым входом. Проверьте состояние в настройках MAX Sender.',
 login_required:'MAX запросил вход заново. В настройках MAX Sender откройте MAX, войдите и сохраните вход.',
 chat_unavailable:'MAX не открыл указанный чат. Проверьте адрес и доступность чата в настройках MAX Sender.',
 editor_busy:'Поле MAX занято или недоступно. Проверьте черновик, вложения и открытые диалоги.',
 refused:'Операция остановлена до ввода текста. Проверьте выбранный чат и его поле сообщения.',
 staged:'Текст введён, но отправить его не удалось. Проверьте черновик в MAX. Автоматического повтора не будет.',
 submitted:'Команда отправки выполнена, поле ввода MAX очистилось. Проверьте сообщение в чате. Доставка не подтверждена.',
 unknown:'Результат неизвестен. Проверьте чат и черновик в MAX. Автоматического повтора не будет.'
}
function useMax(){
 const [info,set]=useState<Session>({status:'closed',saved:false})
 const [error,fail]=useState(''),[busy,lock]=useState<Command|null>('status'),[notice,say]=useState('')
 const sequence=useRef(0)
 const active=['opened','loading','login','ready','signed'].includes(info.status)
 async function run(action:Command){
  const n=++sequence.current
  if(action!=='status'){lock(action);fail('');say('')}
  try{
   const next=await call<Session>({op:'max_session',action})
   if(n!==sequence.current)return
   set(next)
   if(action==='save')say('Вход сохранён. Окно MAX закрыто.')
   if(action==='forget')say('Данные входа удалены с этого компьютера.')
   if(action==='save'||action==='forget')window.dispatchEvent(new Event('trackerchange'))
   if(action==='status'&&active&&next.status==='closed')say('Окно закрыто. Данные входа не изменились.')
  }catch(e){if(n===sequence.current)fail((e as Error).message)}
  finally{if(n===sequence.current)lock(null)}
 }
 useEffect(()=>{void run('status');return ()=>{sequence.current++}},[])
 useEffect(()=>{
  if(!active||busy)return
  let alive=true,timer=0
  const next=()=>{timer=window.setTimeout(async()=>{await run('status');if(alive)next()},1700)}
  next()
  return ()=>{alive=false;window.clearTimeout(timer)}
 },[active,busy])
 const label=info.status==='closed'&&info.saved?'Вход сохранён':labels[info.status]||'Вход недоступен'
 return {info,label,active,error,notice,busy,run}
}

function MaxPause({paused}:{paused:boolean}){
 const [busy,lock]=useState(false),[error,fail]=useState('')
 const [current,update]=useState(paused)
 useEffect(()=>update(paused),[paused])
 async function toggle(){
  if(busy)return
  lock(true);fail('')
  try{
   const result=await call<{paused:boolean}>({op:'max_pause',paused:!current})
   update(result.paused)
   window.dispatchEvent(new Event('trackerchange'))
  }catch(e){fail((e as Error).message)}
  finally{lock(false)}
 }
 return <section className="max-pause" aria-label="Общая пауза MAX">
  <div>
   <h3>Общая пауза MAX</h3>
   <small role="status">{current&&<strong>Отправка на паузе. </strong>}Пауза действует на ручную отправку и автоотправку при запуске. Снятие паузы само по себе ничего не отправляет.</small>
  </div>
  <button className={current?'primary':'btn'} disabled={busy} onClick={toggle}>
   {current?<><Play aria-hidden/>Возобновить отправку</>:<><Pause aria-hidden/>Приостановить отправку</>}
  </button>
  {error&&<p className="error" role="alert">{error}</p>}
 </section>
}

export function MaxSettings({state,open,messages}:{state:State,open:Open,messages:()=>void}){
 const {info,label,active,error,notice,busy,run}=useMax()
 const [forget,ask]=useState(false)
 const [contact,select]=useState('me')
 const [checking,setChecking]=useState(false),[diagnostic,setDiagnostic]=useState('')
 const recipient=state.contacts.find(c=>c.id===contact)
 useEffect(()=>setDiagnostic(''),[contact,recipient?.chat_id,info.saved])
 async function inspect(){
  if(checking||busy||active||!recipient?.confirmed)return
  setChecking(true);setDiagnostic('')
  try{
   const r=await call({op:'max_inspect',id:contact})
   setDiagnostic(resultText[r.status]??'Проверка не завершена.')
  }catch(e){setDiagnostic((e as Error).message)}
  finally{setChecking(false)}
 }
 const signed=info.status==='signed'||info.status==='ready'
 return <><section className="panel settings max-personal" aria-label="Настройки MAX Sender">
  <div className="row w-full"><h2><MessageCircle size={20}/> MAX Sender</h2><span role="status" className="status">{label}</span></div>
  {state.max_auto&&<MaxPause paused={state.max_auto.paused}/>}
  {active?<p>{signed?'Вход распознан. Нажмите «Сохранить данные входа».':
   'Войдите в открывшемся окне MAX, затем вернитесь сюда и нажмите «Сохранить данные входа».'} После сохранения окно закроется автоматически.
   Чтобы снова включить автоотправку, потребуется подтвердить аккаунт и чаты.</p>:
   <p>{info.saved?'При отправке будет использован сохранённый вход. Если MAX завершил сеанс, войдите повторно.':
   'Нажмите «Войти в MAX», войдите в открывшемся окне и вернитесь сюда, чтобы сохранить данные входа.'}</p>}
  <div className="actions">
   {!active?<button className="primary" disabled={!!busy||checking||info.status==='fault'} onClick={()=>run('login')}><LogIn/>{info.saved?'Открыть MAX':'Войти в MAX'}</button>:<>
    <button className="primary" disabled={!!busy} onClick={()=>run('save')}><Save/>Сохранить данные входа</button>
    <button className="btn" disabled={!!busy} onClick={()=>run('close')}><X/>Закрыть без сохранения</button></>}
   {info.saved&&<button className="link danger" disabled={!!busy||checking} onClick={()=>ask(true)}><Trash2/>Удалить данные входа</button>}
   <button className="link" onClick={()=>{
    const section=document.getElementById('max-startup')
    section?.focus({preventScroll:true})
    section?.scrollIntoView({block:'start'})
   }}>Автоотправка при запуске <ArrowRight size={16} aria-hidden/></button>
  </div>
  {busy==='login'&&<small>Открываем отдельное окно MAX…</small>}
  {busy==='save'&&<small>Проверяем вход и сохраняем сеанс…</small>}
  {notice&&<p role="status">{notice}</p>}
  {info.status==='fault'&&<p className="error">Повторный запуск после сбоя заблокирован. Проверьте доступность браузера и защищённого хранилища.</p>}
  {resultText[info.status]&&<p className="error" role="alert">{resultText[info.status]}</p>}
  {error&&<p className="error" role="alert">{error}</p>}
  <small className="max-protect"><ShieldCheck size={16}/> Для сохранения входа используется защита учётной записи Windows или Связка ключей macOS. Пароль в Project Tracker вводить не нужно.</small>
  <hr/>
  <h3>Чат получателя</h3>
  <p>Выберите получателя и укажите ID его чата. Чтобы подставить ID, откройте нужный чат в окне MAX и нажмите «Настроить чат».</p>
  <div className="actions">
   <select disabled={checking} aria-label="Получатель MAX" value={contact} onChange={e=>select(e.target.value)}>
    {state.contacts.filter(c=>c.active).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
   </select>
   <button className="btn" disabled={checking||!recipient} onClick={()=>open('contacts',{...recipient,maxSetup:true})}>Настроить чат</button>
   <button className="link" onClick={messages}>К сообщениям <ArrowRight size={16}/></button>
  </div>
  {recipient?.chat_id&&<small>Чат MAX · {recipient.chat_id} · {recipient.confirmed?'ID подтверждён':'Подтвердите ID'} · {recipient.notify&&(recipient.notify_types??['due']).includes('due')?'Категория «Близкий срок» разрешена':'Категория «Близкий срок» выключена'}</small>}
  {info.saved&&!active&&recipient?.confirmed&&recipient.chat_id&&<>
   <p>Проверка откроет чат в фоне без ввода текста. MAX может отметить сообщения прочитанными.</p>
   <button className="btn" disabled={checking||!!busy||info.status==='fault'} onClick={()=>void inspect()}>
    {checking?'Проверяем чат…':'Проверить чат без отправки'}</button>
   {diagnostic&&<p role="status">{diagnostic}</p>}
  </>}
  {forget&&<Modal label="Удалить данные входа MAX" close={()=>ask(false)}>
   <div className="review"><h2>Удалить данные входа MAX?</h2>
   <p>Окно MAX закроется, автоотправка отключится. Чтобы отправить сообщение, понадобится войти заново. Другие устройства останутся подключёнными.</p>
   <div className="actions"><button className="btn" onClick={()=>ask(false)}>Отмена</button>
   <button className="btn danger" onClick={()=>{ask(false);void run('forget')}}>Удалить с компьютера</button></div></div>
  </Modal>}
 </section>
 <MaxStartup state={state} open={open} saved={info.saved} loginOpen={active}/>
 </>
}

export function MaxSender({state,open,settings}:{state:State,open:Open,settings:()=>void}){
 const session=useMax()
 const [id,choose]=useState(''),[review,show]=useState<Row>(),[notice,say]=useState(''),[confirmed,check]=useState(false)
 const [error,fail]=useState(''),[busy,lock]=useState(false)
 const tasks=state.tasks.filter(t=>t.can_remind)
 const canSend=session.info.saved&&!session.active&&session.info.status==='closed'
 const ready=!!review?.token&&canSend&&!state.max_auto?.paused
 async function run(submit=false){
  if(busy)return
  lock(true);fail('');say('')
  try{
   if(!submit){
    check(false);show(await call({op:'max_review',id}));return
   }
   if(!review||!ready||!confirmed)return
   const reply=await call({op:'max_submit',id,token:review.token,chat:review.chat})
   say(resultText[reply.status]??resultText.unknown)
   show(undefined)
  }catch(e){fail((e as Error).message)}finally{lock(false)}
 }
 function fix(issue:Row){
  const list:Row[]=issue.table==='contacts'?state.contacts:issue.table==='projects'?state.projects:state.tasks
  const row=list.find(r=>r.id===issue.id)
  show(undefined)
  if(row)open(issue.table,{...row,maxSetup:issue.table!=='contacts'})
 }
 return <section className="panel settings max-personal">
  <div className="row w-full"><h2><MessageCircle size={20}/> MAX Sender</h2><span className="status">{session.label}</span></div>
  <p>Здесь можно проверить текст без входа. Для разовой ручной отправки сохраните вход, подтвердите чат и разрешите уведомления.
    Автоотправка при запуске включается отдельно в настройках MAX Sender.</p>
  <button className="btn" onClick={settings}><Settings/>Настроить MAX Sender</button>
  <hr/>
  <h3>Напомнить о сроке</h3>
  <div className="actions"><select aria-label="Задача для MAX" value={id} onChange={e=>{choose(e.target.value);say('');fail('')}}>
   <option value="">Выберите задачу</option>{tasks.map(t=><option key={t.id} value={t.id}>{t.title} · {nameOf(state,t.dri)} · {dateText(t.finish,true)}</option>)}
  </select><button className="btn" disabled={busy||!tasks.some(t=>t.id===id)} onClick={()=>run()}>Проверить сообщение</button></div>
  {notice&&<p role="status" className="notice">{notice}</p>}
  {(error||session.error)&&!review&&<p className="error" role="alert">{error||session.error}</p>}
  {review&&<Modal label="Проверка сообщения MAX" close={()=>{if(!busy)show(undefined)}}>
   <div className="review">
    <h2>Получатель · {review.recipient}</h2><pre>{review.text}</pre>
    {review.chat&&<b>ID чата · {review.chat}</b>}
    {!ready&&<small>Это локальный предпросмотр. Для отправки выполните следующие шаги.</small>}
    {review.pause&&<p role="status" className="notice">{review.pause}</p>}
    {!canSend&&<button className="btn" onClick={settings}>{session.active?'Завершить сеанс в настройках MAX':'Проверить вход в настройках MAX'}</button>}
    {review.issues.map((v:Row)=><div className="max-fix" key={v.table}><span>{v.reason}</span>
     <button className="link" onClick={()=>fix(v)}>{v.table==='contacts'?'Открыть контакт':v.table==='tasks'?'Открыть задачу':'Открыть проект'}</button></div>)}
    {ready&&<><p>MAX откроется в фоне с сохранённым входом. После проверки адреса приложение сделает одну попытку отправки с личного аккаунта. Текст может появиться в черновике.</p>
    {review.chat==='0'&&<p className="notice">ID 0 указывает на реальный адрес чата. Перед отправкой убедитесь, что выбран нужный получатель.</p>}
    <label><input type="checkbox" disabled={busy} checked={confirmed} onChange={e=>check(e.target.checked)}/> Проверил чат и текст, разрешаю отправить это сообщение в чат {review.chat}</label>
    {busy&&<small role="status">Отправляем в фоне. Дождитесь результата и проверьте чат.</small>}</>}
    {error&&<p role="alert" className="error">{error}</p>}
    <div className="actions"><button className="btn" disabled={busy} onClick={()=>show(undefined)}>Закрыть</button>
    {ready&&<button className="primary" disabled={busy||!confirmed} onClick={()=>run(true)}><Send/>Отправить в MAX</button>}</div>
   </div>
  </Modal>}
 </section>
}
