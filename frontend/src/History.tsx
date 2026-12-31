import {X} from 'lucide-react'
import {Modal} from './ui'
import {dateText,type Row,type State} from './types'

const captions:Record<string,string>={
 current_diff:'Пересчёт сроков плана',plan_edited:'Изменён актуальный план',save:'Запись сохранена',actual_edited:'Обновлён факт',baseline:'Зафиксирован первоначальный план',
 approve:'Принят антикризисный план',undo:'Восстановлена предыдущая версия',forecast_diff:'Изменился прогноз',calendar_changed:'Изменён календарь',
 status:'Статус',dri:'Ответственный',anchor:'Запрошенный старт',duration:'Длительность',actual_start:'Фактический старт',actual_finish:'Завершение',
 due_date:'Срок',control_date:'Контроль',remaining:'Остаток',progress:'Прогресс',archived:'В архиве',active:'Активность',stage_id:'Фаза',
 converted_id:'Преобразование',note_id:'Заметка',remaining_unknown:'Остаток не оценён',predecessor_forecast:'Влияние предшественников',
 actual_completion:'Завершение по факту',as_of_advanced:'Новая дата расчёта',remaining_estimate:'Оценка остатка',unresolved:'Недостаточно данных',
 blocked:'Заблокировано',unscheduled:'Нет дат плана',unknown_actual_finish:'Неизвестная дата завершения',cancelled:'Отмена',
 actual_conflict:'Конфликт факта и зависимостей',revision:'Версия',base:'Основание',reason:'Причина',comment:'Комментарий',author:'Автор',
 old_value:'Было',new_value:'Стало',create:'Создание',status_change:'Смена статуса',due_date_change:'Перенос срока'
}
export function History({items,state,close}:{items:Row[],state:State,close:()=>void}){
 const lookup=(v:any):string=>{
  if(v==null||v==='')return '—'
  if(typeof v==='boolean')return v?'Да':'Нет'
  if(typeof v==='object')return JSON.stringify(v)
  return state.tasks.find(t=>t.id===v)?.title||state.contacts.find(c=>c.id===v)?.name||state.stages.find(s=>s.id===v)?.title||captions[v]||String(v)
 }
 const dates=(plan?:Row)=>plan?[dateText(plan.start,true),dateText(plan.finish,true)].join(' – '):'—'
 return <Modal label="История" close={close}><div className="review">
 <div className="row"><h2>История изменений</h2><button className="icon" onClick={close} aria-label="Закрыть"><X/></button></div>
 {!items.length&&<p>Пока нет записей</p>}
 {items.map((r,i)=><details key={i}><summary data-reason={r.reason}>{r.legacy?'v1 · '+r.stamp:new Date(r.stamp).toLocaleString('ru')} · {captions[r.reason]||r.reason}</summary>
 {r.reason==='current_diff'?<><p>{dates(r.changes.old)} → {dates(r.changes.new)}</p><p>{r.changes.explanation.join(' · ')}</p><small>Версия №{r.changes.revision}</small></>:r.reason==='forecast_diff'?<>
 <p>{dates(r.changes.old)} → {dates(r.changes.new)}</p>
 <p>{[r.changes.reason,...r.changes.new.reasons,...r.changes.new.causes].map(lookup).join(' · ')}</p>
 <small>Срез {dateText(r.changes.as_of,true)} · план №{r.changes.base} · прогноз №{r.changes.revision}</small>
 </>:Object.entries(r.changes).map(([k,v])=><p key={k}>{captions[k]||k} · {Array.isArray(v)?v.map(lookup).join(' → '):lookup(v)}</p>)}
 </details>)}</div></Modal>
}
