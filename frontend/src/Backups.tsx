import {useEffect,useState} from 'react'
import {ArchiveRestore,DatabaseBackup,RefreshCw} from 'lucide-react'
import {call, type Row,type State} from './types'
import {Modal} from './ui'

const reasons:Record<string,string> = {
 manual:'Ручная',rolling:'Автоматическая','before-change':'Перед изменением','before-restore':'До восстановления'
}
const timestamp=(d:string)=>new Date(d).toLocaleString('ru')

export function Backups({state:s,reload}:{state:State,reload:()=>Promise<void>}){
 const [data,show]=useState<Row>(),[error,fail]=useState(''),[busy,lock]=useState(false)
 const [choice,select]=useState<Row|null>(null),[message,notify]=useState('')
 const [revision,refresh]=useState(0),[accepted,check]=useState(false)
 useEffect(()=>{
  let current=true
  call({op:'backups'}).then(d=>{if(current)show(d)}).catch(e=>{if(current)fail(e.message)})
  return ()=>{current=false}
 },[s,revision])
 async function apply(restore:boolean){
  if(busy||restore&&!accepted)return
  lock(true);fail('');notify('')
  try{
   if(restore&&choice){
    const result=await call({op:'restore',name:choice.name,sha256:choice.sha256,version:choice.version})
    notify('Профиль восстановлен. Отправка в MAX на паузе, автоотправка выключена. Сверьте журнал с чатами, затем откройте «Настройки → MAX Sender». Копия предыдущей базы — '+result.previous.name)
    await reload()
   }else if(!restore){
    const result=await call({op:'backup'})
    notify('Копия создана и проверена · '+result.name)
   }
   refresh(n=>n+1)
  }catch(e){fail((e as Error).message)}
  finally{lock(false);select(null);check(false)}
 }
 return <section className="panel settings backup">
 <div className="backup-head"><h2>Резервные копии</h2>
 <div className="actions">
 <button className="icon" aria-label="Обновить список копий" disabled={busy} onClick={()=>{fail('');refresh(n=>n+1)}}><RefreshCw/></button>
 <button className="primary" disabled={busy} onClick={()=>apply(false)}><DatabaseBackup/>Создать копию</button>
 </div></div>
 {error&&<p role="alert" className="error">{error}</p>}
 {message&&<output>{message}</output>}
 {busy&&<p role="status">Идёт проверка данных…</p>}
 {data&&<>
 <p>{s.settings.backup_enabled===false?'Автокопирование выключено':
 'Автоматически каждые '+(s.settings.backup_hours??24)+' ч · хранить '+(s.settings.backup_keep??7)+' копий'}
 {data.last&&' · последняя '+timestamp(data.last)}</p>
 <p>Для переноса поместите файл .ptbackup в эту папку и обновите список. Храните копии в защищённом месте. Они содержат задачи, контакты и историю.</p>
 <code>{data.folder}</code>
 {data.records.length===0&&<small>Пока нет доступных копий</small>}
 {data.records.map((r:Row)=><div className="backup-file" key={r.name}>
 <details><summary>{timestamp(r.created)} · {reasons[r.kind]} · {Math.ceil(r.size/1024)} КБ</summary>
 <p>{r.name}</p><small>SHA-256 · {r.sha256}</small></details>
 <button className="btn" disabled={busy} onClick={()=>{select({...r,version:s.version});check(false)}}>
 <ArchiveRestore/>Проверить и восстановить</button></div>)}
 <hr/><h2>Диагностика</h2>
 <p>Project Tracker {data.version} · {data.platform} · SQLite {data.sqlite} · схема {data.schema}</p>
 </>}
 {choice&&<Modal label="Восстановление профиля" close={()=>{if(!busy)select(null)}}>
 <div className="review"><h2>Заменить текущую базу?</h2>
 <b>{timestamp(choice.created)} · {reasons[choice.kind]}</b>
 <code>{choice.name}</code><small>SHA-256 · {choice.sha256}</small>
 <p>Приложение проверит архив и сохранит отдельную копию текущей базы. После восстановления отправка в MAX будет на паузе. Автоотправку нужно будет включить заново. Сначала сверьте журнал с чатами MAX.</p>
 <label><input disabled={busy} type="checkbox" checked={accepted} onChange={e=>check(e.target.checked)}/> Я доверяю источнику копии и подтверждаю замену базы</label>
 <div className="actions">
 <button className="btn" disabled={busy} onClick={()=>select(null)}>Отмена</button>
 <button className="primary" disabled={busy||!accepted} onClick={()=>apply(true)}>{busy?'Проверка…':'Восстановить профиль'}</button>
 </div></div></Modal>}
 </section>
}
