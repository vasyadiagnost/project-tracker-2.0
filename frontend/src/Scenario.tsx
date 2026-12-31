import {useState,useEffect} from 'react'
import {Undo2, History} from 'lucide-react'
import {call,type Row,type State,type Open,type Preview,dateText} from './types'
import {Gantt} from './Gantt'
import {RecoveryControls,RecoveryForm} from './Recovery'
import {Modal} from './ui'

export function Scenario({state,pid,open,preview,recovery,setRecovery,report,error}:{
 error:string,state:State,pid:string,open:Open,preview:Preview,recovery:boolean,setRecovery:(v:boolean)=>void,report:(e:unknown)=>void
}){
 const plan=state.plans[pid]
 const [draftTask,editDraft]=useState('')
 useEffect(()=>{editDraft('')},[state.version])
 const [historical,choose]=useState<{id:number,plan:Row}|null>(null)
 const versions:Row[]=plan.baseline_versions
 const project=state.projects.find(p=>p.id===pid)!
 const active=recovery&&!!plan.recovery&&!plan.stale
 const original=plan.original??plan.baseline
 const old=historical?.plan??original??plan.current
 const pick=async(id:string)=>{
  if(!id)return choose(null)
  try{choose({id:+id,plan:await call({op:'baseline',project_id:pid,id:+id})})}
  catch(e){report(e)}
 }
 return <>
 <div className="scenario-head">
 <label><History size={15}/> Первоначальный план
 {versions.length?<select aria-label="Версия первоначального плана" value={historical?.id||''} onChange={e=>pick(e.target.value)}>
 <option value="">Исходный · {dateText(original?.finish,true)}</option>
 {versions.slice(0,-1).map((v,i)=><option value={v.id} key={v.id}>№ {versions.length-i} · {new Date(v.stamp).toLocaleString('ru')}</option>)}
 </select>:<span>{plan.current?.incomplete?'ожидает дат':'совпадает с актуальным до фиксации'}</span>}</label>
 {historical&&<small>Финиш версии · {dateText(old?.finish,true)}</small>}
 <button className="btn" disabled={active} onClick={()=>preview({kind:'undo',project_id:pid})}><Undo2/>Отменить правку плана</button>
 </div>
 <RecoveryControls state={state} pid={pid} preview={preview} active={active} setActive={setRecovery}/>
 {plan.forecast_stale&&<div role="alert" className="notice">Прогноз требует обновления. Проверьте фоновый расчёт в настройках.</div>}
 {!active&&project.delta!=null&&<div className={'variance '+(project.delta>0?'danger':'')}>
 Отклонение прогноза от цели · {project.delta>0?'+':''}{project.delta} календ. дн. / {project.work_delta>0?'+':''}{project.work_delta} раб. дн.</div>}
 <Gantt state={state} pid={pid} preview={preview} open={open} recovery={active} editDraft={editDraft} baseline={old}/>
 {draftTask&&active&&<Modal label="Изменить черновик" close={()=>editDraft('')}>
 {error&&<div className="error" role="alert">{error}</div>}
 <RecoveryForm key={draftTask} pid={pid} state={state} taskId={draftTask} preview={preview} close={()=>editDraft('')}/>
 </Modal>}
 </>
}
